"""Validate the new production pin and upload-only retry boundary."""
import hashlib
import importlib.util
import io
from pathlib import Path
from unittest.mock import patch
import pytest
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('archive_reset_upload', ROOT/'deploy/archive-reset-release/transfer.py')
resume = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resume)
CANDIDATE = 'a' * 40
REMOTE = '/srv/journey-next-production/canary/exploration-runs/1234-1-activate'

@pytest.mark.parametrize('state', ['clean','release','backup','unknown','symlink','owner','current'])
def test_remote_probe_fails_before_transfer_when_activation_started_or_path_unsafe(tmp_path, state):
    root=tmp_path/'canary'
    folder=root/'exploration-runs'/'1234-1-activate'
    folder.mkdir(parents=True)
    base=root/'releases'/'8f89379261a45baa5de3356353faa7d34b5ff787-academy-results'
    base.mkdir(parents=True)
    (root/'current').symlink_to(base if state != 'current' else root/'wrong')
    (folder/'api.part0000').write_bytes(b'chunk')
    if state == 'release':
        (root/'releases'/(CANDIDATE+'-archive-reset')).mkdir(parents=True)
    elif state == 'backup':
        (root/'backups'/('archive-reset-'+CANDIDATE)).mkdir(parents=True)
    elif state == 'unknown':
        (folder/'unexpected').write_bytes(b'x')
    elif state == 'symlink':
        (folder/'api.part0000').unlink()
        (folder/'api.part0000').symlink_to(tmp_path/'outside')
    source=resume.remote_probe(['api.part0000'], REMOTE, CANDIDATE).replace('/srv/journey-next-production/canary', str(root))
    source=source.replace('.st_uid == 0', '.st_uid == -1' if state == 'owner' else '.st_uid == os.getuid()')
    with patch('socket.gethostname', return_value='journey-next-staging'), patch('sys.stdout', new_callable=io.StringIO) as out:
        if state == 'clean':
            exec(source, {})
            assert hashlib.sha256(b'chunk').hexdigest() in out.getvalue()
        else:
            reason = 'ACTIVATION_ALREADY_STARTED' if state in ('release','backup') else ('CURRENT_CHANGED' if state == 'current' else ('PACKAGE_OWNER' if state == 'owner' else 'UNEXPECTED_PACKAGE_ENTRY'))
            with pytest.raises(AssertionError, match=reason):
                exec(source, {})


def test_workflow_preserves_approval_and_artifact_checks():
    workflow=(ROOT/'.github/workflows/archive-reset-release.yml').read_text()
    assert 'environment: production-canary-uat' in workflow
    assert 'cancel-in-progress: false' in workflow
    assert 'inputs.expected_commit == github.sha' in workflow
    assert 'run["head_sha"]' in workflow or "run['head_sha']==p['candidate']" in workflow
    assert 'sha256sum -c SHA256SUMS && python3 activate.py' in workflow
    assert 'RELEASE_PROFILE: archive-reset' in workflow
    assert 'python3 deploy/archive-reset-release/transfer.py' in workflow
    assert 'EXCHANGE_ENABLED' not in workflow
