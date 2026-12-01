"""Read-only exploration inventory for two specifically identified QA accounts."""
import hashlib
import json
from uuid import UUID

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session

from journey_api.config import get_settings
from journey_api.db import engine
from journey_api.directory_cache_models import DirectoryMember
from journey_api.exploration_models import ExplorationProgress, ExplorationWork
from journey_api.models import (Assignment, CompletionCode, Enrollment, Evaluation, ExternalIdentity,
                                NotificationDelivery, OutboxEvent, Review, Submission, SubmissionVersion,
                                TaskDefinition, User)
from journey_api.review_admin_routes import directory_subject
from journey_api.review_camps import exploration_task_scope


TARGETS = {
    UUID("8ea370e6-72b4-43c5-a148-2451294d071a"): "0fff72e473e2d02cb3b53c516978e2ab90c2b73b6f2e66a0b0c03e5501c2892b",
    UUID("f6a612a9-1ffc-4178-a982-8aa953351ccf"): "89281819a743314116f9a148a19958de652d806529371c2e5ba10627bfdb1d06",
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def resolve(session):
    principals = session.scalars(select(User).where(User.id.in_(TARGETS))).all()
    require(len(principals) == 2 and len({u.organization_id for u in principals}) == 1,
            "Expected two distinct accounts in the same organization")
    org = principals[0].organization_id
    settings = get_settings()
    require(org == settings.feishu_learner_organization_id, "Unexpected Feishu organization")
    owners = {}
    for user in principals:
        require(user.status.value == "ACTIVE", "Inactive corporate account")
        bound = session.scalars(select(ExternalIdentity.subject).where(
            ExternalIdentity.user_id == user.id, ExternalIdentity.organization_id == org,
            ExternalIdentity.provider == "FEISHU", ExternalIdentity.revoked_at.is_(None))).all()
        employee_digest = func.encode(func.sha256(func.convert_to(func.concat(
            DirectoryMember.profile["name"].as_string(), func.chr(31),
            DirectoryMember.profile["employee_no"].as_string()), "UTF8")), "hex")
        directory = session.scalars(select(DirectoryMember.open_id).where(
            DirectoryMember.organization_id == org, DirectoryMember.app_id == settings.feishu_app_id,
            DirectoryMember.profile["name"].as_string() == user.display_name,
            employee_digest == TARGETS[user.id])).all()
        require(len(bound) == len(directory) == 1 and directory_subject(directory[0]) == bound[0],
                "Directory employee number and active Feishu binding must identify the same account")
        mapped = session.execute(select(CompletionCode.user_id, CompletionCode.used_at,
            CompletionCode.organization_id).where(CompletionCode.migrated_to_user_id == user.id)).all()
        require(len(mapped) <= 1 and all(used and organization == org for _, used, organization in mapped),
                "Missing or conflicting migration ownership")
        owner = mapped[0][0] if mapped else user.id
        if mapped:
            source = session.get(User, owner)
            require(owner not in TARGETS and source and source.organization_id == org
                    and source.status.value == "DISABLED", "Invalid original learner identity")
        outbound = session.execute(select(CompletionCode.user_id, CompletionCode.migrated_to_user_id,
            CompletionCode.used_at).where(CompletionCode.user_id.in_({user.id, owner}))).all()
        for origin, destination, used in outbound:
            if used or destination:
                require(bool(used) and origin == owner and destination == user.id and owner != user.id,
                        "Unexpected migration relationship on one of the selected accounts")
        if owner != user.id:
            inbound = session.scalar(select(func.count()).select_from(CompletionCode).where(
                CompletionCode.migrated_to_user_id == owner))
            require(not inbound, "Chained or ambiguous learner ownership")
        require({user.id, owner}.isdisjoint(set(owners) | set(owners.values())),
                "Two selected learners share a record owner")
        owners[user.id] = owner
    return org, owners


def inventory(session, org, owner_id):
    assigned_rows = session.execute(select(Assignment.id, Assignment.enrollment_id, Assignment.task_definition_id,
        Enrollment.novice_task_id, Assignment.status, Assignment.revision, exploration_task_scope().label("is_exploration"))
        .select_from(Assignment)
        .join(Enrollment, and_(Enrollment.id == Assignment.enrollment_id,
                               Enrollment.organization_id == Assignment.organization_id))
        .join(TaskDefinition, and_(TaskDefinition.id == Assignment.task_definition_id,
                                   TaskDefinition.organization_id == Assignment.organization_id))
        .where(Assignment.organization_id == org, Enrollment.learner_id == owner_id)).all()
    assignments = {r.id: r for r in assigned_rows if r.is_exploration}
    dynamic = {r.id for r in assignments.values() if r.novice_task_id is not None}
    dynamic_enrollments = {assignments[id_].enrollment_id for id_ in dynamic}
    require(all(assignments[id_].novice_task_id == assignments[id_].task_definition_id for id_ in dynamic),
            "Dynamic enrollment points at a different task")
    require(len(dynamic_enrollments) == len(dynamic) and
            not any(r.enrollment_id in dynamic_enrollments and r.id not in dynamic for r in assigned_rows),
            "Dynamic enrollment contains another task")
    own_work = session.execute(select(ExplorationWork.assignment_id, ExplorationWork.user_id,
        ExplorationWork.task_id, ExplorationWork.opened_materials, ExplorationWork.checkin_confirmed,
        ExplorationWork.completed_at).where(ExplorationWork.organization_id == org,
        or_(ExplorationWork.user_id == owner_id, ExplorationWork.assignment_id.in_(assignments)))).all()
    for work in own_work:
        item = assignments.get(work.assignment_id)
        require(item is not None and work.user_id == owner_id and item.task_definition_id == work.task_id
                and item.novice_task_id == work.task_id, "Work ownership or task camp mismatch")
    progress = session.get(ExplorationProgress, (org, owner_id))
    tasks = list(assignments)
    counts = dict(exploration_assignments=len(tasks), other_assignments=len(assigned_rows)-len(tasks),
                  formal_assignments=sum(r.novice_task_id is None for r in assignments.values()),
                  assignment_states={}, work=len(own_work), opened_materials=sum(len(w.opened_materials or []) for w in own_work),
                  checkins=sum(w.checkin_confirmed for w in own_work), completed_work=sum(w.completed_at is not None for w in own_work),
                  progress_rows=int(progress is not None), treasure_drops=len((progress.treasures or {}).get("drops", [])) if progress else 0)
    for item in assignments.values():
        label = item.status.value
        counts["assignment_states"][label] = counts["assignment_states"].get(label, 0) + 1
    # All tables below are linked by specific learner-owned objects; do not
    # include reviews authored by either tester for a different learner.
    refs = {"assignment": "select unnest(cast(:tasks as uuid[]))",
            "review": "select id from reviews where organization_id=:org and assignment_id=any(cast(:tasks as uuid[]))",
            "submission": "select id from submissions where organization_id=:org and assignment_id=any(cast(:tasks as uuid[]))"}
    children = {
        "assignment": ("submissions", "reviews", "submission_drafts", "ai_self_checks",
                       "exploration_self_checks", "learning_material_completions", "attachments"),
        "submission": ("submission_versions", "submission_version_attachments", "ai_advisory_records"),
        "review": ("review_claims", "review_delegations", "evaluations", "coaching_feedback",
                   "review_admin_decisions", "learner_notification_reads"),
    }
    for parent, tables in children.items():
        for table in tables:
            counts[table] = session.scalar(text(f"select count(*) from {table} where {parent}_id in ({refs[parent]})"),
                                           {"org": org, "tasks": tasks})
    counts["unconsumed_codes"] = session.scalar(select(func.count()).select_from(CompletionCode).where(
        CompletionCode.organization_id == org, CompletionCode.user_id == owner_id, CompletionCode.used_at.is_(None)))
    counts["used_migration_links"] = session.scalar(select(func.count()).select_from(CompletionCode).where(
        CompletionCode.organization_id == org, CompletionCode.user_id == owner_id, CompletionCode.used_at.is_not(None)))
    formal = set(assignments) - dynamic
    def ids(model, *conditions):
        return set(session.scalars(select(model.id).where(*conditions)))

    subs = ids(Submission, Submission.organization_id == org, Submission.assignment_id.in_(tasks))
    versions = ids(SubmissionVersion, SubmissionVersion.submission_id.in_(subs))
    reviews = ids(Review, Review.organization_id == org, Review.assignment_id.in_(tasks))
    evaluations = ids(Evaluation, Evaluation.organization_id == org, Evaluation.review_id.in_(reviews))
    # A base enrollment may contain other modules. Only a single-task dynamic
    # enrollment is itself a removable object and included in event scope.
    objects = set(tasks) | dynamic_enrollments | subs | versions | reviews | evaluations
    events = ids(OutboxEvent, OutboxEvent.aggregate_id.in_(objects),
                 or_(OutboxEvent.organization_id == org, OutboxEvent.organization_id.is_(None)))
    deliveries = ids(NotificationDelivery, NotificationDelivery.organization_id == org, NotificationDelivery.event_id.in_(events))
    code = (CompletionCode.organization_id == org, CompletionCode.user_id == owner_id)
    scope = dict(users={owner_id}, assignments=set(tasks), formal_assignments=formal, dynamic_assignments=dynamic,
                 dynamic_enrollments=dynamic_enrollments, formal_enrollments={assignments[id_].enrollment_id for id_ in formal},
                 works={w.assignment_id for w in own_work}, submissions=subs, submission_versions=versions,
                 reviews=reviews, evaluations=evaluations, objects=objects, events=events, deliveries=deliveries,
                 unconsumed_codes=ids(CompletionCode, *code, CompletionCode.used_at.is_(None)),
                 used_codes=ids(CompletionCode, *code, CompletionCode.used_at.is_not(None)))
    # State/revision changes between planning and applying are significant
    # even when the list of assignment IDs and counts does not change.
    revisions = sorted((str(r.id), r.status.value, r.revision) for r in assignments.values())
    return counts, scope, revisions


def build_plan(session):
    """Caller owns transaction and any locks. The plan contains no answer or code text."""
    org, resolved = resolve(session)
    accounts, owners, all_scope, revisions = [], [], {}, []
    for ordinal, (principal, effective) in enumerate(sorted(resolved.items()), start=1):
        members = sorted({principal, effective})
        accounts.append(dict(principal=str(principal), ordinal=ordinal,
                             effective_owner=str(effective), owners=[str(member) for member in members]))
        for member in members:
            counts, scope, states = inventory(session, org, member)
            owners.append(dict(owner=str(member), principal=str(principal), counts=counts))
            revisions.extend(states)
            for key, values in scope.items():
                all_scope.setdefault(key, set()).update(values)
    scope = {key: sorted(str(item) for item in values) for key, values in all_scope.items()}
    plan = dict(organization=str(org), accounts=accounts, owners=owners, scope=scope)
    fingerprint_input = json.dumps([plan, sorted(revisions)], sort_keys=True, separators=(",", ":")).encode()
    plan["fingerprint"] = hashlib.sha256(fingerprint_input).hexdigest()
    return plan


def public_summary(plan):
    accounts = []
    for account in plan["accounts"]:
        account_counts = [row["counts"] for row in plan["owners"] if row["principal"] == account["principal"]]
        counts = {key: sum(row[key] for row in account_counts) for key in account_counts[0] if key != "assignment_states"}
        states = {}
        for row in account_counts:
            for state, count in row["assignment_states"].items():
                states[state] = states.get(state, 0) + count
        counts["assignment_states"] = states
        accounts.append(dict(ordinal=account["ordinal"], counts=counts))
    return {"accounts": accounts, "fingerprint": plan["fingerprint"]}


def main():
    with Session(engine, autoflush=False) as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        require(session.scalar(text("SHOW transaction_read_only")) == "on", "Read-only transaction required")
        plan = build_plan(session)
        session.rollback()
    print(json.dumps(public_summary(plan), ensure_ascii=False))


if __name__ == "__main__":
    main()
