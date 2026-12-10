"""Resume the exact approved package before activation, retaining verified chunks."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]
CANDIDATE = '8f89379261a45baa5de3356353faa7d34b5ff787'
SOURCE_RUN = '48526328151'
REMOTE = '/srv/journey-next-production/canary/exploration-runs/' + SOURCE_RUN + '-1-activate'


def files_to_send(files, inventory):
    if not isinstance(inventory, dict):
        raise ValueError('INVALID_INVENTORY')
    names = {path.name for path in files}
    if set(inventory) - names:
        raise ValueError('UNKNOWN_REMOTE_FILE')
    for name, digest in inventory.items():
        if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError('INVALID_REMOTE_DIGEST')
    pending = []
    for path in files:
        if path.is_symlink() or not path.is_file() or not re.fullmatch('[A-Za-z0-9_.-]+', path.name):
            raise ValueError('INVALID_PACKAGE_FILE')
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if inventory.get(path.name) != digest:
            pending.append(path)
    return pending


def remote_probe(names):
    if any(not re.fullmatch('[A-Za-z0-9_.-]+', name) for name in names):
        raise ValueError('INVALID_PACKAGE_FILE')
    # Read only. An existing release/backup means activation already began and
    # requires a separate recovery analysis, never this upload-only continuation.
    return '''import hashlib,json,os,pathlib,socket
assert socket.gethostname() == 'journey-next-staging', 'HOST'
root=pathlib.Path('/srv/journey-next-production/canary')
assert root.resolve() == root, 'ROOT_SYMLINK'
assert (root/'current').resolve() == root/'releases'/'aafa77bee610ffbd0bd2634c1971585bfed82219-feishu-points-enabled', 'CURRENT_CHANGED'
folder=pathlib.Path(REMOTE)
assert folder.is_dir() and folder.resolve() == folder, 'PACKAGE_PATH'
assert folder.stat().st_uid == 0, 'PACKAGE_OWNER'
for target in (root/'releases'/(CANDIDATE+'-academy-results'), root/'backups'/('academy-results-'+CANDIDATE)):
    assert not os.path.lexists(target), 'ACTIVATION_ALREADY_STARTED'
result={}
allowed=set(NAMES)
for path in folder.iterdir():
    assert path.name in allowed and not path.is_symlink() and path.is_file(), 'UNEXPECTED_PACKAGE_ENTRY'
    with path.open('rb') as stream:
        result[path.name]=hashlib.file_digest(stream,'sha256').hexdigest()
print(json.dumps(result))
'''.replace('REMOTE', repr(REMOTE)).replace('CANDIDATE', repr(CANDIDATE)).replace('NAMES', repr(names))


def main():
    if os.environ['REMOTE_PACKAGE'] != REMOTE or os.environ['CANDIDATE'] != CANDIDATE:
        raise ValueError('RELEASE_PIN')
    package = Path(os.environ['PACKAGE_DIR'])
    files = sorted(package.iterdir())
    manifest = json.loads((package/'manifest.json').read_text())
    if manifest['candidate'] != CANDIDATE or str(manifest['package_run_id']) != '48523626104':
        raise ValueError('PACKAGE_PIN')
    options = ['-i', os.environ['SSH_KEY'], '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
               '-o', 'ConnectTimeout=20', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
               '-o', 'StrictHostKeyChecking=accept-new', '-o', 'UserKnownHostsFile='+os.environ['SSH_KNOWN']]
    def inventory():
        probe = subprocess.run(['ssh', *options, 'root@'+os.environ['JOURNEY_HOST'], 'python3 -'],
                               input=remote_probe([path.name for path in files]), text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
        if probe.returncode:
            raise ValueError('REMOTE_RESUME_PRECONDITION')
        return json.loads(probe.stdout)
    spec = importlib.util.spec_from_file_location('transfer', ROOT/'deploy/exploration-release/transfer_package.py')
    transfer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(transfer)
    resume_upload(files, inventory,
                  lambda pending: transfer.transfer_files(pending, os.environ['JOURNEY_HOST'], REMOTE, options),
                  transfer.TransferError)


def resume_upload(files, inventory, send, transfer_error, *, attempts=5, sleep=time.sleep):
    # Recheck the original production pointer and every uploaded checksum before
    # each bounded retry. Never retry activation or a failed safety precondition.
    for attempt in range(1, attempts + 1):
        pending = files_to_send(files, inventory())
        print(json.dumps({'step':'VERIFIED_UPLOAD_RESUME', 'attempt':attempt,
                          'verified_files':len(files)-len(pending), 'remaining_files':len(pending),
                          'remaining_bytes':sum(p.stat().st_size for p in pending)}), flush=True)
        if not pending:
            return
        try:
            send(pending)
        except transfer_error as error:
            if (attempt == attempts or not str(error).startswith(
                    ('PACKAGE_TRANSFER_FAILED:', 'PACKAGE_TRANSFER_TIMEOUT:'))):
                raise
            print(json.dumps({'step':'UPLOAD_RETRY', 'attempt':attempt,
                              'activation_started':False}), flush=True)
            sleep(5)
            continue
        if files_to_send(files, inventory()):
            raise ValueError('POST_UPLOAD_CHECKSUM')
        return



if __name__ == '__main__':
    main()
