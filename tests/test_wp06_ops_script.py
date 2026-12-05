import copy
import json

import pytest

import scripts.wp06_ops as ops
from scripts.wp06_ops import (
    EXTERNAL_BLOCKERS,
    OpsError,
    alert_decisions,
    evaluate_release_gate,
    release_gate,
)

EXPLORATION_FACT_TABLES = (
    "exploration_catalog_tasks", "exploration_work", "exploration_progress",
    "exploration_materials", "exploration_self_checks",
)


COURSE_WORKSPACE_FACT_TABLES = (
    "course_management_settings", "experience_roster_snapshots", "offline_experience_grants",
    "workspace_courses", "course_study_records", "course_study_preferences", "course_roster_codes",
    "course_study_awards", "exploration_material_chunks",
)

PROFILE_FACT_TABLES = ("mall_point_exchanges", "mall_exchange_deliveries")

ACADEMY_HOMEWORK_FACT_TABLES = (
    "account_learning_rounds", "course_link_timers", "course_answer_files",
    "academy_homeworks", "academy_homework_recipients", "academy_homework_submissions",
    "academy_homework_files", "academy_homework_notifications",
)


def evidence(status: str = "PASS") -> dict[str, object]:
    from scripts.wp06_ops import REQUIRED_RELEASE_CHECKS

    return {
        "schema_version": 1,
        "candidate": "test-candidate",
        "checks": {name: status for name in REQUIRED_RELEASE_CHECKS},
    }


def test_release_gate_is_fail_closed_for_missing_not_run_and_failed_checks():
    document = evidence()
    document["checks"]["real_human_uat"] = "NOT_RUN"  # type: ignore[index]
    decision = evaluate_release_gate(document)
    assert decision["decision"] == "NO_GO"
    assert decision["blockers"] == ["real_human_uat"]

    missing = evidence()
    del missing["checks"]["physical_acl_validation"]  # type: ignore[index]
    missing_decision = evaluate_release_gate(missing)
    assert "physical_acl_validation" in missing_decision["blockers"]

    failed = evidence()
    failed["checks"]["local_backup_isolated_restore"] = "FAIL"  # type: ignore[index]
    assert evaluate_release_gate(failed)["decision"] == "NO_GO"


def test_release_gate_requires_strict_known_schema_and_preserves_external_blockers():
    document = evidence("NOT_RUN")
    result = evaluate_release_gate(document)
    assert EXTERNAL_BLOCKERS.issubset(set(result["blockers"]))
    unknown = copy.deepcopy(document)
    unknown["checks"]["invented_approval"] = "PASS"  # type: ignore[index]
    with pytest.raises(OpsError):
        evaluate_release_gate(unknown)


def test_expect_no_go_allows_completed_external_checks_while_other_blockers_remain(tmp_path):
    document = evidence("PASS")
    document["checks"]["real_human_uat"] = "NOT_RUN"  # type: ignore[index]
    document["checks"]["physical_acl_validation"] = "FAIL"  # type: ignore[index]
    path = tmp_path / "release-gate.json"
    path.write_text(json.dumps(document))

    assert release_gate(path, expect_no_go=True) == 0


def test_alert_policy_detects_worker_queue_and_revision_failures():
    assert alert_decisions(
        {
            "worker_stale": True,
            "outbox_backlog": 10,
            "notification_dead": 1,
            "api_release": "candidate",
            "worker_release": "previous",
            "migration_revision": "0009_notification_scope",
        }
    ) == [
        "WORKER_STALE",
        "OUTBOX_BACKLOG_HIGH",
        "NOTIFICATION_DEAD",
        "RELEASE_REVISION_MISMATCH",
        "MIGRATION_REVISION_MISMATCH",
    ]


def test_http_request_uses_explicit_local_api_port(monkeypatch):
    captured = {}

    class Response:
        status = 200
        headers = {}

        def read(self):
            return b"{}"

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

    def urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setenv("MJ_API_PORT", "38000")
    monkeypatch.setattr(ops.urllib.request, "urlopen", urlopen)

    assert ops.http_request("/health/ready")[0] == 200
    assert captured == {"url": "http://127.0.0.1:38000/health/ready", "timeout": 5}


def test_http_request_rejects_invalid_local_api_port(monkeypatch):
    monkeypatch.setenv("MJ_API_PORT", "70000")

    with pytest.raises(OpsError, match="valid TCP port"):
        ops.http_request("/health/ready")


def test_migration_check_rehearses_ai_through_exploration_release_range(
    monkeypatch, tmp_path
):
    calls: list[tuple[str, ...]] = []
    current_facts = {
        "migration_revision": ops.EXPECTED_MIGRATION_HEAD,
        "counts": {
            "enrollments": 1,
            "coaching_feedback": 0,
            "ai_advisory_records": 0,
            "assignment_bound_reentry_invites": 0,
            "phone_otp_challenges": 0,
            "completion_codes": 0,
            "phone_password_credentials": 0,
            "ai_self_checks": 0,
            **{table: 0 for table in (*ops.REVIEW_TABLES, *ops.ADMIN_COMMUNITY_TABLES, *ops.ACADEMY_TABLES, *ops.GUILD_TABLES, *EXPLORATION_FACT_TABLES, *COURSE_WORKSPACE_FACT_TABLES, *ACADEMY_HOMEWORK_FACT_TABLES, *PROFILE_FACT_TABLES, "learner_notification_reads")},
        },
        "task_version_fingerprint": "fixed",
        "invalid_constraints": 0,
        "critical_invariant_violations": 0,
    }
    base_facts = {
        **current_facts,
        "migration_revision": ops.AI_BASE_REVISION,
        "counts": {
            "phone_otp_challenges": 0,
            "completion_codes": 0,
            "phone_password_credentials": 0,
            "enrollments": 1,
            "coaching_feedback": 0,
            "ai_advisory_records": 0,
            "assignment_bound_reentry_invites": 0,
        },
    }
    fact_results = iter((current_facts, base_facts, current_facts))
    fact_tables = []

    def facts(_service, _database, *, tables=ops.CURRENT_FACT_TABLES):
        fact_tables.append(tables)
        return next(fact_results)

    monkeypatch.setattr(ops, "ensure_local_services", lambda: None)
    monkeypatch.setattr(ops, "psql", lambda *_args, **_kwargs: "")
    monkeypatch.setattr(ops, "compose", lambda *args: calls.append(args))
    monkeypatch.setattr(ops, "database_facts", facts)
    monkeypatch.setattr(ops, "make_run_directory", lambda: tmp_path)
    monkeypatch.setattr(
        ops,
        "write_private_json",
        lambda path, value: path.write_text(json.dumps(value)),
    )

    report_path = ops.migration_check()
    report = json.loads(report_path.read_text())
    api_steps = [
        call[6:]
        for call in calls
        if len(call) > 6 and call[5] == "api"
    ]

    assert api_steps == [
        ("alembic", "upgrade", "head"),
        ("python", "-m", "journey_api.seed"),
        ("alembic", "downgrade", "0035_phone_password_login"),
        ("alembic", "upgrade", "head"),
    ]
    assert report["production_release_range_rehearsed"] is True
    assert report["upgrade_to_head"] == "PASS"
    assert report["downgrade_to_base"] == "PASS"
    assert report["base_revision"] == "0035_phone_password_login"
    assert report["head_revision"] == "0073_mall_exchange_delivery"
    assert report["business_facts_preserved"] is True
    # The five tables exist at head and are dropped below 0057. Querying them
    # at the old baseline would fail; omitting them at head would hide data.
    assert set(EXPLORATION_FACT_TABLES).issubset(fact_tables[0])
    assert set(EXPLORATION_FACT_TABLES).isdisjoint(fact_tables[1])
    assert fact_tables[2] == fact_tables[0]
    assert all(report["facts"]["counts"][table] == 0 for table in EXPLORATION_FACT_TABLES)


def test_current_ops_contract_tracks_review_head_and_all_protected_fact_tables():
    from scripts.wp07_candidate import migration

    assert ops.EXPECTED_MIGRATION_HEAD == migration()["head"] == "0073_mall_exchange_delivery"
    assert set(ops.EXPLORATION_TABLES) == set(EXPLORATION_FACT_TABLES)
    assert set(ops.ACADEMY_HOMEWORK_TABLES) == set(ACADEMY_HOMEWORK_FACT_TABLES)
    assert ops.PROFILE_TABLES == PROFILE_FACT_TABLES
    assert set(ops.COURSE_WORKSPACE_TABLES) == set(COURSE_WORKSPACE_FACT_TABLES)
    assert set(ops.REVIEW_TABLES) == {
        "review_admin_tasks", "review_admin_decisions", "review_admin_certifications",
        "review_admin_access", "review_claims", "directory_sync", "directory_members",
    }
    assert ops.SAFE_ROLLBACK_REVISION == "0025_formal_result_gate"
    assert {
        "submission_versions",
        "reviews",
        "evaluations",
        "coaching_feedback",
        "ai_advisory_records",
        "outcomes",
        "journey_admission_decisions",
        "next_training_stage_decisions",
        "next_training_stage_review_requests",
        "controlled_task_authorizations",
        "controlled_task_authorization_approvals",
        "handoff_acceptances",
        "module_content_package_bindings",
        "external_identities",
        "join_contexts",
        "identity_sessions",
        "external_identity_links",
        "phone_otp_challenges",
        "completion_codes",
        "phone_password_credentials",
        "ai_self_checks",
        *ops.REVIEW_TABLES, *ops.ADMIN_COMMUNITY_TABLES,
        *ops.ACADEMY_TABLES, *ops.GUILD_TABLES, *EXPLORATION_FACT_TABLES, *COURSE_WORKSPACE_FACT_TABLES, *ACADEMY_HOMEWORK_FACT_TABLES, *PROFILE_FACT_TABLES,
        "learner_notification_reads",
    }.issubset(set(ops.CURRENT_FACT_TABLES))
    assert set(ops.ROLLBACK_OWNED_FACT_TABLES) == {
        "coaching_feedback",
        "ai_advisory_records",
        "assignment_bound_reentry_invites",
        "phone_otp_challenges",
        "completion_codes",
        "phone_password_credentials",
        "ai_self_checks",
        *ops.REVIEW_TABLES, *ops.ADMIN_COMMUNITY_TABLES,
        *ops.ACADEMY_TABLES, *ops.GUILD_TABLES, *EXPLORATION_FACT_TABLES, *COURSE_WORKSPACE_FACT_TABLES, *ACADEMY_HOMEWORK_FACT_TABLES, *PROFILE_FACT_TABLES,
        "learner_notification_reads",
    }


def test_schema_rollback_only_accepts_the_current_ai_head():
    facts = {
        "migration_revision": "0073_mall_exchange_delivery",
        "counts": {
            "outcomes": 1,
            "coaching_feedback": 0,
            "ai_advisory_records": 0,
            "assignment_bound_reentry_invites": 0,
            "phone_otp_challenges": 0,
            "completion_codes": 0,
            "phone_password_credentials": 0,
            "ai_self_checks": 0,
            **{table: 0 for table in (*ops.REVIEW_TABLES, *ops.ADMIN_COMMUNITY_TABLES, *ops.ACADEMY_TABLES, *ops.GUILD_TABLES, *EXPLORATION_FACT_TABLES, *COURSE_WORKSPACE_FACT_TABLES, *ACADEMY_HOMEWORK_FACT_TABLES, *PROFILE_FACT_TABLES, "learner_notification_reads")},
        },
    }
    ops.require_safe_schema_rollback(facts)

    for protected_fact in ops.ROLLBACK_OWNED_FACT_TABLES:
        populated = {
            "migration_revision": "0073_mall_exchange_delivery",
            "counts": {
                "coaching_feedback": 0,
                "ai_advisory_records": 0,
                "assignment_bound_reentry_invites": 0,
                "phone_otp_challenges": 0,
                "completion_codes": 0,
                "phone_password_credentials": 0,
            "ai_self_checks": 0,
            **{table: 0 for table in (*ops.REVIEW_TABLES, *ops.ADMIN_COMMUNITY_TABLES, *ops.ACADEMY_TABLES, *ops.GUILD_TABLES, *EXPLORATION_FACT_TABLES, *COURSE_WORKSPACE_FACT_TABLES, *ACADEMY_HOMEWORK_FACT_TABLES, *PROFILE_FACT_TABLES, "learner_notification_reads")},
                protected_fact: 1,
            },
        }
        with pytest.raises(OpsError, match="prevent adjacent schema rollback"):
            ops.require_safe_schema_rollback(populated)

    for stale_revision in ("0056_guild_halls", "0025_formal_result_gate"):
        facts["migration_revision"] = stale_revision
        with pytest.raises(OpsError, match="current migration head"):
            ops.require_safe_schema_rollback(facts)


ACADEMY_AND_GUILD_FACT_TABLES = (
    "academy_videos", "academy_video_chunks", "academy_courses",
    "academy_learning_records", "academy_course_covers",
    "guild_certification_requests", "guild_memberships", "guild_selections",
    "guild_task_submissions", "knowledge_favorites",
)


@pytest.mark.parametrize("table", (*ACADEMY_AND_GUILD_FACT_TABLES, *EXPLORATION_FACT_TABLES, *COURSE_WORKSPACE_FACT_TABLES, *ACADEMY_HOMEWORK_FACT_TABLES, *PROFILE_FACT_TABLES))
def test_current_schema_rollback_requires_all_later_owned_facts_to_be_empty(table):
    assert table in ops.CURRENT_FACT_TABLES
    assert table in ops.POST_AI_BASE_TABLES
    assert table in ops.ROLLBACK_OWNED_FACT_TABLES
    facts = {
        "migration_revision": ops.EXPECTED_MIGRATION_HEAD,
        "counts": dict.fromkeys(ops.ROLLBACK_OWNED_FACT_TABLES, 0),
    }
    ops.require_safe_schema_rollback(facts)
    facts["counts"][table] = 1
    with pytest.raises(OpsError, match=table):
        ops.require_safe_schema_rollback(facts)
    del facts["counts"][table]
    with pytest.raises(OpsError, match=table):
        ops.require_safe_schema_rollback(facts)


@pytest.mark.parametrize("table", ("academy_learning_records", "guild_task_submissions", *EXPLORATION_FACT_TABLES, *COURSE_WORKSPACE_FACT_TABLES, *ACADEMY_HOMEWORK_FACT_TABLES, *PROFILE_FACT_TABLES))
def test_migration_drill_refuses_downgrade_before_touching_current_business_facts(
    monkeypatch, table
):
    calls = []
    facts = {
        "migration_revision": ops.EXPECTED_MIGRATION_HEAD,
        "counts": {**dict.fromkeys(ops.ROLLBACK_OWNED_FACT_TABLES, 0), table: 1},
    }
    monkeypatch.setattr(ops, "ensure_local_services", lambda: None)
    monkeypatch.setattr(ops, "psql", lambda *_args, **_kwargs: "")
    monkeypatch.setattr(ops, "compose", lambda *args: calls.append(args))
    monkeypatch.setattr(ops, "database_facts", lambda *_args, **_kwargs: facts)
    with pytest.raises(OpsError, match=table):
        ops.migration_check()
    assert not any("downgrade" in call for call in calls)
    assert calls[-1][-2:] == ("--if-exists", "journey_next_wp06_migration")


def test_database_facts_collects_exploration_and_profile_tables_for_preservation_and_rollback(monkeypatch):
    expected = {table: count for count, table in enumerate((*EXPLORATION_FACT_TABLES, *PROFILE_FACT_TABLES), 1)}
    queried = []

    def query(_service, _database, sql):
        if sql == "SELECT version_num FROM alembic_version":
            return ops.EXPECTED_MIGRATION_HEAD
        if sql.startswith('SELECT count(*) FROM "'):
            table = sql.split('"')[1]
            queried.append(table)
            return str(expected.get(table, 0))
        return "fixed-version-fingerprint" if "md5(" in sql else "0"

    monkeypatch.setattr(ops, "psql", query)
    facts = ops.database_facts("db-test", "journey_next_wp06_migration")

    assert {table: facts["counts"][table] for table in expected} == expected
    assert all(queried.count(table) == 1 for table in expected)
    with pytest.raises(OpsError, match="prevent adjacent schema rollback") as error:
        ops.require_safe_schema_rollback(facts)
    assert all(table in str(error.value) for table in expected)


@pytest.mark.parametrize("table", EXPLORATION_FACT_TABLES)
def test_migration_check_rejects_changed_exploration_facts_after_reupgrade(monkeypatch, table):
    calls = []
    current = {
        "migration_revision": ops.EXPECTED_MIGRATION_HEAD,
        "counts": dict.fromkeys((*ops.CURRENT_FACT_TABLES, "assignment_bound_reentry_invites"), 0),
        "task_version_fingerprint": "fixed",
        "invalid_constraints": 0,
        "critical_invariant_violations": 0,
    }
    baseline = {
        **current,
        "migration_revision": ops.AI_BASE_REVISION,
        "counts": {name: count for name, count in current["counts"].items()
                   if name not in ops.POST_AI_BASE_TABLES},
    }
    changed = copy.deepcopy(current)
    changed["counts"][table] = 1
    snapshots = iter((current, baseline, changed))
    monkeypatch.setattr(ops, "ensure_local_services", lambda: None)
    monkeypatch.setattr(ops, "psql", lambda *_args, **_kwargs: "")
    monkeypatch.setattr(ops, "compose", lambda *args: calls.append(args))
    monkeypatch.setattr(ops, "database_facts", lambda *_args, **_kwargs: next(snapshots))

    with pytest.raises(OpsError, match="re-upgrade changed persistent business facts"):
        ops.migration_check()
    assert any(call[-2:] == ("downgrade", ops.AI_BASE_REVISION) for call in calls)
    assert calls[-1][-2:] == ("--if-exists", "journey_next_wp06_migration")


def test_application_rollback_requires_immutable_images_and_preserves_facts(
    monkeypatch,
):
    candidate = "journey-c1-ops-api@sha256:" + "a" * 64
    rollback = "journey-c1-rollback-api@sha256:" + "b" * 64
    expected = {
        "migration_revision": "0073_mall_exchange_delivery",
        "counts": {"outcomes": 1},
    }
    probes: list[tuple[str, str, str, str]] = []
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "journey-c1-ops")
    monkeypatch.setenv("WP06_CANDIDATE_API_IMAGE", candidate)
    monkeypatch.setenv("WP06_ROLLBACK_API_IMAGE", rollback)
    monkeypatch.setattr(
        ops,
        "probe_api_image",
        lambda image, release, network, database_url: probes.append(
            (image, release, network, database_url)
        ),
    )
    monkeypatch.setattr(ops, "database_facts", lambda *_args: expected)

    result = ops.application_image_rollback("journey_next_restore_deadbeef", expected)

    assert result["status"] == "PASS"
    assert result["formal_facts_preserved"] is True
    assert [item[0] for item in probes] == [candidate, rollback, candidate]
    assert all(item[2] == "journey-c1-ops_default" for item in probes)

    monkeypatch.setenv("WP06_ROLLBACK_API_IMAGE", "journey-c1-rollback-api:latest")
    with pytest.raises(OpsError, match="immutable local digest"):
        ops.application_image_rollback("journey_next_restore_deadbeef", expected)
