"""A program-only release must fail closed on baseline or points configuration drift."""
import importlib.util
import json
from pathlib import Path
from unittest.mock import patch
import sys

import pytest

from test_dynamic_exploration_release import baseline_files, load, release
from test_feishu_points_package import handoff, packager, CANDIDATE, RUN

with patch.dict(sys.modules):
    sys.modules["canary_schema_upgrade"] = release
    sys.modules["dynamic_release"] = release
    roster = load("learner_roster_activation", "deploy/learner-roster-release/activate.py")

ROOT = Path(__file__).resolve().parents[1]
reclaim_spec = importlib.util.spec_from_file_location(
    "learner_roster_reclaim", ROOT / "deploy/learner-roster-release/reclaim_retired_images.py"
)
reclaim = importlib.util.module_from_spec(reclaim_spec)
reclaim_spec.loader.exec_module(reclaim)


def fixture():
    manifest = json.loads((ROOT / "deploy/learner-roster-release/baseline.json").read_text())
    manifest.update(candidate="a" * 40, package_run_id="1234")
    previous = dict(manifest, candidate=roster.BASE, package_run_id=roster.BASE_BUILD,
                    base_candidate=roster.PRIOR, base_web_candidate=roster.PRIOR, api_env_overrides={})
    previous["images"] = dict(manifest["images"], api="sha256:" + "b" * 64, web="sha256:" + "c" * 64)
    receipt = dict(status="PASS", release=roster.BASE, schema=roster.SCHEMA, package_run_id=roster.BASE_BUILD,
        previous_api_release=roster.PRIOR, previous_web_release=roster.PRIOR, database_schema_changed=False,
        existing_business_rows_preserved=True, old_assignments_unchanged=True, other_containers_unchanged=True)
    files = baseline_files()
    files.update({name: b"original" for name in (*roster.PACKAGE_FILES, "secrets/migration.env")})
    files["secrets/api.env"] = f"APP_RELEASE={roster.BASE}\nFEISHU_MALL_EXCHANGE_ENABLED=true\n".encode()
    files["secrets/web.env"] = f"APP_RELEASE={roster.BASE}\n".encode()
    prepared = dict(manifest=previous, hashes={k: release.digest(v) for k, v in files.items()})
    return manifest, receipt, prepared, files


def construct(values):
    manifest, receipt, prepared, files = values
    base = release.ROOT / "releases" / (roster.BASE + "-learner-roster")
    def read(path):
        if path.name == "activation-receipt.json":
            return json.dumps(receipt).encode()
        if path.name == "schema-upgrade-prepared.json":
            return json.dumps(prepared).encode()
        return files[path.relative_to(base).as_posix()]
    with patch.object(roster.LearnerRosterActivation, "current", return_value=base), \
         patch.object(roster, "read_file", read), patch.object(release, "read_file", read):
        return roster.LearnerRosterActivation(manifest, Path("/package"))


def test_release_preserves_schema_and_all_non_grade_settings():
    assert reclaim.KEEP_CHAIN[:2] == (roster.BASE, roster.PRIOR)
    assert reclaim.EXPECTED_RELEASE == roster.BASE
    app = construct(fixture())
    assert app.source_schema == app.target_schema and not app.new_tables and not app.seeds_curriculum
    assert app.api_env_overrides == {}
    source = b"FEISHU_MALL_EXCHANGE_ENABLED=true\nFEISHU_MALL_TABLE_ID=existing\nCUSTOM=value\n"
    updated = release.env_values(release.add_env(source, app.api_env_overrides))
    assert all(updated[k] == v for k, v in release.env_values(source).items())


@pytest.mark.parametrize("changed", ["build", "schema", "preservation", "points", "config"])
def test_unverified_predecessor_stops_release(changed):
    values = fixture()
    if changed == "build": values[1]["package_run_id"] = "1"
    if changed == "schema": values[1]["schema"] = "other"
    if changed == "preservation": values[1]["existing_business_rows_preserved"] = False
    if changed == "points": values[2]["manifest"]["exchange_enabled"] = False
    if changed == "config": values[3]["secrets/api.env"] += b"CHANGED=true\n"
    with pytest.raises(release.UpgradeError): construct(values)


def test_points_drift_blocks_before_grade_read():
    app = construct(fixture())
    def read(path):
        return b"FEISHU_MALL_EXCHANGE_ENABLED=" + (b"true\n" if app.base in path.parents else b"false\n")
    with patch.object(release.Activation, "verify_login_configuration"), patch.object(roster, "read_file", read), \
         patch.object(app, "docker_api") as probe, pytest.raises(release.UpgradeError, match="POINTS_CONFIG_CHANGED"):
        app.verify_login_configuration()
    probe.assert_not_called()


def test_offline_package_contains_preserving_release(tmp_path, monkeypatch):
    build, output = tmp_path / "build", tmp_path / "package"
    handoff(build)
    for k, v in dict(RELEASE_PROFILE="learner-roster", CANDIDATE=CANDIDATE, PACKAGE_RUN=RUN).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(packager, "verify_files", lambda *args: None)
    packager.package(build, output)
    manifest = json.loads((output / "manifest.json").read_text())
    assert "exchange_enabled" not in manifest
    assert manifest["migrations"] == {"from": roster.SCHEMA, "to": roster.SCHEMA}
    assert (output / "activate.py").read_bytes() == (ROOT / "deploy/learner-roster-release/activate.py").read_bytes()
    assert not (output / "mall_preflight.py").exists()


def test_retired_image_filter_protects_rollback_chain_and_foreign_images():
    protected = {"sha256:" + "1" * 64}
    cutoff = 1_800_000_000.0
    old_sha = "d" * 40
    eligible = {
        "id": "sha256:" + "2" * 64,
        "refs": [f"journey-next-candidate-web:{old_sha}"],
        "created": "2026-11-01T00:00:00Z",
        "revision": old_sha,
    }
    assert reclaim.eligible_retired_image(eligible, protected, cutoff)
    assert not reclaim.eligible_retired_image({**eligible, "id": next(iter(protected))}, protected, cutoff)
    assert not reclaim.eligible_retired_image({**eligible, "revision": reclaim.KEEP_CHAIN[2]}, protected, cutoff)
    assert not reclaim.eligible_retired_image({**eligible, "refs": ["postgres:16-alpine"]}, protected, cutoff)
    assert not reclaim.eligible_retired_image({**eligible, "created": "2027-06-01T00:00:00Z"}, protected, cutoff)
