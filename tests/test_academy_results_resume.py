"""An upload continuation must not reuse corrupted chunks or repeat activation."""
import hashlib
import importlib.util
import io
from pathlib import Path
from unittest.mock import patch
import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('academy_results_resume', ROOT/'deploy/academy-results-release/resume_transfer.py')
resume = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resume)


def test_skips_only_complete_matching_files(tmp_path):
    paths = [tmp_path/name for name in ('api.part0000','api.part0001','manifest.json')]
    for path in paths:
        path.write_bytes(b'complete')
    good = hashlib.sha256(b'complete').hexdigest()
    bad = hashlib.sha256(b'partial').hexdigest()
    assert resume.files_to_send(paths, {'api.part0000':good,'api.part0001':bad}) == paths[1:]
    assert resume.files_to_send(paths, {p.name:good for p in paths}) == []


@pytest.mark.parametrize('inventory', [[], {'other':'a'*64}, {'api.part0000':'invalid'}, {'api.part0000':None}])
def test_rejects_untrusted_inventory(tmp_path, inventory):
    path=tmp_path/'api.part0000'
    path.write_bytes(b'x')
    with pytest.raises(ValueError):
        resume.files_to_send([path], inventory)


@pytest.mark.parametrize('state', ['clean','release','backup','unknown','symlink','owner','current'])
def test_remote_probe_fails_before_transfer_when_activation_started_or_path_unsafe(tmp_path, state):
    root=tmp_path/'canary'
    folder=root/'exploration-runs'/'48526328151-1-activate'
    folder.mkdir(parents=True)
    base=root/'releases'/'aafa77bee610ffbd0bd2634c1971585bfed82219-feishu-points-enabled'
    base.mkdir(parents=True)
    (root/'current').symlink_to(base if state != 'current' else root/'wrong')
    (folder/'api.part0000').write_bytes(b'chunk')
    if state == 'release':
        (root/'releases'/(resume.CANDIDATE+'-academy-results')).mkdir(parents=True)
    elif state == 'backup':
        (root/'backups'/('academy-results-'+resume.CANDIDATE)).mkdir(parents=True)
    elif state == 'unknown':
        (folder/'unexpected').write_bytes(b'x')
    elif state == 'symlink':
        (folder/'api.part0000').unlink()
        (folder/'api.part0000').symlink_to(tmp_path/'outside')
    source=resume.remote_probe(['api.part0000']).replace('/srv/journey-next-production/canary', str(root))
    source=source.replace('.st_uid == 0', '.st_uid == -1' if state == 'owner' else '.st_uid == os.getuid()')
    with patch('socket.gethostname', return_value='journey-next-staging'), patch('sys.stdout', new_callable=io.StringIO) as out:
        if state == 'clean':
            exec(source, {})
            assert hashlib.sha256(b'chunk').hexdigest() in out.getvalue()
        else:
            reason = 'ACTIVATION_ALREADY_STARTED' if state in ('release','backup') else ('CURRENT_CHANGED' if state == 'current' else ('PACKAGE_OWNER' if state == 'owner' else 'UNEXPECTED_PACKAGE_ENTRY'))
            with pytest.raises(AssertionError, match=reason):
                exec(source, {})


def test_continuation_retains_approval_pins_and_complete_checksum_gate():
    text=(ROOT/'.github/workflows/academy-results-resume.yml').read_text()
    assert 'environment: production-canary-uat' in text
    assert 'cancel-in-progress: false' in text
    assert 'timeout-minutes: 240' in text
    assert "source['status']=='completed'" in text
    assert "source['run_attempt']==1" in text
    assert "source['head_sha']==p['candidate']" in text
    assert 'sha256sum -c SHA256SUMS && python3 activate.py' in text
    assert resume.REMOTE in text
    assert "PACKAGE_RUN: '48523626104'" in text


class NetworkError(RuntimeError):
    pass


def test_retry_rechecks_checksums_and_only_sends_remaining_files(tmp_path):
    first, second = [tmp_path/name for name in ('api.part0000','api.part0001')]
    first.write_bytes(b'first')
    second.write_bytes(b'second')
    remote, calls, sleeps = {}, [], []
    def inventory():
        return dict(remote)
    def send(paths):
        calls.append([p.name for p in paths])
        if len(calls) == 1:
            remote[first.name] = hashlib.sha256(first.read_bytes()).hexdigest()
            remote[second.name] = hashlib.sha256(b'partial').hexdigest()
            raise NetworkError('PACKAGE_TRANSFER_FAILED:api.part0001')
        for p in paths:
            remote[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
    resume.resume_upload([first,second], inventory, send, NetworkError, sleep=sleeps.append)
    assert calls == [[first.name,second.name],[second.name]]
    assert sleeps == [5]


def test_retry_is_bounded_and_does_not_hide_failure(tmp_path):
    p=tmp_path/'api.part0000'
    p.write_bytes(b'x')
    calls=[]
    def send(paths):
        calls.append(paths)
        raise NetworkError('PACKAGE_TRANSFER_TIMEOUT:api.part0000')
    with pytest.raises(NetworkError):
        resume.resume_upload([p], lambda:{}, send, NetworkError, attempts=3, sleep=lambda _:None)
    assert len(calls)==3


def test_rejects_checksum_mismatch_after_successful_transfer(tmp_path):
    p=tmp_path/'api.part0000'
    p.write_bytes(b'x')
    with pytest.raises(ValueError, match='POST_UPLOAD_CHECKSUM'):
        resume.resume_upload([p], lambda:{}, lambda _:None, NetworkError)


def test_safety_failure_is_not_retried(tmp_path):
    p=tmp_path/'api.part0000'
    p.write_bytes(b'x')
    calls=[]
    def send(paths):
        calls.append(paths)
        raise NetworkError('INVALID_REMOTE_DIRECTORY')
    with pytest.raises(NetworkError, match='INVALID_REMOTE_DIRECTORY'):
        resume.resume_upload([p], lambda:{}, send, NetworkError, sleep=lambda _:pytest.fail('unsafe retry'))
    assert len(calls)==1


def test_fully_uploaded_package_skips_transfer(tmp_path):
    p=tmp_path/'api.part0000'
    p.write_bytes(b'x')
    resume.resume_upload([p], lambda:{p.name:hashlib.sha256(b'x').hexdigest()},
                         lambda _:pytest.fail('duplicate upload'), NetworkError)


def test_workflow_reconstructs_original_controls_and_preserves_points_profile():
    text=(ROOT/'.github/workflows/academy-results-resume.yml').read_text()
    assert 'ref: '+resume.CANDIDATE in text
    assert 'path: original-candidate' in text
    assert 'run: python3 original-candidate/deploy/dynamic-exploration-release/package.py' in text
    assert 'RELEASE_PROFILE: academy-results' in text
    assert 'EXCHANGE_ENABLED' not in text and 'FEISHU_MALL_' not in text
