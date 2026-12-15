"""Validate the new production pin and upload-only retry boundary."""
import hashlib
import importlib.util
import io
from pathlib import Path
from unittest.mock import patch
import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('learner_roster_upload', ROOT / 'deploy/learner-roster-release/transfer.py')
resume = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resume)
prep_spec = importlib.util.spec_from_file_location('learner_roster_resume_prepared', ROOT / 'deploy/learner-roster-release/resume_prepared.py')
resume_prepared = importlib.util.module_from_spec(prep_spec)
prep_spec.loader.exec_module(resume_prepared)
CANDIDATE = 'a' * 40
REMOTE = '/srv/journey-next-production/canary/exploration-runs/1234-1-activate'


@pytest.mark.parametrize('state', ['clean', 'release', 'backup', 'unknown', 'symlink', 'owner', 'current'])
def test_remote_probe_fails_before_transfer_when_activation_started_or_path_unsafe(tmp_path, state):
    root = tmp_path / 'canary'
    folder = root / 'exploration-runs' / '1234-1-activate'
    folder.mkdir(parents=True)
    base = root / 'releases' / 'c8f8f82a5675242547b5c9fe0eff1313645f7a47-learner-roster'
    base.mkdir(parents=True)
    (root / 'current').symlink_to(base if state != 'current' else root / 'wrong')
    (folder / 'api.part0000').write_bytes(b'chunk')
    if state == 'release':
        (root / 'releases' / (CANDIDATE + '-learner-roster')).mkdir(parents=True)
    elif state == 'backup':
        (root / 'backups' / ('learner-roster-' + CANDIDATE)).mkdir(parents=True)
    elif state == 'unknown':
        (folder / 'unexpected').write_bytes(b'x')
    elif state == 'symlink':
        (folder / 'api.part0000').unlink()
        (folder / 'api.part0000').symlink_to(tmp_path / 'outside')
    source = resume.remote_probe(['api.part0000'], REMOTE, CANDIDATE).replace('/srv/journey-next-production/canary', root.as_posix())
    source = source.replace('.st_uid == 0', '.st_uid == -1' if state == 'owner' else ".st_uid == getattr(os, 'getuid', lambda: 0)()")
    with patch('socket.gethostname', return_value='journey-next-staging'), patch('sys.stdout', new_callable=io.StringIO) as out:
        if state == 'clean':
            exec(source, {})
            assert hashlib.sha256(b'chunk').hexdigest() in out.getvalue()
        else:
            reason = ('ACTIVATION_ALREADY_STARTED' if state in ('release', 'backup')
                      else ('CURRENT_CHANGED' if state == 'current'
                            else ('PACKAGE_OWNER' if state == 'owner' else 'UNEXPECTED_PACKAGE_ENTRY')))
            with pytest.raises(AssertionError, match=reason):
                exec(source, {})


def test_workflow_preserves_approval_and_artifact_checks():
    workflow = (ROOT / '.github/workflows/learner-roster-release.yml').read_text()
    assert 'environment: production-canary-uat' in workflow
    assert 'cancel-in-progress: false' in workflow
    assert 'inputs.expected_commit == github.sha' in workflow
    assert 'run["head_sha"]' in workflow or "run['head_sha']==p['candidate']" in workflow
    assert 'sha256sum -c SHA256SUMS && python3 activate.py' in workflow
    assert 'RELEASE_PROFILE: learner-roster' in workflow
    assert 'python3 deploy/learner-roster-release/transfer.py' in workflow
    assert 'deploy/learner-roster-release/reclaim_retired_images.py' in workflow
    assert 'ControlMaster=auto' in workflow
    assert 'SSH_HANDSHAKE_RETRY' in workflow
    assert 'EXCHANGE_ENABLED' not in workflow
    assert "source['head_sha']==candidate" in workflow
    assert "source['run_attempt']==1" in workflow
    assert "source['conclusion'] in ('failure','cancelled','timed_out')" in workflow
    assert 'exploration-runs/$RESUME_RUN-1-activate' in workflow
    assert 'deploy/learner-roster-release/resume_prepared.py' in workflow
    assert 'schema-upgrade-prepared.json' in workflow


def test_resume_reuses_only_matching_chunks_of_the_same_package(tmp_path):
    upload = resume.load('verified_resume', 'deploy/academy-results-release/resume_transfer.py')
    files = [tmp_path / name for name in ('manifest.json', 'SHA256SUMS', 'web.part0001', 'web.part0002', 'web.part0003')]
    for path in files:
        path.write_bytes(path.name.encode())
    inventory = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in files[:-1]}
    inventory['web.part0002'] = '0' * 64
    resume.verify_resume_package(tmp_path, inventory)
    # Resuming an upload interrupted before reaching manifest.json alphabetically is valid when SHA256SUMS matches.
    resume.verify_resume_package(tmp_path, {k: v for k, v in inventory.items() if k != 'manifest.json'})
    assert upload.files_to_send(files, inventory) == files[-2:]
    for name in ('manifest.json', 'SHA256SUMS'):
        for wrong in ('0' * 64, None):
            with pytest.raises(ValueError, match='RESUME_PACKAGE_CHANGED'):
                resume.verify_resume_package(tmp_path, {**inventory, name: wrong})
    with pytest.raises(ValueError, match='RESUME_PACKAGE_CHANGED'):
        resume.verify_resume_package(tmp_path, {'api.part0000': '1' * 64})


def test_striped_transfer_uses_independent_mux_sockets_and_retries_single_file(tmp_path):
    files = []
    for idx in range(4):
        p = tmp_path / f'api.part000{idx}'
        p.write_bytes(b'x' * 16)
        files.append(p)
    launched = []
    closed = []
    attempts_by_cmd = {}

    class FakeProc:
        def __init__(self, cmd):
            launched.append(cmd)
            target = cmd[-1]
            attempts_by_cmd[target] = attempts_by_cmd.get(target, 0) + 1
            # Simulate one transient handshake failure on part0001 first try
            self._rc = 255 if ('api.part0001' in target and attempts_by_cmd[target] == 1) else 0

        def poll(self):
            return self._rc

        def kill(self):
            pass

        def wait(self):
            return self._rc

    class Err(RuntimeError):
        pass

    with patch.object(resume.subprocess, 'Popen', side_effect=lambda cmd, **kw: FakeProc(cmd)), \
         patch.object(resume, 'close_mux_socket', side_effect=lambda s, t: closed.append((s, t))), \
         patch.object(resume.time, 'sleep', lambda _: None):
        resume.transfer_files_striped(
            files, '10.0.0.1', REMOTE, ['-o', 'BatchMode=yes'], '/tmp/jmux', Err, parallel=3
        )
    mux_paths = {arg.split('=', 1)[1] for cmd in launched for arg in cmd if arg.startswith('ControlPath=')}
    assert mux_paths == {'/tmp/jmux-s0', '/tmp/jmux-s1', '/tmp/jmux-s2'}
    assert len(launched) == 5
    assert ('/tmp/jmux-s0', '10.0.0.1') in closed


def test_inventory_probe_retries_only_ssh_transport_disconnects():
    from types import SimpleNamespace
    calls = []
    responses = [
        SimpleNamespace(returncode=255, stdout='', stderr='Connection closed by port 22'),
        SimpleNamespace(returncode=255, stdout='', stderr='Connection closed by port 22'),
        SimpleNamespace(returncode=0, stdout='{"api.part0000": "' + 'b' * 64 + '"}', stderr=''),
    ]
    sleeps = []
    result = resume.run_inventory_probe(
        lambda src: (calls.append(src), responses.pop(0))[1],
        'probe()',
        attempts=5,
        sleep=sleeps.append,
    )
    assert result == {'api.part0000': 'b' * 64}
    assert len(calls) == 3 and len(sleeps) == 2

    fail_calls = []
    with pytest.raises(ValueError, match='REMOTE_UPLOAD_PRECONDITION'):
        resume.run_inventory_probe(
            lambda src: (fail_calls.append(src), SimpleNamespace(returncode=1, stdout='', stderr='ACTIVATION_ALREADY_STARTED'))[1],
            'probe()',
            attempts=5,
            sleep=lambda _: None,
        )
    assert len(fail_calls) == 1


def test_prepared_resume_validates_scripts_manifest_and_interrupted_backup(tmp_path):
    pkg = tmp_path.resolve() / 'pkg'
    pkg.mkdir()
    hashes = {}
    for name in resume_prepared.EXPECTED_SCRIPTS:
        (pkg / name).write_bytes(name.encode())
        hashes[name] = hashlib.sha256(name.encode()).hexdigest()
    (pkg / '__pycache__').mkdir()
    (pkg / '__pycache__' / 'activate.cpython-314.pyc').write_bytes(b'bytecode')
    resume_prepared.verify_remote_package(pkg, hashes)

    (pkg / 'extra.py').write_bytes(b'nope')
    with pytest.raises(AssertionError, match='UNEXPECTED_REMOTE_PACKAGE_ENTRIES'):
        resume_prepared.verify_remote_package(pkg, hashes)
    (pkg / 'extra.py').unlink()

    original = {
        'candidate': CANDIDATE,
        'package_run_id': '49300131067',
        'migrations': {'from': '0073_mall_exchange_delivery', 'to': '0073_mall_exchange_delivery'},
        'images': {'api': 'sha256:' + '1' * 64, 'web': 'sha256:' + '2' * 64, 'dbrestore': 'ghcr.io/x@sha256:' + '3' * 64},
        'old_images': {},
    }
    old_images = {'api': 'sha256:' + '4' * 64, 'web': 'sha256:' + '5' * 64}
    prepared = {
        **original,
        'images': {**original['images'], 'api': 'sha256:' + '6' * 64, 'web': 'sha256:' + '7' * 64},
        'old_images': old_images,
    }
    resume_prepared.validate_prepared_manifest(
        prepared, original, old_images, candidate=CANDIDATE, package_run_id='49300131067', activated=False
    )
    with pytest.raises(AssertionError, match='ALREADY_ACTIVATED'):
        resume_prepared.validate_prepared_manifest(
            prepared, original, old_images, candidate=CANDIDATE, package_run_id='49300131067', activated=True
        )

    backup = tmp_path.resolve() / 'backup'
    backup.mkdir()
    (backup / 'before.json').write_text('{}')
    (backup / 'restored.json').write_text('{}')
    (backup / 'migration-rehearsal.json').write_text('{}')
    (backup / 'canary.dump').write_bytes(b'temp-dump')
    resume_prepared.verify_and_sanitize_interrupted_backup(backup)
    assert not (backup / 'canary.dump').exists()
    assert (backup / 'migration-rehearsal.json').exists()

    (backup / 'curriculum-initialization.json').write_text('{}')
    with pytest.raises(AssertionError, match='PAST_PRE_SWITCH_BOUNDARY'):
        resume_prepared.verify_and_sanitize_interrupted_backup(backup)


def test_build_runner_payload_handles_real_packaged_directory_and_pycache(tmp_path, monkeypatch):
    from test_feishu_points_package import handoff, packager, CANDIDATE as PKG_CANDIDATE, RUN as PKG_RUN
    build, output = tmp_path / 'build', tmp_path / 'package'
    handoff(build)
    for k, v in dict(RELEASE_PROFILE='learner-roster', CANDIDATE=PKG_CANDIDATE, PACKAGE_RUN=PKG_RUN).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(packager, 'verify_files', lambda *args: None)
    packager.package(build, output)
    (output / '__pycache__').mkdir()
    (output / '__pycache__' / 'image_transport.cpython-314.pyc').write_bytes(b'x')

    monkeypatch.setattr(
        'image_transport.source_config_digest',
        lambda stream, expected: 'sha256:' + '9' * 64,
        raising=False,
    )
    (output / 'image_transport.py').write_text(
        "def source_config_digest(stream, expected):\n    return 'sha256:' + '9' * 64\n",
        encoding='utf-8',
    )
    (output / 'SHA256SUMS').write_text('recomputed\n', encoding='utf-8')

    payload = resume_prepared.build_runner_payload(
        build,
        output,
        candidate=PKG_CANDIDATE,
        package_run_id=PKG_RUN,
        resume_run_id='49303282558',
        resume_tag='49364499311-1',
        backup_key='k' * 40,
    )
    assert payload['candidate'] == PKG_CANDIDATE
    assert set(payload['source_hashes']) == resume_prepared.EXPECTED_SCRIPTS
    assert payload['config_digests'] == {'api': 'sha256:' + '9' * 64, 'web': 'sha256:' + '9' * 64}
