"""Resume a pre-switch interrupted learner-roster release using already imported verified images."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import traceback

sys.dont_write_bytecode = True

ROOT = Path('/srv/journey-next-production/canary')
EXPECTED_SCRIPTS = frozenset({
    'SHA256SUMS',
    'activate.py',
    'canary_schema_upgrade.py',
    'catalog_actor.py',
    'db_facts.py',
    'db_facts_control.py',
    'diagnose_backup.py',
    'disk_space.py',
    'dynamic_release.py',
    'facts_guard.py',
    'grant_runtime.py',
    'image_transport.py',
    'manifest.json',
    'prepare.py',
    'restore_backup.py',
    'wp31_database_snapshot.py',
})
ALLOWED_INTERRUPTED_BACKUP_FILES = frozenset({
    'before.json',
    'restored.json',
    'migration-rehearsal.json',
    'canary.dump',
    'verify.dump',
    'canary.dump.enc',
    'backup-receipt.json',
    'restore.env',
})
TEMP_INTERRUPTED_FILES = frozenset({'canary.dump', 'verify.dump', 'restore.env'})
CHECKPOINT = 'START'


def checkpoint(step: str) -> None:
    global CHECKPOINT
    CHECKPOINT = step
    print(json.dumps({'step': step}), flush=True)


def sha256_file(path: Path) -> str:
    resolved = path.resolve()
    assert path.is_file() and not path.is_symlink() and resolved.is_file(), 'UNSAFE_FILE'
    with resolved.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def verify_remote_package(package_dir: Path, source_hashes: dict[str, str]) -> None:
    assert package_dir.is_dir() and not package_dir.is_symlink() and package_dir.resolve() == package_dir, 'PACKAGE_DIR_UNSAFE'
    assert set(source_hashes) == EXPECTED_SCRIPTS, 'SOURCE_FILE_SET_CHANGED'
    actual_entries = {entry.name for entry in package_dir.iterdir() if entry.name != '__pycache__'}
    assert actual_entries == EXPECTED_SCRIPTS, 'UNEXPECTED_REMOTE_PACKAGE_ENTRIES'
    for name, expected in source_hashes.items():
        assert re.fullmatch(r'[0-9a-f]{64}', expected), 'INVALID_EXPECTED_HASH'
        target = package_dir / name
        assert target.resolve().parent == package_dir, 'PACKAGE_ENTRY_ESCAPED'
        assert sha256_file(target) == expected, 'REMOTE_SCRIPT_HASH_MISMATCH'


def validate_prepared_manifest(prepared: dict, original: dict, old_images: dict[str, str], *, candidate: str, package_run_id: str, activated: bool) -> None:
    assert not activated, 'ALREADY_ACTIVATED'
    assert original.get('candidate') == candidate, 'CANDIDATE_MISMATCH'
    assert original.get('package_run_id') == package_run_id, 'PACKAGE_RUN_MISMATCH'
    assert original.get('old_images') == {}, 'ORIGINAL_OLD_IMAGES_NOT_EMPTY'
    normalized = json.loads(json.dumps(prepared))
    for service in ('api', 'web'):
        image_id = prepared.get('images', {}).get(service, '')
        assert re.fullmatch(r'sha256:[0-9a-f]{64}', image_id), 'PREPARED_IMAGE_ID_INVALID'
        normalized['images'][service] = original['images'][service]
    assert prepared.get('old_images') == old_images, 'BASE_OLD_IMAGES_DRIFT'
    normalized['old_images'] = {}
    assert normalized == original, 'PREPARED_MANIFEST_DRIFT'


def verify_and_sanitize_interrupted_backup(backup_dir: Path) -> None:
    if not backup_dir.exists() and not backup_dir.is_symlink():
        return
    assert backup_dir.is_dir() and not backup_dir.is_symlink() and backup_dir.resolve() == backup_dir, 'BACKUP_DIR_UNSAFE'
    entries = list(backup_dir.iterdir())
    names = {entry.name for entry in entries}
    assert 'curriculum-initialization.json' not in names, 'PAST_PRE_SWITCH_BOUNDARY'
    assert names <= ALLOWED_INTERRUPTED_BACKUP_FILES, 'UNEXPECTED_BACKUP_ENTRY'
    for entry in entries:
        assert entry.is_file() and not entry.is_symlink(), 'BACKUP_ENTRY_NOT_REGULAR_FILE'
    for temp_name in TEMP_INTERRUPTED_FILES:
        temp_path = backup_dir / temp_name
        if temp_path.exists():
            temp_path.unlink()


def cleanup_interrupted_scratch_containers(candidate: str) -> None:
    short = candidate[:12]
    restore_name = f'journey-schema-restore-{short}'
    snapshot_name = f'journey-schema-snapshot-{short}'

    inspect_restore = subprocess.run(['docker', 'container', 'inspect', restore_name], capture_output=True, timeout=30)
    if inspect_restore.returncode == 0:
        rows = json.loads(inspect_restore.stdout)
        assert len(rows) == 1, 'RESTORE_INSPECT_COUNT'
        labels = (rows[0].get('Config') or {}).get('Labels') or {}
        assert labels.get('journey.operation') == 'academy-restore' and labels.get('journey.candidate') == candidate, 'FOREIGN_RESTORE_CONTAINER'
        assert subprocess.run(['docker', 'rm', '-f', '-v', restore_name], capture_output=True, timeout=60).returncode == 0, 'RESTORE_CONTAINER_CLEANUP_FAILED'

    inspect_net = subprocess.run(['docker', 'network', 'inspect', restore_name], capture_output=True, timeout=30)
    if inspect_net.returncode == 0:
        nets = json.loads(inspect_net.stdout)
        assert len(nets) == 1 and not (nets[0].get('Containers') or {}), 'RESTORE_NETWORK_IN_USE'
        assert subprocess.run(['docker', 'network', 'rm', restore_name], capture_output=True, timeout=60).returncode == 0, 'RESTORE_NETWORK_CLEANUP_FAILED'

    inspect_snap = subprocess.run(['docker', 'container', 'inspect', snapshot_name], capture_output=True, timeout=30)
    if inspect_snap.returncode == 0:
        assert subprocess.run(['docker', 'rm', '-f', snapshot_name], capture_output=True, timeout=60).returncode == 0, 'SNAPSHOT_CONTAINER_CLEANUP_FAILED'


def build_runner_payload(build_dir: Path, package_dir: Path, *, candidate: str, package_run_id: str, resume_run_id: str, resume_tag: str, backup_key: str) -> dict:
    build_dir = build_dir.resolve()
    package_dir = package_dir.resolve()
    source_hashes = {}
    for entry in sorted(package_dir.iterdir()):
        if entry.name == '__pycache__' or re.fullmatch(r'(api|web)\.part[0-9]{4}', entry.name):
            continue
        source_hashes[entry.name] = sha256_file(entry)
    assert set(source_hashes) == EXPECTED_SCRIPTS, 'RUNNER_SCRIPT_SET_MISMATCH'

    spec = importlib.util.spec_from_file_location('runner_image_transport', package_dir / 'image_transport.py')
    image_transport = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(image_transport)

    manifest = json.loads((package_dir / 'manifest.json').read_text(encoding='utf-8'))
    archive_manifest = json.loads((build_dir / 'image-archives.json').read_text(encoding='utf-8'))
    assert manifest['candidate'] == candidate and manifest['package_run_id'] == package_run_id, 'RUNNER_PACKAGE_PIN'

    config_digests = {}
    for service in ('api', 'web'):
        archive_entry = archive_manifest['images'][service]
        tar_path = build_dir / 'images' / archive_entry['file']
        with tar_path.open('rb') as stream:
            config_digests[service] = image_transport.source_config_digest(stream, manifest['archives'][service]['config_digest'])

    return {
        'candidate': candidate,
        'package_run_id': package_run_id,
        'resume_run_id': resume_run_id,
        'resume_tag': resume_tag,
        'backup_key': backup_key,
        'config_digests': config_digests,
        'source_hashes': source_hashes,
    }


def main() -> None:
    assert sys.platform == 'linux' and os.geteuid() == 0, 'LINUX_ROOT_REQUIRED'
    assert socket.gethostname() == 'journey-next-staging', 'UNEXPECTED_HOST'
    assert ROOT.resolve() == ROOT, 'ROOT_SYMLINK'
    os.umask(0o077)

    payload = json.loads(sys.stdin.read(200_000))
    required_keys = {'candidate', 'package_run_id', 'resume_run_id', 'resume_tag', 'backup_key', 'config_digests', 'source_hashes'}
    assert set(payload) == required_keys, 'PAYLOAD_KEYS_INVALID'
    candidate = payload['candidate']
    package_run_id = payload['package_run_id']
    resume_run_id = payload['resume_run_id']
    resume_tag = payload['resume_tag']
    assert re.fullmatch(r'[0-9a-f]{40}', candidate), 'CANDIDATE_INVALID'
    assert re.fullmatch(r'[1-9][0-9]*', package_run_id), 'PACKAGE_RUN_INVALID'
    assert re.fullmatch(r'[1-9][0-9]*', resume_run_id), 'RESUME_RUN_INVALID'
    assert re.fullmatch(r'[1-9][0-9]*-[1-9][0-9]*', resume_tag), 'RESUME_TAG_INVALID'
    assert set(payload['config_digests']) == {'api', 'web'}, 'CONFIG_DIGEST_KEYS'
    for digest in payload['config_digests'].values():
        assert re.fullmatch(r'sha256:[0-9a-f]{64}', digest), 'CONFIG_DIGEST_FORMAT'

    source_dir = ROOT / 'exploration-runs' / f'{resume_run_id}-1-activate'
    new_dir = ROOT / 'releases' / f'{candidate}-learner-roster'

    import fcntl
    fd = os.open(ROOT / '.schema-upgrade.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

        checkpoint('VERIFY_REMOTE_PACKAGE_SCRIPTS')
        verify_remote_package(source_dir, payload['source_hashes'])

        sys.path.insert(0, str(source_dir))
        spec = importlib.util.spec_from_file_location('original_learner_roster_activation', source_dir / 'activate.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        dynamic_release = sys.modules['dynamic_release']
        from restore_backup import install_safe_command_reporting
        from image_transport import verify_loaded_image
        install_safe_command_reporting(dynamic_release)

        checkpoint('CLEANUP_INTERRUPTED_RESTORE_SCRATCH')
        cleanup_interrupted_scratch_containers(candidate)

        assert new_dir.is_dir() and not new_dir.is_symlink() and new_dir.resolve() == new_dir, 'PREPARED_DIR_MISSING'
        original_manifest = json.loads(dynamic_release.read_file(source_dir / 'manifest.json'))
        prepared_state = json.loads(dynamic_release.read_file(new_dir / 'schema-upgrade-prepared.json'))

        release = module.LearnerRosterActivation(json.loads(json.dumps(original_manifest)), source_dir)
        validate_prepared_manifest(
            prepared_state['manifest'],
            original_manifest,
            release.old_images,
            candidate=candidate,
            package_run_id=package_run_id,
            activated=(new_dir / 'activation-receipt.json').exists(),
        )
        release.manifest = prepared_state['manifest']
        release.verify_base()
        release.verify_prepared()

        verify_and_sanitize_interrupted_backup(release.backup)
        release.backup = ROOT / 'backups' / f'learner-roster-{candidate}-resume-{resume_tag}'
        assert not release.backup.exists() and not release.backup.is_symlink(), 'RESUME_BACKUP_ALREADY_EXISTS'

        release.protected_runtime = dynamic_release.protected_containers()

        checkpoint('REVERIFY_LOADED_CANDIDATE_IMAGES')
        for service in ('api', 'web'):
            release.image_check(service, release.images[service], candidate)
            verify_loaded_image(release.images[service], payload['config_digests'][service])
        for service, ref in release.old_images.items():
            release.image_check(service, ref, release.base_api if service == 'api' else release.base_web)
        module.Upgrade.image_check(release, 'dbrestore', release.images['dbrestore'])

        release.verify_runtime_dependencies()
        release.verify_login_configuration()
        release.verify_restore_space()

        checkpoint('FRESH_BACKUP_AND_PROVE_RESTORE')
        release.backup_migrate(payload['backup_key'])

        checkpoint('ACTIVATE_PREPARED_RELEASE')
        release.activate()
        checkpoint('RELEASE_COMPLETE')


if __name__ == '__main__':
    if len(sys.argv) == 2 and sys.argv[1] == '--build-payload':
        out = build_runner_payload(
            Path(os.environ['BUILD_DIR']),
            Path(os.environ['PACKAGE_DIR']),
            candidate=os.environ['CANDIDATE'],
            package_run_id=os.environ['PACKAGE_RUN'],
            resume_run_id=os.environ['RESUME_RUN'],
            resume_tag=f"{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}",
            backup_key=os.environ['BACKUP_KEY'],
        )
        Path(os.environ['RESUME_PREPARED_PAYLOAD']).write_text(json.dumps(out), encoding='utf-8')
    else:
        try:
            main()
        except (Exception, KeyboardInterrupt) as exc:
            locations = [line for frame, line in traceback.walk_tb(exc.__traceback__)
                         if frame.f_code.co_filename == __file__]
            code = str(exc) if re.fullmatch(r'[A-Z][A-Z0-9_:]{0,95}', str(exc)) else None
            print(json.dumps({
                'result': 'STOP',
                'checkpoint': CHECKPOINT,
                'error_type': type(exc).__name__,
                'category': code,
                'resume_line': locations[-1] if locations else None,
                'do_not_retry_blindly': True,
            }), flush=True)
            raise SystemExit(1)
