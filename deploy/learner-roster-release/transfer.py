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
BASE = 'b87d88a494508dd2a6d0a8415c365c96cf4b581e-learner-roster'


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
    # An interrupted upload must already contain the same build and file list.
    for name in ('manifest.json', 'SHA256SUMS'):
        if uploaded.get(name) != hashlib.sha256((package / name).read_bytes()).hexdigest():
            raise ValueError('RESUME_PACKAGE_CHANGED')


def main():
    package = Path(os.environ['PACKAGE_DIR'])
    manifest = json.loads((package / 'manifest.json').read_text())
    candidate = os.environ.get('CANDIDATE') or os.environ['GITHUB_SHA']
    assert manifest['candidate'] == candidate and manifest['base_release'].endswith('/' + BASE), 'RELEASE_PIN'
    remote = os.environ['REMOTE_PACKAGE']
    files = sorted(package.iterdir())
    options = ['-i', os.environ['SSH_KEY'], '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
               '-o', 'ConnectTimeout=25', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=4',
               '-o', 'StrictHostKeyChecking=accept-new', '-o', 'UserKnownHostsFile=' + os.environ['SSH_KNOWN']]
    mux = os.environ.get('SSH_MUX', '').strip()
    if mux:
        options.extend(['-o', 'ControlMaster=auto', '-o', 'ControlPath=' + mux, '-o', 'ControlPersist=600'])

    probe_script = remote_probe([p.name for p in files], remote, candidate)

    def inventory():
        uploaded = run_inventory_probe(
            lambda src: subprocess.run(
                ['ssh', *options, 'root@' + os.environ['JOURNEY_HOST'], 'python3 -'],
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
        lambda pending: transfer.transfer_files(pending, os.environ['JOURNEY_HOST'], remote, options, parallel=4),
        transfer.TransferError,
        attempts=15,
    )


if __name__ == '__main__':
    main()
