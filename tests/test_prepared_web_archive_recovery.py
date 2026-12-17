"""Only redundant reconstructed Web archives from approved historical runs may be removed."""
import hashlib
import importlib.util
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('prepared', ROOT / 'deploy/learner-roster-release/resume_prepared.py')
prepared = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepared)
ATTEMPT = ('e2118f762ac681427315dad16a0965f374cffd45', '49851072089', '49855138669')


class SpaceError(RuntimeError):
    pass


def shortage():
    return SpaceError('INSUFFICIENT_DISK_SPACE_RESTORE')


def fixture_package(root, run):
    candidate, build, suffix = prepared.APPROVED_WEB_COPIES[run]
    pkg = root / 'exploration-runs' / f'{run}-1-activate'
    pkg.mkdir(parents=True)
    released = root / 'releases' / f'{candidate}-{suffix}'
    released.mkdir(parents=True)
    receipt = released / 'web-release-receipt.json'
    receipt.write_text(json.dumps(dict(result='PASS', web_candidate=candidate)))
    body = b'first part' + b'next part'
    archive = pkg / 'web.tar.gz'
    archive.write_bytes(body)
    parts = []
    for n, content in enumerate((b'first part', b'next part')):
        path = pkg / f'web.part{n:04d}'
        path.write_bytes(content)
        parts.append(dict(file=path.name, sha256=hashlib.sha256(content).hexdigest()))
    meta = dict(candidate=candidate, package_run_id=build,
                archive=dict(chunks=parts, gzip_sha256=hashlib.sha256(body).hexdigest()))
    manifest = pkg / 'manifest.json'
    manifest.write_text(json.dumps(meta))
    (pkg / 'SHA256SUMS').write_text(hashlib.sha256(manifest.read_bytes()).hexdigest() + '  manifest.json\n')
    return archive, receipt


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setattr(prepared, 'ROOT', root)
    return root


def exercise(*attempt, failures=None):
    release = Mock()
    release.verify_restore_space.side_effect = [shortage(), None] if failures is None else failures
    prepared.check_resume_space(release, SpaceError, *attempt)
    return release.verify_restore_space.call_count


def test_reclaim_only_the_seven_duplicate_archives_and_keep_reconstructible_originals(root):
    approved = {'38131534455', '38198568944', '38204481670', '38237953257', '38249081320',
                '38353300351', '38397479031'}
    assert set(prepared.APPROVED_WEB_COPIES) == approved
    copies = [fixture_package(root, run)[0] for run in approved]
    for name in ('backups/canary.dump.enc', 'exploration-runs/38347036235-1-activate/web.tar.gz',
                 'exploration-runs/49855138669-1-activate/web.tar.gz', 'exploration-runs/38131534455-1-activate/api.tar.gz'):
        other = root / name
        other.parent.mkdir(exist_ok=True, parents=True)
        other.write_bytes(b'keep')
    expected = {p: p.read_bytes() for p in root.rglob('*') if p.is_file() and p not in copies}
    assert exercise(*ATTEMPT) == 2
    assert {p: p.read_bytes() for p in root.rglob('*') if p.is_file()} == expected
    assert exercise(*ATTEMPT) == 2  # safe replay with nothing left to reclaim


@pytest.mark.parametrize('bad', ['receipt', 'candidate', 'build', 'checksum', 'missing', 'changed', 'gzip',
                                 'archive', 'archive-link', 'part-link', 'directory-link', 'hardlink', 'traversal'])
def test_never_unlink_unproven_or_unsafe_archives(root, bad):
    target, receipt = fixture_package(root, '38131534455')
    folder = target.parent
    part = folder / 'web.part0000'
    manifest = folder / 'manifest.json'
    obj = json.loads(manifest.read_text())
    if bad == 'receipt':
        receipt.write_text('{}')
    if bad == 'candidate':
        obj['candidate'] = '0' * 40
    if bad == 'build':
        obj['package_run_id'] = '999'
    if bad == 'missing':
        part.unlink()
    if bad == 'changed':
        part.write_bytes(b'corrupt')
    if bad == 'gzip':
        obj['archive']['gzip_sha256'] = '0' * 64
    if bad == 'archive':
        target.write_bytes(target.read_bytes() + b'extra')
    if bad in ('archive-link', 'part-link', 'directory-link'):
        path = {'archive-link': target, 'part-link': part, 'directory-link': folder}[bad]
        other = path.rename(root / 'external')
        path.symlink_to(other, target_is_directory=bad == 'directory-link')
    if bad == 'hardlink':
        (root / 'other').hardlink_to(target)
    if bad == 'traversal':
        obj['archive']['chunks'][0]['file'] = '../outside'
    if bad in ('candidate', 'build', 'traversal', 'gzip'):
        manifest.write_text(json.dumps(obj))
        (folder / 'SHA256SUMS').write_text(hashlib.sha256(manifest.read_bytes()).hexdigest() + '  manifest.json\n')
    if bad == 'checksum':
        (folder / 'SHA256SUMS').write_text('0' * 64 + '  manifest.json\n')
    exercise(*ATTEMPT)
    assert target.exists()


def test_recheck_archive_after_all_retained_parts(root, monkeypatch):
    target, _ = fixture_package(root, '38131534455')
    last = target.with_name('web.part0001')
    original = prepared._regular_file
    visited = set()

    def inspect(path, limit):
        if path == last and path in visited:
            replacement = root / 'replacement'
            replacement.write_bytes(target.read_bytes())
            replacement.replace(target)
        visited.add(path)
        return original(path, limit)

    monkeypatch.setattr(prepared, '_regular_file', inspect)
    exercise(*ATTEMPT)
    assert last in visited and target.exists()


def test_skip_bad_copy_independently_even_if_it_matches_a_changed_part(root):
    damaged, _ = fixture_package(root, '38131534455')
    valid, _ = fixture_package(root, '38198568944')
    part = damaged.with_name('web.part0000')
    part.write_bytes(b'wrong part')
    damaged.write_bytes(part.read_bytes() + b'next part')
    assert exercise(*ATTEMPT) == 2
    assert damaged.exists() and part.exists() and not valid.exists()


def test_space_check_is_mandatory_and_recovery_is_scoped_to_original_attempt(root):
    target, _ = fixture_package(root, '38131534455')
    assert exercise(*ATTEMPT, failures=[None]) == 1
    for n in range(3):
        wrong = list(ATTEMPT)
        wrong[n] = '0'
        with pytest.raises(SpaceError):
            exercise(*wrong)
    with pytest.raises(SpaceError, match='DIFFERENT'):
        exercise(*ATTEMPT, failures=[SpaceError('DIFFERENT')])
    assert target.exists()
    with pytest.raises(SpaceError, match='INSUFFICIENT_DISK_SPACE_RESTORE'):
        exercise(*ATTEMPT, failures=[shortage(), shortage()])
    assert not target.exists()
