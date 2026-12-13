"""Bind the successful build, its SBOMs and image archives to one offline release."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.wp07_image_archive import verify_files
from scripts.wp31_candidate_binding import build_binding
sys.path.insert(0, str(ROOT / "deploy/academy-release"))
from disk_space import disk_budget


def sha(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def package(build, output, *, course_workspace=False):
    source = ROOT / "deploy/dynamic-exploration-release"
    release_profile = "course-workspace" if course_workspace else os.environ.get("RELEASE_PROFILE", "dynamic-exploration")
    if release_profile not in {"dynamic-exploration", "course-workspace", "feishu-points", "academy-results", "archive-reset", "learner-roster"}:
        raise ValueError("UNKNOWN_RELEASE_PROFILE")
    profile = ROOT / "deploy" / (release_profile + "-release")
    shared = ROOT / "deploy/academy-release"
    manifest = json.loads((profile / "baseline.json").read_text(encoding="utf-8"))
    manifest["candidate"] = os.environ["CANDIDATE"]
    manifest["package_run_id"] = os.environ["PACKAGE_RUN"]
    if release_profile == "feishu-points":
        exchange_enabled = os.environ["EXCHANGE_ENABLED"]
        if exchange_enabled not in {"true", "false"}:
            raise ValueError("INVALID_EXCHANGE_MODE")
        manifest["exchange_enabled"] = exchange_enabled == "true"
    for line in (build / "SHA256SUMS").read_text().splitlines():
        expected, name = line.split(maxsplit=1)
        path = (build / name).resolve()
        assert path.parent == build.resolve() and sha(path) == expected, "HANDOFF_SHA"
    build_manifest = build / "release-manifest.json"
    if release_profile in {"course-workspace", "feishu-points", "academy-results", "archive-reset", "learner-roster"}:
        assert json.loads(build_manifest.read_text())["migration"]["head"] == manifest["migrations"]["to"], "CANDIDATE_SCHEMA"
    binding = build_binding(build_manifest, manifest["package_run_id"])
    assert binding == json.loads((build / "candidate-binding.json").read_text()), "BINDING_CHANGED"
    assert binding["application_candidate_sha"] == manifest["candidate"], "CANDIDATE_CHANGED"
    verify_files(build / "release-manifest.json", build / "image-archives.json", build / "images")
    archive_manifest = json.loads((build / "image-archives.json").read_text())
    output.mkdir(mode=0o700, exist_ok=False)
    manifest["archives"] = {}
    manifest["registry_images"] = binding["images"]
    for name in ("api", "web"):
        entry = archive_manifest["images"][name]
        manifest["images"][name] = entry["local_image_digest"]
        compressed = output / (name + ".tar.gz")
        with (build / "images" / entry["file"]).open("rb") as original, compressed.open("xb") as raw:
            with gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=3, mtime=0) as target:
                shutil.copyfileobj(original, target)
        chunks = []
        with compressed.open("rb") as handle:
            index = 0
            # Smaller parts suit the slow cross-region link without changing hashes.
            while data := handle.read(2 * 1024 * 1024):
                path = output / f"{name}.part{index:04}"
                path.write_bytes(data)
                chunks.append({"file": path.name, "sha256": hashlib.sha256(data).hexdigest()})
                index += 1
        manifest["archives"][name] = {"gzip_sha256": sha(compressed), "gzip_bytes": compressed.stat().st_size,
            "source_tar_sha256": entry["sha256"], "source_tar_bytes": (build / "images" / entry["file"]).stat().st_size,
            "config_digest": entry["local_image_digest"], "source_reference": entry["runtime_reference"], "chunks": chunks}
        compressed.unlink()
    files = {
        "restore_backup.py": shared / "restore_backup.py",
        "diagnose_backup.py": ROOT / "deploy/admin-reviewed/diagnose_backup.py",
        "activate.py": profile / "activate.py", "prepare.py": ROOT / "deploy/exploration-release/prepare.py",
        "facts_guard.py": profile / "facts_guard.py",
        "canary_schema_upgrade.py": ROOT / "scripts/canary_schema_upgrade.py",
        "wp31_database_snapshot.py": ROOT / "scripts/wp31_database_snapshot.py",
        "db_facts.py": ROOT / "deploy/production/db_facts.py",
        "db_facts_control.py": ROOT / "deploy/production/db_facts.py",
        "grant_runtime.py": profile / "grant_runtime.py",
        "catalog_actor.py": source / "catalog_actor.py",
        "disk_space.py": shared / "disk_space.py", "image_transport.py": shared / "image_transport.py",
    }
    if release_profile in {"course-workspace", "feishu-points", "academy-results", "archive-reset", "learner-roster"}:
        files["dynamic_release.py"] = source / "activate.py"
    if release_profile in {"academy-results", "archive-reset", "learner-roster"}:
        files["facts_guard.py"] = ROOT / "deploy/course-workspace-release/facts_guard.py"
        files["grant_runtime.py"] = ROOT / "deploy/feishu-points-release/grant_runtime.py"
    if release_profile == "feishu-points":
        files["facts_guard.py"] = ROOT / "deploy/course-workspace-release/facts_guard.py"
        files["mall_preflight.py"] = profile / "preflight.py"
    for name, path in files.items():
        shutil.copyfile(path, output / name)
    manifest["disk_budget"] = disk_budget(sum(path.stat().st_size for path in output.iterdir()) + 1024**2,
        sum(entry["source_tar_bytes"] for entry in manifest["archives"].values()),
        max(entry["gzip_bytes"] for entry in manifest["archives"].values()))
    (output / "manifest.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
    checksums = [sha(path) + "  " + path.name for path in sorted(output.iterdir())]
    (output / "SHA256SUMS").write_text("\n".join(checksums) + "\n")
    print(json.dumps({"offline_package": "PASS", "candidate": manifest["candidate"], "files": len(checksums)}))


if __name__ == "__main__":
    package(Path(os.environ["BUILD_DIR"]), Path(os.environ["PACKAGE_DIR"]))
