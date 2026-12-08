"""Build the Feishu offline bundle for both dispatch modes using bound fixture images."""
import json
from pathlib import Path

import pytest

from scripts.wp31_candidate_binding import build_binding, sha256
from test_dynamic_exploration_release import load
from test_wp31_candidate_binding import CANDIDATE, _write_package


ROOT = Path(__file__).resolve().parents[1]
TARGET = "0073_mall_exchange_delivery"
RUN = "1234567"
packager = load("feishu_points_packager", "deploy/dynamic-exploration-release/package.py")


def handoff(build):
    path = _write_package(build)
    manifest = json.loads(path.read_text())
    manifest["migration"] = {"head": TARGET}
    (build / "images").mkdir()
    archives = {}
    for service, image in manifest["images"].items():
        tar = build / "images" / (service + ".tar")
        tar.write_bytes(service.encode())
        image["local_image_digest"] = "sha256:" + sha256(tar)
        archives[service] = {
            "file": tar.name, "size_bytes": tar.stat().st_size, "sha256": sha256(tar),
            "runtime_reference": image["registry_reference"], "registry_digest": image["registry_digest"],
            "local_image_digest": image["local_image_digest"],
        }
    path.write_text(json.dumps(manifest))
    (build / "image-archives.json").write_text(json.dumps({
        "images": archives, "candidate_commit": CANDIDATE, "schema_version": 1,
    }))
    (build / "candidate-binding.json").write_text(json.dumps(build_binding(path, RUN)))
    (build / "SHA256SUMS").write_text("".join(
        f"{sha256(item)}  {item.name}\n" for item in sorted(build.glob("*.json"))
    ))


@pytest.mark.parametrize("enabled", [False, True])
def test_package_binds_the_mode_helpers_and_public_metadata(tmp_path, monkeypatch, enabled):
    build, output = tmp_path / "build", tmp_path / "output"
    handoff(build)
    monkeypatch.setenv("RELEASE_PROFILE", "feishu-points")
    monkeypatch.setenv("CANDIDATE", CANDIDATE)
    monkeypatch.setenv("PACKAGE_RUN", RUN)
    monkeypatch.setenv("EXCHANGE_ENABLED", str(enabled).lower())
    marker = "test-only-writer-secret-that-must-stay-out-of-the-bundle"
    monkeypatch.setenv("FEISHU_MALL_APP_SECRET", marker)
    packager.package(build, output)
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["exchange_enabled"] is enabled
    assert manifest["candidate"] == CANDIDATE and manifest["package_run_id"] == RUN
    assert manifest["migrations"] == {"from": TARGET, "to": TARGET}
    assert manifest["base_candidate"] == manifest["base_web_candidate"] == "67564a67fc7cb69e6807f45d700ac3f528954842"
    assert manifest["base_release"].endswith("/" + manifest["base_candidate"] + "-feishu-points-enabled")
    assert set(manifest["archives"]) == {"api", "web"}
    for name, source in {
        "activate.py": "feishu-points-release/activate.py",
        "grant_runtime.py": "feishu-points-release/grant_runtime.py",
        "mall_preflight.py": "feishu-points-release/preflight.py",
        "facts_guard.py": "course-workspace-release/facts_guard.py",
        "dynamic_release.py": "dynamic-exploration-release/activate.py",
    }.items():
        assert (output / name).read_bytes() == (ROOT / "deploy" / source).read_bytes()
    sums = {name: digest for digest, name in (
        line.split() for line in (output / "SHA256SUMS").read_text().splitlines()
    )}
    assert sums == {item.name: sha256(item) for item in output.iterdir() if item.name != "SHA256SUMS"}
    assert all(marker.encode() not in item.read_bytes() for item in output.iterdir())


@pytest.mark.parametrize(("mode", "error"), [("on", "INVALID_EXCHANGE_MODE"), ("false", "CANDIDATE_SCHEMA")])
def test_invalid_mode_or_stale_image_head_stops_before_packaging(tmp_path, monkeypatch, mode, error):
    monkeypatch.setenv("RELEASE_PROFILE", "feishu-points")
    monkeypatch.setenv("EXCHANGE_ENABLED", mode)
    monkeypatch.setenv("CANDIDATE", CANDIDATE)
    monkeypatch.setenv("PACKAGE_RUN", RUN)
    (tmp_path / "SHA256SUMS").write_text("")
    (tmp_path / "release-manifest.json").write_text(json.dumps({"migration": {"head": "0072_academy_homework_notices"}}))
    output = tmp_path / "output"
    with pytest.raises((ValueError, AssertionError), match=error):
        packager.package(tmp_path, output)
    assert not output.exists()
