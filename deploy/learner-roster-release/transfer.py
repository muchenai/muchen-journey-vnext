"""Retry only verified package uploads; never retry activation or reset data."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]
BASE = '77631d18af5ec32a56f40807ed7629928945ccb9-learner-roster'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def remote_probe(names, remote, candidate):
    if not re.fullmatch(r'/srv/journey-next-production/canary/exploration-runs/[0-9]+-[0-9]+-activate', remote):
        raise ValueError('PACKAGE_PATH')
    if not re.fullmatch('[0-9a-f]{40}', candidate):
        raise ValueError('CANDIDATE')
    if any(not re.fullmatch('[A-Za-z0-9_.-]+', name) for name in names):
        raise ValueError('PACKAGE_FILE')
    resume = load('learner_roster_upload_checks', 'deploy/academy-results-release/resume_transfer.py')
    source = resume.remote_probe(names)
    return (source.replace(resume.REMOTE, remote).replace(resume.CANDIDATE, candidate)
            .replace('aafa77bee610ffbd0bd2634c1971585bfed82219-feishu-points-enabled', BASE)
            .replace("+'-academy-results'", "+'-learner-roster'")
            .replace("'academy-results-'+", "'learner-roster-'+"))


def run_inventory_probe(run_ssh, probe_source, *, attempts=15, sleep=time.sleep):
    """Retry only SSH transport disconnects (rc 255); fail closed on precondition errors."""
    for attempt in range(1, attempts + 1):
        result = run_ssh(probe_source)
        if result.returncode == 0:
            return json.loads(result.stdout)
        if result.returncode != 255 or attempt == attempts:
            raise ValueError('REMOTE_UPLOAD_PRECONDITION')
        print(json.dumps({'step': 'INVENTORY_SSH_RETRY', 'attempt': attempt, 'rc': result.returncode}), flush=True)
        sleep(3 + (attempt % 4) * 2)
    raise ValueError('REMOTE_UPLOAD_PRECONDITION')


def verify_resume_package(package, uploaded):
    # SHA256SUMS uploads first and binds every package member (including manifest.json);
    # also verify manifest.json directly whenever it is already present remotely.
    if uploaded.get('SHA256SUMS') != hashlib.sha256((package / 'SHA256SUMS').read_bytes()).hexdigest():
        raise ValueError('RESUME_PACKAGE_CHANGED')
    if 'manifest.json' in uploaded and (
        uploaded.get('manifest.json') != hashlib.sha256((package / 'manifest.json').read_bytes()).hexdigest()
    ):
        raise ValueError('RESUME_PACKAGE_CHANGED')


def close_mux_socket(slot_mux, target):
    if not slot_mux:
        return
    subprocess.run(
        ['ssh', '-O', 'exit', '-o', 'ControlPath=' + slot_mux, 'root@' + target],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
    )


def transfer_files_striped(files, target, remote, base_options, mux, transfer_error, *, parallel=6, timeout=600):
    if not re.fullmatch(r'/srv/journey-next-production/canary/exploration-runs/[0-9]+-[0-9]+-activate', remote):
        raise transfer_error('INVALID_REMOTE_DIRECTORY')
    for path in files:
        if not path.is_file() or path.is_symlink() or not re.fullmatch(r'[A-Za-z0-9_.-]+', path.name):
            raise transfer_error('INVALID_PACKAGE_FILE')
    slot_Count = min(max(1, parallel), max(1, len(files)))
    slot_muxes = [f'{mux}-s{idx}' if mux else '' for idx in range(slot_Count)]
    free_slots = list(range(slot_Count))
    queue = [(path, 0) for path in files]
    active = []
    completed = 0
    completed_bytes = 0
    total_bytes = sum(path.stat().st_size for path in files)
    last_report = time.monotonic()
    try:
        while active or queue:
            while queue and free_slots:
                path, retries = queue.pop(0)
                slot = free_slots.pop(0)
                slot_opts = list(base_options)
                if slot_muxes[slot]:
                    slot_opts.extend([
                        '-o', 'ControlMaster=auto',
                        '-o', 'ControlPath=' + slot_muxes[slot],
                        '-o', 'ControlPersist=600',
                    ])
                process = subprocess.Popen(
                    ['scp', *slot_opts, str(path), f'root@{target}:{remote}/{path.name}'],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                active.append((process, path, retries, slot, time.monotonic()))
                if queue and free_slots and retries == 0 and completed < slot_Count:
                    time.sleep(0.2)
            for entry in list(active):
                process, path, retries, slot, started = entry
                result = process.poll()
                if result is None:
                    if time.monotonic() - started >= timeout:
                        process.kill()
                        process.wait()
                        active.remove(entry)
                        close_mux_socket(slot_muxes[slot], target)
                        if retries < 2:
                            free_slots.append(slot)
                            queue.insert(0, (path, retries + 1))
                        else:
                            raise transfer_error('PACKAGE_TRANSFER_TIMEOUT:' + path.name)
                elif result != 0:
                    active.remove(entry)
                    close_mux_socket(slot_muxes[slot], target)
                    if retries < 2:
                        time.sleep(1)
                        free_slots.append(slot)
                        queue.insert(0, (path, retries + 1))
                    else:
                        raise transfer_error('PACKAGE_TRANSFER_FAILED:' + path.name)
                else:
                    active.remove(entry)
                    free_slots.append(slot)
                    completed += 1
                    completed_bytes += path.stat().st_size
                    print('TRANSFERRED ' + path.name, flush=True)
            now = time.monotonic()
            if now - last_report >= 30 or (not queue and not active):
                print(json.dumps({
                    'step': 'PACKAGE_TRANSFER',
                    'files_completed': completed,
                    'files_total': len(files),
                    'bytes_completed': completed_bytes,
                    'bytes_total': total_bytes,
                }), flush=True)
                last_report = now
            if active:
                time.sleep(0.5)
    finally:
        for process, _, _, _, _ in active:
            if process.poll() is None:
                process.kill()
            process.wait()
        for slot_mux in slot_muxes:
            try:
                close_mux_socket(slot_mux, target)
            except Exception:
                pass


def main():
    package = Path(os.environ['PACKAGE_DIR'])
    manifest = json.loads((package / 'manifest.json').read_text())
    candidate = os.environ.get('CANDIDATE') or os.environ['GITHUB_SHA']
    assert manifest['candidate'] == candidate and manifest['base_release'].endswith('/' + BASE), 'RELEASE_PIN'
    remote = os.environ['REMOTE_PACKAGE']
    files = sorted(package.iterdir())
    base_options = ['-i', os.environ['SSH_KEY'], '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
                    '-o', 'ConnectTimeout=25', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=4',
                    '-o', 'StrictHostKeyChecking=accept-new', '-o', 'UserKnownHostsFile=' + os.environ['SSH_KNOWN']]
    mux = os.environ.get('SSH_MUX', '').strip()
    inv_options = list(base_options)
    if mux:
        inv_options.extend(['-o', 'ControlMaster=auto', '-o', 'ControlPath=' + mux, '-o', 'ControlPersist=600'])

    probe_script = remote_probe([p.name for p in files], remote, candidate)

    def inventory():
        uploaded = run_inventory_probe(
            lambda src: subprocess.run(
                ['ssh', *inv_options, 'root@' + os.environ['JOURNEY_HOST'], 'python3 -'],
                input=src, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
            ),
            probe_script,
        )
        if os.environ.get('RESUME_RUN'):
            verify_resume_package(package, uploaded)
        return uploaded

    resume = load('learner_roster_upload_retry', 'deploy/academy-results-release/resume_transfer.py')
    transfer = load('learner_roster_upload', 'deploy/exploration-release/transfer_package.py')
    resume.resume_upload(
        files, inventory,
        lambda pending: transfer_files_striped(
            pending, os.environ['JOURNEY_HOST'], remote, base_options, mux, transfer.TransferError, parallel=6
        ),
        transfer.TransferError,
        attempts=15,
    )


if __name__ == '__main__':
    main()
