"""Super-admin decisions for one learner and one published Academy course."""
from dataclasses import replace

from sqlalchemy import or_, select

from journey_api.academy_legacy_progress import ACTION as LEGACY_ACTION, apply_legacy_decision, legacy_decisions, legacy_stage
from journey_api.academy_models import AcademyLearningRecord
from journey_api.academy_progress import OPTIONS, course_steps, current_stage, independent_steps, manual_statuses
from journey_api.academy_routes import course_row, course_view as legacy_view, fail, now, record_row
from journey_api.account_learning_owner import archived_owner, course_reset_cutoff, lock_learning_round
from journey_api.auth import inherited_learner_ids
from journey_api.course_learning import award, new_state, reviewed_progress
from journey_api.course_link_time import link_totals
from journey_api.course_workspace_content import identifier
from journey_api.course_workspace_models import CourseStudyAward, CourseStudyRecord
from journey_api.idempotency import canonical_hash, find_replay, store_result
from journey_api.identity import add_audit
from journey_api.models import AuditEntry, User
from journey_api.review_admin_access import require_super

ACTION = "academy.progress.adjust"


def _history(session, org, cid, principal, owner, action):
    query = select(AuditEntry).where(
        AuditEntry.organization_id == org, AuditEntry.resource_type == "academy",
        AuditEntry.action == action, AuditEntry.resource_id == cid, AuditEntry.result == "SUCCESS",
        or_(AuditEntry.details["learnerId"].as_string() == str(principal),
            AuditEntry.details["ownerId"].as_string() == str(owner)),
    ).order_by(AuditEntry.occurred_at.desc(), AuditEntry.id.desc()).limit(20)
    return [dict(actor=e.details["actorName"], time=e.details["changedAt"], reason=e.details["reason"],
                 changes=e.details["changes"], awardedXp=e.details["awardedXp"]) for e in session.scalars(query)]


def _workspace_detail(session, actor, row, principal, owner, write):
    c = row.live
    revision = c["learningRevision"]
    independent = independent_steps(session, actor.organization_id, [row.id], {principal: owner}, lock=write)
    assignments = independent.get((row.id, principal), ())
    record = session.get(CourseStudyRecord, (row.id, owner, revision), with_for_update=write)
    state = record.state if record else new_state()
    times = link_totals(session, actor.organization_id, "academy", [row.id], [owner]).get((row.id, owner, revision))
    receipt = session.scalar(select(CourseStudyAward).where(
        CourseStudyAward.organization_id == actor.organization_id, CourseStudyAward.course_id == row.id,
        CourseStudyAward.user_id == owner, CourseStudyAward.award_key == "series-completion"))
    learning = reviewed_progress(c, state, "academy", assignments, link_times=times, settled=receipt is not None)
    remaining = {k: v for k, v in manual_statuses(state).items() if k != "course"}
    automatic = reviewed_progress(c, {**state, "manualStatuses": remaining}, "academy", assignments,
                                  link_times=times, settled=receipt is not None)
    steps = course_steps(c, state, assignments, times, learning)
    info = dict(courseTitle=c["title"], courseRevision=c["revision"], status=learning["studyStatus"],
                actual=automatic["studyStatus"], manual=manual_statuses(state).get("course"),
                percent=learning["percent"], stage=current_stage(learning, steps), steps=steps,
                rewardXp=c["rewardXp"], creditedXp=receipt.xp if receipt else None,
                manualUpdatedAt=state.get("manualUpdatedAt"))
    return info, record


def _legacy_detail(session, actor, row, principal, owner, write):
    org = actor.organization_id
    record = session.get(AcademyLearningRecord, (org, owner, row.id), with_for_update=write)
    decision = legacy_decisions(session, org, [row.id], {principal: owner}).get((row.id, principal)) if record else None
    times = link_totals(session, org, "legacy", [row.id], [owner]).get((row.id, owner, 0))
    view = legacy_view(row, record, link_times=times)
    actual = view["studyStatus"]
    apply_legacy_decision(view, decision)
    return dict(courseTitle=view["title"], courseRevision=row.revision, status=view["studyStatus"],
                actual=actual, manual=view.get("manualCourseStatus"), percent=view["progress"],
                stage=legacy_stage(view), steps=[], rewardXp=0, creditedXp=None,
                manualUpdatedAt=(decision or {}).get("changedAt")), record


def _changes(body, info):
    reason = body.get("reason")
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 300:
        fail("请填写调整原因，最多 300 字。")
    raw = body.get("changes")
    if not isinstance(raw, dict) or not raw:
        fail("请至少调整一项状态。")
    targets = {s["key"]: s for s in info["steps"]}
    targets["course"] = dict(kind="course", label="整门课程", status=info["status"],
                             manual=info["manual"], actual=info["actual"])
    changes = []
    for key, choice in raw.items():
        step = targets.get(key)
        if not step or choice not in ("auto", *OPTIONS[step["kind"]]):
            fail("学习项目或状态无效，请重新打开后再调整。")
        if choice == (step["manual"] or "auto"):
            continue
        changes.append(dict(key=key, label=step["label"], name=step.get("name", ""), before=step["status"],
                            priorChoice=step["manual"] or "auto", choice=choice,
                            after=step["actual"] if choice == "auto" else choice))
    if not changes:
        fail("没有需要保存的状态变更。")
    return changes, reason.strip()


def _save_workspace(session, actor, row, owner, record, info, changes, timestamp):
    course = row.live
    if record is None:
        record = CourseStudyRecord(course_id=row.id, user_id=owner, revision=course["learningRevision"], state=new_state())
        session.add(record)
    state = dict(record.state)
    choices = dict(manual_statuses(state))
    for change in changes:
        if change["choice"] == "auto":
            choices.pop(change["key"], None)
        else:
            choices[change["key"]] = change["choice"]
    state.update(manualStatuses=choices, manualUpdatedAt=timestamp)
    credited = 0
    if any(ch["key"] == "course" and ch["choice"] == "completed" for ch in changes):
        # Same transaction, award key and learner receipt as the normal final review.
        if info["creditedXp"] is None:
            credited = award(session, replace(actor, id=owner), row, "series-completion", course["title"],
                             course["rewardXp"], issuer_name=actor.display_name)
            state["manualRewardIssued"] = True
        state["manualCompletion"] = dict(
            manual=True, reviewedAt=timestamp, reviewedBy=str(actor.id), rewardXp=course["rewardXp"],
            awardedXp=credited if info["creditedXp"] is None else info["creditedXp"],
            assignmentCount=sum(step["kind"] in ("assessment", "homework") for step in info["steps"]))
    elif "course" not in choices or choices["course"] != "completed":
        state.pop("manualCompletion", None)
    record.state = state
    return credited


def manage_progress(session, request, actor, body):
    from journey_api.course_workspace_routes import check_revision, learner_directory, lookup

    require_super(session, actor)
    org = actor.organization_id
    principal = identifier(body.get("learnerId"))
    cid = identifier(body.get("courseId"))
    write = body["action"] == "adjustProgress"
    legacy = body.get("legacy", False)
    if type(legacy) is not bool:
        fail("课程类型无效。")
    lock_learning_round(session, principal)
    person = session.scalar(learner_directory(actor).where(User.id == principal))
    owner = inherited_learner_ids(session, org, [principal]).get(principal, principal)
    if not person or session.scalar(select(archived_owner(org, owner))):
        fail("未找到当前可调整的学员。", 404)
    row = course_row(session, actor, cid, public=True, lock=write) if legacy else lookup(
        session, actor, "academy", cid, live=True, lock=write)
    action = LEGACY_ACTION if legacy else ACTION
    check_revision(body.get("courseRevision"), row.revision if legacy else row.live["revision"])
    if write:
        replay = dict(actor_id=actor.id, command=action, key=str(identifier(body.get("requestId"))), payload=body)
        saved = find_replay(session, **replay)
        if saved:
            return saved
    load = _legacy_detail if legacy else _workspace_detail
    info, record = load(session, actor, row, principal, owner, write)
    cutoff = course_reset_cutoff(session, org, principal)
    # Reject stale dialogs, including changed recipients, evidence, learning rounds and live editions.
    fingerprint = canonical_hash(dict(
        courseId=str(cid), revision=info["courseRevision"], legacy=legacy, learnerId=str(principal),
        owner=str(owner), reset=cutoff.isoformat() if cutoff else None, changedAt=info["manualUpdatedAt"],
        credited=info["creditedXp"], status=info["status"], stage=info["stage"].get("label"),
        steps=[(s["key"], s["actual"], s["manual"], s.get("revision"), s.get("workRevision")) for s in info["steps"]]))
    if not write:
        return dict(info, learnerName=person.display_name, learnerId=str(principal), courseId=str(cid), legacy=legacy,
                    versionKey=fingerprint, history=_history(session, org, cid, principal, owner, action))
    if body.get("versionKey") != fingerprint:
        fail("学习记录或管理员设置已更新，请重新加载后再调整。", 409)
    changes, reason = _changes(body, info)
    timestamp = now().isoformat()
    if legacy:
        if record is None:
            record_row(session, replace(actor, id=owner), cid)
        credited = 0
    else:
        credited = _save_workspace(session, actor, row, owner, record, info, changes, timestamp)
        # Restoring the whole course and several tasks together can change the
        # resulting automatic state. Audit the outcome of the entire operation.
        if len(changes) > 1:
            restored = next((c for c in changes if c["key"] == "course" and c["choice"] == "auto"), None)
            if restored:
                session.flush()
                updated, _ = _workspace_detail(session, actor, row, principal, owner, False)
                restored["after"] = updated["status"]
    course_choice = next((c["choice"] for c in changes if c["key"] == "course"), info["manual"])
    add_audit(session, request_id=request.state.request_id, action=action, resource_type="academy",
              resource_id=cid, result="SUCCESS", organization_id=org, actor_id=actor.id,
              details=dict(actorName=actor.display_name, learnerId=str(principal), ownerId=str(owner),
                           courseTitle=info["courseTitle"], courseRevision=info["courseRevision"],
                           courseChoice=None if course_choice == "auto" else course_choice,
                           reason=reason, changedAt=timestamp, changes=changes, awardedXp=credited))
    result = dict(saved=True, awardedXp=credited, changed=len(changes))
    store_result(session, **replay, response=result)
    session.commit()
    return result
