"""Status overlays for the original, single-material (non-XP) Academy catalog."""
from sqlalchemy import or_, select

from journey_api.account_learning_owner import course_reset_cutoff
from journey_api.models import AuditEntry


ACTION = "academy.legacy.progress.adjust"


def legacy_decisions(session, organization_id, course_ids, owners):
    """The legacy record has no JSON field. Read the latest decision in this learning round."""
    if not course_ids or not owners:
        return {}
    principals = {str(uid): uid for uid in owners}
    by_owner = {str(owner): principal for principal, owner in owners.items()}
    entries = session.scalars(select(AuditEntry).where(
        AuditEntry.organization_id == organization_id,
        AuditEntry.resource_type == "academy", AuditEntry.resource_id.in_(course_ids),
        AuditEntry.action == ACTION, AuditEntry.result == "SUCCESS",
        or_(AuditEntry.details["learnerId"].as_string().in_(principals),
            AuditEntry.details["ownerId"].as_string().in_(by_owner)),
    ).order_by(AuditEntry.occurred_at.desc(), AuditEntry.id.desc()))
    latest, cutoffs = {}, {}
    for event in entries:
        info = event.details
        person = principals.get(info["learnerId"]) or by_owner.get(info["ownerId"])
        key = event.resource_id, person
        if not person or key in latest:
            continue
        if person not in cutoffs:
            cutoffs[person] = course_reset_cutoff(session, organization_id, person)
        cutoff = cutoffs[person]
        if cutoff and event.occurred_at <= cutoff:
            continue
        latest[key] = info
    return latest


def apply_legacy_decision(view, decision):
    """Retain recorded seconds, favorites and the actual record for returning to automatic mode."""
    if not decision:
        return view
    choice = decision.get("courseChoice")
    if not choice:
        return view
    view.update(manualCourseStatus=choice, manualUpdatedAt=decision["changedAt"],
                completed=choice == "completed", studyStatus=choice)
    view["progress"] = 100 if choice == "completed" else 0 if choice == "not_started" else min(view["progress"], 99)
    return view


def legacy_stage(view):
    stage = view["studyStatus"]
    if stage == "completed":
        return dict(label="课程已完成", detail="管理员设置" if view.get("manualCourseStatus") else "单项课程")
    label = "正在学习课程任务 1" if stage == "learning" else "待学习课程任务 1"
    return dict(label=label, detail=view["title"])
