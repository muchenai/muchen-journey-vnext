"""Pin the initial release, the same-build opt-in, and the no-rollback boundary."""
import hashlib
import json
from pathlib import Path
from unittest.mock import Mock, patch
import sys

import pytest

from test_dynamic_exploration_release import activation_patches, baseline_files, load, release


with patch.dict(sys.modules):
    sys.modules["canary_schema_upgrade"] = load("canary_schema_upgrade", "scripts/canary_schema_upgrade.py")
    sys.modules["dynamic_release"] = release
    points = load("points_activation", "deploy/feishu-points-release/activate.py")
probe = load("points_preflight", "deploy/feishu-points-release/preflight.py")
ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 40
WRITER = dict(zip(points.WRITER_KEYS, ("cli_test", "privateTestValueOnly", "baseTest", points.INTAKE_TABLE)))
TEST_TARGET = hashlib.sha256(("cli_test\0baseTest\0" + points.INTAKE_TABLE).encode()).hexdigest()


def inputs(enabled, staged=False, *, live=False, already_enabled=False):
    manifest = json.loads((ROOT / "deploy/feishu-points-release/baseline.json").read_text())
    manifest.update(candidate=SHA, package_run_id="5678", exchange_enabled=enabled, archives={}, registry_images={})
    source_path = (release.ROOT / "releases" / (points.LIVE + "-feishu-points-enabled" if live else points.BASE + "-course-workspace"))
    pinned = points.LIVE if live else points.BASE
    manifest.update(base_candidate=pinned, base_web_candidate=pinned, base_release=source_path.as_posix(),
                    migrations={"from": points.TARGET if live else points.SOURCE, "to": points.TARGET})
    current = source_path
    if staged:
        current = current.parent / (SHA + "-feishu-points" + ("-enabled" if already_enabled else ""))
    active = SHA if staged else pinned
    earlier = pinned if staged else (points.PRIOR_LIVE if live else points.BEFORE_BASE)
    source = manifest["migrations"]["from"] if staged else (points.TARGET if live else "0065_submit_completion_source")
    target = points.TARGET if staged or live else points.SOURCE
    base_enabled = already_enabled if staged else live
    receipt = dict(release=active, status="PASS", schema=target, package_run_id="5678" if staged else (points.LIVE_BUILD if live else points.BASE_BUILD),
                   previous_api_release=earlier, previous_web_release=earlier, existing_business_rows_preserved=True,
                   old_assignments_unchanged=True, other_containers_unchanged=True, database_schema_changed=source != target)
    previous = dict(candidate=active, base_candidate=earlier, base_web_candidate=earlier,
                    package_run_id=receipt["package_run_id"], exchange_enabled=base_enabled, registry_images={}, archives={},
                    database=points.DATABASE, migrations={"from": source, "to": target},
                    images={**manifest["images"], "api": "sha256:" + "b"*64, "web": "sha256:" + "c"*64})
    if not staged:
        previous["archives"] = {name: {"config_digest": ref} for name, ref in
                                (points.LIVE_TRANSPORT if live else points.BASE_TRANSPORT).items()}
    files = baseline_files()
    files.update({name: b"original" for name in (*points.PACKAGE_FILES, "secrets/migration.env")})
    files["secrets/api.env"] = files["secrets/web.env"] = f"APP_RELEASE={active}\n".encode()
    if live or staged:
        files["secrets/api.env"] += f"FEISHU_MALL_EXCHANGE_ENABLED={str(base_enabled).lower()}\n".encode()
    if staged and already_enabled:
        files["secrets/api.env"] += f"FEISHU_MALL_SUMMARY_TABLE_ID={points.SUMMARY_TABLE}\n".encode()
    prepared = dict(manifest=previous, hashes={key: release.digest(data) for key, data in files.items()})
    return manifest, current, receipt, prepared, files


def construct(manifest, current, receipt, prepared, files):
    def read(path):
        if path.name == "activation-receipt.json":
            return json.dumps(receipt).encode()
        if path.name == "schema-upgrade-prepared.json":
            return json.dumps(prepared).encode()
        return files[path.relative_to(current).as_posix()]
    with patch.object(points.PointsActivation, "current", return_value=current), patch.object(points, "read_file", read), \
         patch.object(release, "read_file", read), patch.object(points, "WRITER_TARGET", TEST_TARGET):
        return points.PointsActivation(manifest, Path("/package"), WRITER if manifest["exchange_enabled"] else {})


@pytest.mark.parametrize("enabled,staged", [(False, False), (True, False), (True, True), (False, True)])
def test_fresh_install_opt_in_and_same_mode_retry(enabled, staged):
    app = construct(*inputs(enabled, staged))
    assert app.base_api == (SHA if staged else points.BASE)
    assert app.new_tables == (() if staged else ("mall_exchange_deliveries",))
    assert app.source_schema == (points.TARGET if staged else points.SOURCE)
    assert app.target_schema == points.TARGET and app.seeds_curriculum is False
    assert app.already_active == (staged and not enabled)
    assert app.api_env_overrides["FEISHU_MALL_EXCHANGE_ENABLED"] == str(enabled).lower()
    assert WRITER["feishu_mall_app_secret"] not in json.dumps(app.manifest)


@pytest.mark.parametrize("enabled,staged,already_enabled", [(True, False, False), (False, False, False),
                                                           (True, True, False), (True, True, True)])
def test_live_0073_rebase_staging_retry_and_rollback_acl(enabled, staged, already_enabled):
    values = inputs(enabled, staged, live=True, already_enabled=already_enabled)
    app = construct(*values)
    assert app.manifest["migrations"] == {"from": points.TARGET, "to": points.TARGET}
    assert app.new_tables == () and app.base_api == app.base_web == (SHA if staged else points.LIVE)
    assert app.api_env_overrides.get("FEISHU_MALL_SUMMARY_TABLE_ID") == (points.SUMMARY_TABLE if enabled else None)
    assert app.already_active == (already_enabled and enabled)
    with patch.object(app, "run_grants") as grant, patch.object(release.Activation, "up"), \
         patch.object(app, "current", return_value=app.base):
        app.configure_grants()
        app.up(app.base)
        modes = [call.args[0] for call in grant.call_args_list]
        if app.base_enabled == enabled:
            assert modes == ["verify-enabled"]
        elif enabled:
            assert modes == ["disabled", "enabled", "rollback"]
        else:
            assert modes == ["verify-enabled", "rollback", "enabled"]


@pytest.mark.parametrize("changed", ["build", "archive", "mode", "predecessor", "schema", "path"])
def test_live_forward_deployment_refuses_unbound_predecessor(changed):
    manifest, current, receipt, prepared, files = inputs(True, live=True)
    if changed == "build":
        receipt["package_run_id"] = "1"
    elif changed == "archive":
        prepared["manifest"]["archives"]["api"]["config_digest"] = "sha256:" + "0" * 64
    elif changed == "mode":
        prepared["manifest"]["exchange_enabled"] = False
    elif changed == "predecessor":
        receipt["previous_api_release"] = SHA
    elif changed == "schema":
        receipt["database_schema_changed"] = not receipt["database_schema_changed"]
    else:
        current = current.parent / (points.BASE + "-course-workspace")
    with pytest.raises(RuntimeError, match="BASE_|CURRENT_CHANGED"):
        construct(manifest, current, receipt, prepared, files)


@pytest.mark.parametrize("changed", ["build", "old_schema", "receipt", "config", "archive", "mode"])
def test_refuse_unproven_same_sha_promotion(changed):
    manifest, current, receipt, prepared, files = inputs(True, True)
    if changed == "build":
        manifest["package_run_id"] = "100"
    elif changed == "old_schema":
        prepared["manifest"]["migrations"]["from"] = "different"
    elif changed == "receipt":
        receipt["existing_business_rows_preserved"] = False
    elif changed == "config":
        files["secrets/api.env"] += b"UNREVIEWED=changed\n"
    elif changed == "archive":
        manifest["archives"]["api"] = {"source_tar_sha256": "changed"}
    else:
        prepared["manifest"]["exchange_enabled"] = True
    with pytest.raises(RuntimeError, match="BASE_|STAGED_CANDIDATE_BINDING"):
        construct(manifest, current, receipt, prepared, files)


def test_wrong_writer_target_or_unsafe_secret_cannot_reach_staging():
    with patch.object(points, "WRITER_TARGET", TEST_TARGET):
        assert points.api_overrides(True, WRITER)["FEISHU_MALL_APP_SECRET"] == WRITER["feishu_mall_app_secret"]
        for key, value in [("feishu_mall_app_secret", "some-long-value\nEXTRA=true"),
                           ("feishu_mall_table_id", "tblDifferent"), ("feishu_mall_app_id", "cli_another")]:
            with pytest.raises(RuntimeError, match="MALL_TARGET_CHANGED|MALL_WRITER_CONFIGURATION"):
                points.api_overrides(True, {**WRITER, key: value})
        for enabled, payload in [(True, {}), (False, WRITER), ("false", {})]:
            with pytest.raises(RuntimeError, match="MALL_MODE_REQUIRED|MALL_WRITER_CONFIGURATION"):
                points.api_overrides(enabled, payload)


@pytest.mark.parametrize("live", [False, True])
def test_forward_fix_when_candidate_has_reserved_xp(live):
    app = construct(*inputs(True, live=live))
    app.protected_runtime = {}
    before = {"mall_point_exchanges": [4, "original"]}
    if live:
        before["mall_exchange_deliveries"] = [1, "preexisting pending order"]
    migrated = before if live else {**before, "mall_exchange_deliveries": [0, "empty"]}
    final = {"mall_point_exchanges": [5, "new order"], "mall_exchange_deliveries": [1, "pending"]}
    def receipts(path):
        if path.name == "backup-receipt.json":
            return json.dumps(dict(restore="PASS", candidate=SHA, backup_sha256="hash",
                                   migration=app.source_schema, production_migration_applied=False)).encode()
        return json.dumps({"candidate": SHA, "from": app.source_schema, "to": points.TARGET,
                           "existing_business_rows_preserved": True, "old_application_compatibility": "PASS"}).encode()
    def docker(*args, **kwargs):
        return app.source_schema.encode() if args[1:3] == ("alembic", "current") else b"0"
    with activation_patches(app), patch.object(release, "read_file", side_effect=receipts), \
         patch.object(app, "docker_api", side_effect=docker) as api, patch.object(release, "compose"), \
         patch.object(app, "guard", side_effect=[before, migrated, final]), patch.object(app, "up") as up, \
         patch.object(app, "healthy", side_effect=RuntimeError("health")), \
         pytest.raises(release.UpgradeError, match="BUSINESS_WRITES_DETECTED_FORWARD_FIX_REQUIRED"):
        app.activate()
    assert [call.args for call in up.call_args_list] == [(app.new,), (app.new,)]
    assert not any("downgrade" in call.args for call in api.call_args_list)
    if live:
        assert not any("upgrade" in call.args for call in api.call_args_list)


def test_fields_and_filtered_search_are_read_only():
    fields = [{"field_name": name, "type": kind, "is_primary": name == "兑换单号"}
              for name, kind in probe.FIELD_TYPES.items()]
    status = next(item for item in fields if item["field_name"] == "到账状态")
    status["property"] = {"options": [{"name": name} for name in ("待入账", "已入账", "入账失败")]}
    fields.extend([{"field_name": "Journey 入账账户", "type": 1}, {"field_name": "Journey 已记账积分", "type": 2}])
    gateway = Mock()
    gateway.app_data.side_effect = [{"items": fields, "has_more": False}, {"has_more": False, "total": 0}]
    probe.verify_target(Mock(feishu_mall_base_token="test", feishu_mall_table_id="tblTest"), gateway)
    assert [call.args[0].split("/")[-1] for call in gateway.app_data.call_args_list] == ["fields", "search"]
    status["property"]["options"].pop()
    with pytest.raises(AssertionError, match="MALL_STATUS_OPTIONS"):
        probe.verify_fields(fields)


@pytest.mark.parametrize("same_app", [False, True])
def test_contact_must_use_the_open_id_of_the_configured_writer(same_app):
    from journey_api import feishu_directory, feishu_mall_exchange
    settings = Mock(feishu_learner_organization_id="company", feishu_app_id="login",
                    feishu_mall_app_id="login" if same_app else "writer")
    writer_open_id = "ou_direct" if same_app else "ou_mapped"
    with patch.object(feishu_mall_exchange, "resolve_exchange_open_id", return_value=writer_open_id) as resolve, \
         patch.object(feishu_directory, "get_directory") as directory:
        directory.return_value.get_user.return_value = {"open_id": "ou_direct"}
        probe.verify_member_mapping("readonly-session", settings, "company-oauth-subject", "ou_direct")
        resolve.assert_called_once_with("readonly-session", "company", "company-oauth-subject")
        assert directory.return_value.get_user.called == same_app
        resolve.return_value = "ou_unexpected" if same_app else "ou_direct"
        with pytest.raises(AssertionError, match="MALL_(SAME|CROSS)_APP_MEMBER"):
            probe.verify_member_mapping("readonly-session", settings, "company-oauth-subject", "ou_direct")


def test_preflight_checks_a_linked_learner_owns_a_real_summary_account():
    from uuid import UUID
    from journey_api import feishu_points_ledger, identity
    settings = Mock(feishu_learner_organization_id=UUID(int=1), feishu_app_id="login")
    session, gateway = Mock(), Mock()
    session.scalars.side_effect = [Mock(all=Mock(return_value=["missing", "linked"])), ["employee"]]
    with patch.object(identity, "credential_hash", return_value="linked"), \
         patch.object(probe, "verify_member_mapping", return_value="ou_writer") as mapping, \
         patch.object(feishu_points_ledger, "find_employee_summary") as summary:
        probe.verify_company_member(session, settings, gateway)
        mapping.assert_called_once_with(session, settings, "linked", "employee")
        summary.assert_called_once_with(settings, gateway, "ou_writer")


def test_safe_rollback_restores_read_only_grants_but_forward_fix_retains_them():
    app = construct(*inputs(True, True))
    with patch.object(app, "run_grants") as grant, patch.object(release.Activation, "up") as up, \
         patch.object(app, "current", return_value=app.base):
        app.configure_grants()
        app.up(app.new)
        assert [call.args for call in grant.call_args_list] == [("disabled",), ("enabled",)]
        app.up(app.base)
        assert grant.call_args.args == ("rollback",)
        assert [call.args for call in up.call_args_list] == [(app.new,), (app.base,)]
