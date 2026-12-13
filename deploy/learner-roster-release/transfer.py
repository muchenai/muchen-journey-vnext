"""Retry only verified package uploads; never retry activation or reset data."""
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]
BASE = 'c0fbe24438846fcde89ac81297648c59ef90a087-archive-reset'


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


def main():
    package = Path(os.environ['PACKAGE_DIR'])
    manifest = json.loads((package / 'manifest.json').read_text())
    candidate = os.environ['GITHUB_SHA']
    assert manifest['candidate'] == candidate and manifest['base_release'].endswith('/' + BASE), 'RELEASE_PIN'
    remote = os.environ['REMOTE_PACKAGE']
    files = sorted(package.iterdir())
    options = ['-i', os.environ['SSH_KEY'], '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
               '-o', 'ConnectTimeout=20', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
               '-o', 'StrictHostKeyChecking=accept-new', '-o', 'UserKnownHostsFile=' + os.environ['SSH_KNOWN']]

    def inventory():
        result = subprocess.run(['ssh', *options, 'root@' + os.environ['JOURNEY_HOST'], 'python3 -'],
            input=remote_probe([p.name for p in files], remote, candidate), text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
        if result.returncode:
            raise ValueError('REMOTE_UPLOAD_PRECONDITION')
        return json.loads(result.stdout)

    resume = load('learner_roster_upload_retry', 'deploy/academy-results-release/resume_transfer.py')
    transfer = load('learner_roster_upload', 'deploy/exploration-release/transfer_package.py')
    resume.resume_upload(files, inventory,
        lambda pending: transfer.transfer_files(pending, os.environ['JOURNEY_HOST'], remote, options),
        transfer.TransferError)


if __name__ == '__main__':
    main()
