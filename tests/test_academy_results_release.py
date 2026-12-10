"""A program-only release must fail closed on baseline or points configuration drift."""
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
    academy = load("academy_results_activation", "deploy/academy-results-release/activate.py")

ROOT = Path(__file__).resolve().parents[1]


def fixture():
    manifest = json.loads((ROOT / "deploy/academy-results-release/baseline.json").read_text())
    manifest.update(candidate="a" * 40, package_run_id="1234")
    previous = dict(manifest, candidate=academy.BASE, package_run_id=academy.BASE_BUILD,
                    base_candidate=academy.PRIOR, base_web_candidate=academy.PRIOR, exchange_enabled=True)
    previous["images"] = dict(manifest["images"], api="sha256:" + "b" * 64, web="sha256:" + "c" * 64)
    receipt = dict(status="PASS", release=academy.BASE, schema=academy.SCHEMA, package_run_id=academy.BASE_BUILD,
        previous_api_release=academy.PRIOR, previous_web_release=academy.PRIOR, database_schema_changed=False,
        existing_business_rows_preserved=True, old_assignments_unchanged=True, other_containers_unchanged=True)
    files = baseline_files()
    files.update({name: b"original" for name in (*academy.PACKAGE_FILES, "secrets/migration.env")})
    files["secrets/api.env"] = f"APP_RELEASE={academy.BASE}\nFEISHU_MALL_EXCHANGE_ENABLED=true\n".encode()
    files["secrets/web.env"] = f"APP_RELEASE={academy.BASE}\n".encode()
    prepared = dict(manifest=previous, hashes={k: release.digest(v) for k, v in files.items()})
    return manifest, receipt, prepared, files


def construct(values):
    manifest, receipt, prepared, files = values
    base = release.ROOT / "releases" / (academy.BASE + "-feishu-points-enabled")
    def read(path):
        if path.name == "activation-receipt.json":
            return json.dumps(receipt).encode()
        if path.name == "schema-upgrade-prepared.json":
            return json.dumps(prepared).encode()
        return files[path.relative_to(base).as_posix()]
    with patch.object(academy.AcademyResultsActivation, "current", return_value=base), \
         patch.object(academy, "read_file", read), patch.object(release, "read_file", read):
        return academy.AcademyResultsActivation(manifest, Path("/package"))


def test_release_preserves_schema_and_all_non_grade_settings():
    app = construct(fixture())
    assert app.source_schema == app.target_schema and not app.new_tables and not app.seeds_curriculum
    assert set(app.api_env_overrides) == {"ACADEMY_RESULTS_ENABLED", "ACADEMY_RESULTS_BASE_TOKEN", "ACADEMY_RESULTS_TABLE_ID"}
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
    with patch.object(release.Activation, "verify_login_configuration"), patch.object(academy, "read_file", read), \
         patch.object(app, "docker_api") as probe, pytest.raises(release.UpgradeError, match="POINTS_CONFIG_CHANGED"):
        app.verify_login_configuration()
    probe.assert_not_called()


def test_offline_package_contains_preserving_release(tmp_path, monkeypatch):
    build, output = tmp_path / "build", tmp_path / "package"
    handoff(build)
    for k, v in dict(RELEASE_PROFILE="academy-results", CANDIDATE=CANDIDATE, PACKAGE_RUN=RUN).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(packager, "verify_files", lambda *args: None)
    packager.package(build, output)
    manifest = json.loads((output / "manifest.json").read_text())
    assert "exchange_enabled" not in manifest
    assert manifest["migrations"] == {"from": academy.SCHEMA, "to": academy.SCHEMA}
    assert (output / "activate.py").read_bytes() == (ROOT / "deploy/academy-results-release/activate.py").read_bytes()
    assert not (output / "mall_preflight.py").exists()
