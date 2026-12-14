"""Reclaim retired unreferenced candidate images and stale transport chunks before transfer.

Strictly preserves:
- Every database backup and every release directory (0 mutations under backups/ or releases/).
- Every running or stopped container and its image ancestry.
- The rollback chain (20b10f6, c0fbe24, 8f89379, aafa77b) and all their parent images.
"""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import urllib.request

ROOT = Path('/srv/journey-next-production/canary')
EXPECTED_RELEASE = '20b10f63f78438afe95cc87e6487bfe764d7a3d5'
KEEP_CHAIN = (
    EXPECTED_RELEASE,
    'c0fbe24438846fcde89ac81297648c59ef90a087',
    '8f89379261a45baa5de3356353faa7d34b5ff787',
    'aafa77bee610ffbd0bd2634c1971585bfed82219',
)
IMAGE_ID = re.compile(r'sha256:[0-9a-f]{64}')
COMMIT = re.compile(r'[0-9a-f]{40}')
CANDIDATE_REF = re.compile(
    r'(?:journey-next-candidate-(?:api|web|worker):[0-9a-f]{40}'
    r'|ghcr\.io/(?:muchenai|muchenai2024-creator)/muchen-journey-vnext-(?:api|web|worker)'
    r'(?::[A-Za-z0-9_.-]+|@sha256:[0-9a-f]{64}))'
)


def event(**values):
    print(json.dumps(values, separators=(',', ':')), flush=True)


def run(args, timeout=120):
    return subprocess.run(args, capture_output=True, timeout=timeout)


def checked(args, timeout=120):
    res = run(args, timeout)
    assert res.returncode == 0, 'DOCKER_METADATA_FAILED'
    return res.stdout


def health():
    with urllib.request.urlopen('https://journey.muchenai.com/health/ready', timeout=20) as resp:
        val = json.load(resp)
    assert val == {'status': 'ready', 'release': EXPECTED_RELEASE}, 'PRODUCTION_RELEASE_CHANGED'
    return val


def read_json(path):
    assert path.is_file() and not path.is_symlink() and path.resolve() == path, 'UNSAFE_METADATA_PATH'
    assert path.stat().st_size <= 2_000_000, 'METADATA_SIZE'
    return json.loads(path.read_text())


def inspect_image(ref, *, optional=False):
    res = run(['docker', 'image', 'inspect', ref])
    if optional and res.returncode and any(t in res.stderr.lower() for t in (b'no such image', b'not found')):
        return None
    assert res.returncode == 0, 'IMAGE_INSPECTION_FAILED'
    rows = json.loads(res.stdout)
    assert len(rows) == 1, 'IMAGE_INSPECTION_COUNT'
    row = rows[0]
    labels = (row.get('Config') or {}).get('Labels') or {}
    tags = row.get('RepoTags') or []
    digests = row.get('RepoDigests') or []
    value = {
        'id': row['Id'],
        'tags': tags,
        'digests': digests,
        'refs': sorted(set(tags + digests)),
        'created': row['Created'],
        'parent': row.get('Parent') or '',
        'revision': labels.get('org.opencontainers.image.revision', ''),
    }
    assert IMAGE_ID.fullmatch(value['id']), 'IMAGE_ID'
    return value


def list_containers():
    ids = checked(['docker', 'container', 'ls', '-aq', '--no-trunc']).decode().split()
    assert len(ids) <= 500 and all(re.fullmatch('[0-9a-f]{64}', v) for v in ids), 'CONTAINER_IDS'
    if not ids:
        return []
    tpl = '{"id":{{json .Id}},"image":{{json .Image}},"name":{{json .Name}},"state":{{json .State.Status}}}'
    return [json.loads(line) for line in checked(['docker', 'container', 'inspect', '--format', tpl, *ids]).splitlines()]


def protected_images(current_dir, containers_list):
    path = current_dir
    keep = {}
    oldest_created = []
    for idx, candidate in enumerate(KEEP_CHAIN):
        assert path.parent == ROOT / 'releases' and path.resolve() == path, 'RELEASE_PATH'
        receipt = read_json(path / 'activation-receipt.json')
        prepared = read_json(path / 'schema-upgrade-prepared.json')['manifest']
        assert receipt['status'] == 'PASS' and receipt['release'] == candidate and prepared['candidate'] == candidate, 'RELEASE_RECEIPT'
        for service, ref in prepared['images'].items():
            img = inspect_image(ref)
            if service in {'api', 'web'}:
                assert img['revision'] == candidate, 'ROLLBACK_IMAGE_REVISION'
                if idx == len(KEEP_CHAIN) - 1:
                    oldest_created.append(dt.datetime.fromisoformat(img['created'].replace('Z', '+00:00')).timestamp())
            keep[img['id']] = img
        if idx < len(KEEP_CHAIN) - 1:
            path = Path(prepared['base_release'])
    assert len(oldest_created) == 2, 'ROLLBACK_BOUNDARY'
    for row in containers_list:
        keep[row['image']] = inspect_image(row['image'])
    pending = list(keep.values())
    while pending:
        parent = pending.pop().get('parent')
        if parent and parent not in keep:
            assert IMAGE_ID.fullmatch(parent), 'PARENT_IMAGE_ID'
            val = inspect_image(parent)
            keep[parent] = val
            pending.append(val)
    return keep, min(oldest_created)


def eligible_retired_image(img, protected_ids, cutoff):
    if img['id'] in protected_ids:
        return False
    if not COMMIT.fullmatch(img['revision']) or img['revision'] in KEEP_CHAIN:
        return False
    if not img['refs'] or not all(CANDIDATE_REF.fullmatch(r) for r in img['refs']):
        return False
    if any(c in r for c in KEEP_CHAIN for r in img['refs']):
        return False
    created = dt.datetime.fromisoformat(img['created'].replace('Z', '+00:00'))
    return created.utcoffset() is not None and created.timestamp() < cutoff


def stale_transports(active_remote, *, now_ts=None):
    runs_root = ROOT / 'exploration-runs'
    if not runs_root.is_dir() or runs_root.is_symlink() or runs_root.resolve() != runs_root:
        return []
    if now_ts is None:
        now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
    found = []
    for pkg in sorted(runs_root.iterdir()):
        if pkg.is_symlink() or not pkg.is_dir() or pkg.resolve() != pkg:
            continue
        if str(pkg) == active_remote or not re.fullmatch('[0-9]+-[0-9]+-activate', pkg.name):
            continue
        manifest_path = pkg / 'manifest.json'
        if manifest_path.is_file() and not manifest_path.is_symlink():
            manifest = read_json(manifest_path)
            if set(manifest.get('archives', {})) != {'api', 'web'}:
                continue
            for kind in ('api', 'web'):
                arch = manifest['archives'][kind]
                expected_files = {p['file']: p['sha256'] for p in arch.get('chunks', [])}
                expected_files[kind + '.tar.gz'] = arch.get('gzip_sha256', '')
                for fname, digest in expected_files.items():
                    if not re.fullmatch(r'(api|web)(\.part[0-9]{4}|\.tar\.gz)', fname) or not re.fullmatch('[0-9a-f]{64}', digest):
                        continue
                    fpath = pkg / fname
                    if fpath.is_symlink() or not fpath.exists():
                        continue
                    if fpath.is_file() and fpath.resolve().parent == pkg:
                        with fpath.open('rb') as h:
                            if hashlib.file_digest(h, 'sha256').hexdigest() == digest:
                                found.append((fpath, digest, fpath.stat().st_size))
        elif pkg.stat().st_mtime <= now_ts - 3600:
            for fpath in sorted(pkg.iterdir()):
                if fpath.is_symlink() or not fpath.is_file() or fpath.resolve().parent != pkg:
                    continue
                if re.fullmatch(r'(api|web)(\.part[0-9]{4}|\.tar\.gz)', fpath.name) and fpath.stat().st_mtime <= now_ts - 3600:
                    with fpath.open('rb') as h:
                        digest = hashlib.file_digest(h, 'sha256').hexdigest()
                    found.append((fpath, digest, fpath.stat().st_size))
    return found


def main(active_remote=''):
    assert sys.platform == 'linux' and os.geteuid() == 0 and socket.gethostname() == 'journey-next-staging'
    assert ROOT.resolve() == ROOT
    import fcntl
    fd = os.open(ROOT / '.schema-upgrade.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        health()
        current = (ROOT / 'current').resolve()
        assert (ROOT / 'current').is_symlink() and current == ROOT / 'releases' / (EXPECTED_RELEASE + '-learner-roster'), 'CURRENT_CHANGED'
        services_before = list_containers()
        assert services_before and all(r['state'] == 'running' for r in services_before), 'SERVICE_NOT_RUNNING'
        free_before = shutil.disk_usage(ROOT).free
        protected, cutoff = protected_images(current, services_before)

        transports = stale_transports(active_remote)
        reclaimed_transport_bytes = 0
        for fpath, digest, size in transports:
            with fpath.open('rb') as h:
                assert hashlib.file_digest(h, 'sha256').hexdigest() == digest, 'TRANSPORT_CHANGED'
            fpath.unlink()
            reclaimed_transport_bytes += size

        all_ids = sorted(set(checked(['docker', 'image', 'ls', '-aq', '--no-trunc']).decode().split()))
        candidates = []
        for img_id in all_ids:
            if not IMAGE_ID.fullmatch(img_id) or img_id in protected:
                continue
            img = inspect_image(img_id, optional=True)
            if img and eligible_retired_image(img, protected, cutoff):
                candidates.append(img)

        removed_images = 0
        for img in candidates:
            assert (ROOT / 'current').resolve() == current, 'CURRENT_CHANGED'
            live_ids = {c['image'] for c in list_containers()}
            fresh = inspect_image(img['id'], optional=True)
            if not fresh or not eligible_retired_image(fresh, set(protected) | live_ids, cutoff):
                continue
            for ref in fresh['refs']:
                cur = inspect_image(ref, optional=True)
                if cur and cur['id'] == img['id'] and img['id'] not in {c['image'] for c in list_containers()}:
                    run(['docker', 'image', 'rm', ref], timeout=180)
            rem = inspect_image(img['id'], optional=True)
            if rem and not rem['refs'] and img['id'] not in {c['image'] for c in list_containers()}:
                run(['docker', 'image', 'rm', img['id']], timeout=180)
            if inspect_image(img['id'], optional=True) is None:
                removed_images += 1

        after_containers = {r['id']: r for r in list_containers()}
        assert all(after_containers.get(r['id']) == r for r in services_before), 'SERVICE_CHANGED'
        for pid in protected:
            assert inspect_image(pid)['id'] == pid, 'PROTECTED_IMAGE_MISSING'
        health()
        free_after = shutil.disk_usage(ROOT).free
        event(step='PRE_RELEASE_RETIRED_IMAGE_RECLAIM', images_removed=removed_images,
              transport_files_removed=len(transports), transport_bytes_removed=reclaimed_transport_bytes,
              disk_free_before_bytes=free_before, disk_free_after_bytes=free_after)


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else '')
