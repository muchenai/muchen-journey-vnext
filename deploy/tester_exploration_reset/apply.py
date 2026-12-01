"""Single-use, transaction-scoped cleanup of two verified exploration testers.

The host must first restore and rehearse its backup. It owns the commit.
No schema change survives this operation. Database foreign keys stay active.
"""
import re
from uuid import UUID

from sqlalchemy import select, text

from deploy.tester_exploration_reset.scope import TARGETS, build_plan, public_summary, require, resolve
from journey_api.models import AuditEntry


OPERATION = "exploration-two-feishu-testers-20261201"
AUDIT_ACTION = "exploration.test_records_reset"
MARKER_ID = UUID("66e649c2-9ece-4d93-86b8-bd70274b8cf3")

# Leaf-first order. Identifiers below are fixed in this reviewed operation.
# Only learner evidence with existing immutability triggers needs the bounded
# DDL maintenance window; all other deletions use ordinary constraint checks.
REMOVALS = (
    ("learner_notification_reads", "review_id", "reviews", None),
    ("coaching_feedback", "review_id", "reviews", "trg_coaching_feedback_immutable"),
    ("review_admin_decisions", "review_id", "reviews", None),
    ("review_claims", "review_id", "reviews", None),
    ("review_delegations", "review_id", "reviews", "trg_review_delegations_immutable"),
    ("evaluations", "id", "evaluations", "trg_reject_evaluation_mutation"),
    ("reviews", "id", "reviews", "trg_protect_review_history"),
    ("ai_advisory_records", "submission_id", "submissions", "trg_ai_advisory_records_immutable"),
    ("submission_versions", "id", "submission_versions", "submission_versions_immutable"),
    ("submissions", "id", "submissions", None),
    ("submission_drafts", "assignment_id", "assignments", None),
    ("ai_self_checks", "assignment_id", "assignments", None),
    ("exploration_self_checks", "assignment_id", "assignments", None),
    ("learning_material_completions", "assignment_id", "assignments", "learning_material_completions_immutable"),
    ("outbox_events", "id", "events", None),
    ("exploration_work", "assignment_id", "works", None),
    ("completion_codes", "id", "unconsumed_codes", None),
    ("assignments", "id", "dynamic_assignments", None),
    ("enrollments", "id", "dynamic_enrollments", None),
)


def _scope_params(plan):
    return dict(plan["scope"], org=plan["organization"])


def _require_no_dependencies(session, params):
    assignments = "any(cast(:assignments as uuid[]))"
    dynamic = "any(cast(:dynamic_enrollments as uuid[]))"
    formal = "any(cast(:formal_enrollments as uuid[]))"
    changed_formal = """(select distinct a.enrollment_id from assignments a
        where a.id=any(cast(:formal_assignments as uuid[])) and a.status<>'AVAILABLE')"""
    # These facts can affect admission, rewards, module access, attachments in
    # object storage, or another account. They require separate reconciliation.
    guards = {
        "outcomes": f"assignment_id={assignments} or enrollment_id={dynamic} or enrollment_id in {changed_formal}",
        "handoff_acceptances": f"target_assignment_id={assignments} or target_enrollment_id={dynamic}",
        "journey_admission_decisions": f"""enrollment_id in {changed_formal} or enrollment_id={dynamic}
            or exists (select 1 from json_array_elements_text(source_evaluation_ids) e(value)
            where e.value=any(cast(:evaluations as text[])))""",
        "join_contexts": f"enrollment_id={dynamic}",
        "invites": f"target_assignment_id={assignments}",
        "guild_contributions": "evaluation_id=any(cast(:evaluations as uuid[]))",
        "novice_unlock_debits": f"enrollment_id={dynamic}",
        "attachments": f"assignment_id={assignments}",
        "notification_deliveries": "event_id=any(cast(:events as uuid[]))",
        "outbox_events": """id=any(cast(:events as uuid[])) and
            (status='PROCESSING' or (owner_id is not null and owner_id<>all(cast(:users as uuid[]))))""",
        # Preserve old cancelled rounds and any other camp inside a shared
        # formal enrollment. Only non-pristine legacy assignments need reset.
        "enrollments": f"""id={formal} and exists (
                select 1 from assignments a where a.enrollment_id=enrollments.id
                and a.id={assignments} and a.status<>'AVAILABLE'
            ) and (status<>'ACTIVE' or exists (select 1 from assignments b
                where b.enrollment_id=enrollments.id and b.id<>all(cast(:assignments as uuid[]))))""",
    }
    for table, clause in guards.items():
        found = session.scalar(text(f"select exists(select from public.{table} where {clause})"), params)
        require(not found, f"Out-of-scope or active dependency in {table}")


def _remove(session, table, column, members, trigger):
    params = {"ids": members}
    where = f"{column}=any(cast(:ids as uuid[]))"
    count = session.scalar(text(f"select count(*) from public.{table} where {where}"), params)
    if not count:
        return 0
    if trigger:
        # A regular PostgreSQL table lock blocks other writers until commit or
        # rollback. Only the named non-constraint, non-internal evidence trigger
        # is suspended for this single deletion. FK and audit triggers stay on.
        session.execute(text(f"LOCK TABLE public.{table} IN ACCESS EXCLUSIVE MODE"))
        state = session.scalar(text("""select tgenabled from pg_trigger
            where tgrelid=to_regclass(:table) and tgname=:trigger
              and not tgisinternal and tgconstraint=0"""),
            {"table": "public." + table, "trigger": trigger})
        require(state == "O", f"Unexpected evidence trigger state on {table}")
        session.execute(text(f"ALTER TABLE public.{table} DISABLE TRIGGER {trigger}"))
    removed = session.execute(text(f"delete from public.{table} where {where}"), params).rowcount
    require(removed == count, f"Concurrent change in {table}")
    if trigger:
        session.execute(text(f"ALTER TABLE public.{table} ENABLE TRIGGER {trigger}"))
    return removed


def _clear_replays(session, params):
    # A direct draft response contains body and revision but no assignment ID.
    # Dynamic exploration writes it as part of the same transaction and using
    # the same key as exploration.draft. Never purge other modules' drafts.
    return session.execute(text("""delete from public.idempotency_records i where
        (i.actor_id=any(cast(:users as uuid[])) and (i.command like 'exploration.%' or
            (i.command='submission.draft.save' and exists (
                select from public.idempotency_records x where x.actor_id=i.actor_id
                  and x.key=i.key and x.command='exploration.draft'))))
        or (i.command in ('assignment.submit','assignment.start','learning_material.complete',
            'journey_stage.evidence_revision.start','journey_stage.evidence_revision.cancel',
            'review.start','review.finalize','review_admin.decision') and
            array[i.response_body->>'review_id', i.response_body->>'submission_id',
                  i.response_body->>'submission_version_id', i.response_body->>'evaluation_id',
                  i.response_body->>'assignment_id', i.response_body->>'resource_id']
            && cast(:objects as text[]))"""), params).rowcount


def _lock_rows(session, table, ids):
    session.execute(text(f"""select id from public.{table}
        where id=any(cast(:ids as uuid[])) order by id for update"""), {"ids": ids}).all()


def apply_reset(session, expected_fingerprint, *, backup_digest):
    require(all(isinstance(d, str) and re.fullmatch(r"[0-9a-f]{64}", d)
                for d in (backup_digest, expected_fingerprint)), "Missing verified plan or backup digest")
    require(not (session.new or session.deleted or session.dirty), "A clean maintenance session is required")
    # Roll back every DDL/DML change even if a caller catches an assertion
    # inside its outer transaction. The caller still owns the outer commit.
    with session.begin_nested():
        return _apply(session, expected_fingerprint, backup_digest)


def _apply(session, expected_fingerprint, backup_digest):
    session.execute(text("SET LOCAL lock_timeout = '4s'"))
    session.execute(text("SET LOCAL statement_timeout = '30s'"))
    session.execute(text("select pg_advisory_xact_lock(20261201, 2516038)"))
    previous = session.scalar(select(AuditEntry).where(AuditEntry.id == MARKER_ID))
    if previous:
        require((previous.action, previous.request_id, previous.result) == (AUDIT_ACTION, OPERATION, "SUCCESS"),
                "Unexpected operation marker")
        return {**previous.details, "status": "ALREADY_APPLIED"}

    organization, mapping = resolve(session)
    _lock_rows(session, "users", list(set(TARGETS) | set(mapping.values())))
    plan = build_plan(session)
    require(plan["fingerprint"] == expected_fingerprint and str(organization) == plan["organization"],
            "Approved inventory has changed")
    params = _scope_params(plan)
    _lock_rows(session, "enrollments", params["formal_enrollments"] + params["dynamic_enrollments"])
    _lock_rows(session, "assignments", params["assignments"])
    _lock_rows(session, "reviews", params["reviews"])
    _lock_rows(session, "completion_codes", params["unconsumed_codes"] + params["used_codes"])
    session.expire_all()
    require(build_plan(session)["fingerprint"] == expected_fingerprint, "Inventory changed during locking")
    _require_no_dependencies(session, params)
    counts = {"idempotency_records": _clear_replays(session, params)}
    for table, column, key, trigger in REMOVALS:
        counts[table] = _remove(session, table, column, params[key], trigger)
    counts["exploration_progress"] = session.execute(text("""delete from public.exploration_progress
        where organization_id=:org and user_id=any(cast(:users as uuid[]))"""), params).rowcount
    # Keep the stable formal assignment and increment its revision to prevent
    # stale submissions from a browser predating the reset.
    counts["formal_assignments_reset"] = session.execute(text("""update public.assignments
        set status='AVAILABLE', revision=revision+1 where organization_id=:org
        and id=any(cast(:formal_assignments as uuid[])) and status<>'AVAILABLE'"""), params).rowcount
    session.expire_all()
    after = build_plan(session)
    require(after["accounts"] == plan["accounts"] and after["scope"]["used_codes"] == params["used_codes"]
            and after["scope"]["assignments"] == params["formal_assignments"],
            "Identity, code binding or assignment verification failed")
    receipt = []
    for account in plan["accounts"]:
        totals = {"removed_work": 0, "removed_submissions": 0, "removed_reviews": 0}
        for old, fresh in zip(plan["owners"], after["owners"], strict=True):
            if old["principal"] != account["principal"]:
                continue
            prior, current = old["counts"], fresh["counts"]
            require(old["owner"] == fresh["owner"] and old["principal"] == fresh["principal"]
                    and current["other_assignments"] == prior["other_assignments"]
                    and current["formal_assignments"] == prior["formal_assignments"]
                    and set(current["assignment_states"]) <= {"AVAILABLE"}
                    and all(current[field] == 0 for field in (
                        "work", "treasure_drops", "progress_rows", "submissions", "submission_versions",
                        "submission_drafts", "reviews", "evaluations", "learning_material_completions",
                        "exploration_self_checks", "ai_self_checks", "unconsumed_codes")),
                    "Learner reset verification failed")
            totals["removed_work"] += prior["work"]
            totals["removed_submissions"] += prior["submissions"]
            totals["removed_reviews"] += prior["reviews"]
        receipt.append({"ordinal": account["ordinal"], **totals})
    result = {"status": "APPLIED", "counts": counts, "accounts": receipt,
              "before": public_summary(plan)["accounts"], "after": public_summary(after)["accounts"],
              "fingerprint": expected_fingerprint, "backup_digest": backup_digest}
    session.add(AuditEntry(id=MARKER_ID, organization_id=organization, action=AUDIT_ACTION,
                           request_id=OPERATION, resource_type="exploration_learner_records",
                           result="SUCCESS", details=result))
    session.flush()
    return result
