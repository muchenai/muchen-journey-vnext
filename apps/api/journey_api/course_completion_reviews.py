"""Super-admin approval of an Academy learning record and its one-time series reward."""
from dataclasses import replace
from hashlib import sha256

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from journey_api.academy_progress import chapter_work_passed, completion_receipt, independent_steps, manual_statuses, work_counts
from journey_api.academy_routes import audit, fail, now, require_staff_entry
from journey_api.account_learning_owner import archived_owner, lock_learning_round
from journey_api.auth import Actor, get_actor, inherited_learner_ids
from journey_api.course_workspace_content import chapter_assessments, identifier, integer
from journey_api.course_workspace_models import CourseStudyAward, CourseStudyRecord, WorkspaceCourse
from journey_api.db import get_db
from journey_api.models import User
from journey_api.review_admin_access import require_super
from journey_api.review_admin_routes import envelope

router = APIRouter(prefix="/api/v1/ops/course-completions", dependencies=[Depends(require_staff_entry)])


def completion_status(study, state, independent=(0, 0)):
    if completion_receipt(state):
        return "approved"
    if manual_statuses(state).get("course"):
        return None
    if study["status"] != "passed":
        return None
    return "pending" if independent[0] == independent[1] else "assignments"


def review_key(row, owner, state):
    key = f"{row.id}/{owner}/{row.live['learningRevision']}/{row.live['revision']}"
    if state.get("manualUpdatedAt"):
        key += "/" + state["manualUpdatedAt"]
    return sha256(key.encode()).hexdigest()


def completion_list(session, actor):
    from journey_api.course_learning import progress
    from journey_api.course_link_time import link_totals
    from journey_api.course_workspace_routes import learner_directory

    people = session.scalars(learner_directory(actor)).unique().all()
    inherited = inherited_learner_ids(session, actor.organization_id, [p.id for p in people])
    # The corporate login takes precedence over a retired login sharing its records.
    people.sort(key=lambda p: p.id in inherited)
    by_owner = {inherited.get(p.id, p.id): p for p in people}
    records = session.execute(select(WorkspaceCourse, CourseStudyRecord)
        .join(CourseStudyRecord, WorkspaceCourse.id == CourseStudyRecord.course_id)
        .where(WorkspaceCourse.organization_id == actor.organization_id, WorkspaceCourse.scope == "academy",
               WorkspaceCourse.live.is_not(None), CourseStudyRecord.user_id.in_(by_owner),
               ~archived_owner(actor.organization_id, CourseStudyRecord.user_id))).all()
    record_course_ids = list({row.id for row, _ in records})
    rewards = {(course_id, owner): xp for course_id, owner, xp in session.execute(
        select(CourseStudyAward.course_id, CourseStudyAward.user_id, CourseStudyAward.xp).where(
            CourseStudyAward.organization_id == actor.organization_id, CourseStudyAward.scope == "academy",
            CourseStudyAward.course_id.in_(record_course_ids), CourseStudyAward.user_id.in_(by_owner),
            CourseStudyAward.award_key == "series-completion"))} if record_course_ids else {}
    steps = independent_steps(session, actor.organization_id, record_course_ids,
                                {p.id: owner for owner, p in by_owner.items()})
    times = link_totals(session, actor.organization_id, "academy", record_course_ids, list(by_owner)) if record_course_ids else {}
    entries = []
    for row, record in records:
        c = row.live
        if record.revision != c["learningRevision"]:
            continue
        person = by_owner[record.user_id]
        assignments = work_counts(steps.get((row.id, person.id), ()), record.state)
        course_times = times.get((row.id, record.user_id, c["learningRevision"]))
        paid = rewards.get((row.id, record.user_id))
        study = progress(c, record.state, scope="academy", link_times=course_times, settled=paid is not None)
        status = completion_status(study, record.state, assignments)
        if status not in ("pending", "approved"):
            continue
        receipt = completion_receipt(record.state) or {}
        tasks = [(ch["id"], task["id"]) for ch in c["chapters"] for task in chapter_assessments(ch)]
        passed = sum(chapter_work_passed(study["chapterProgress"][cid], tid) for cid, tid in tasks)
        learned = set(study["openedMaterialIds"]) | set(study["completedVideoIds"])
        entries.append(dict(courseId=str(row.id), courseTitle=c["title"], learnerId=str(person.id),
            learnerName=person.display_name, revision=record.revision, reviewKey=review_key(row, record.user_id, record.state),
            status=status, materialCount=len(c["materials"]),
            completedMaterialCount=sum(m["id"] in learned for m in c["materials"]),
            assignmentCount=assignments[0] + len(tasks), passedAssignmentCount=assignments[1] + passed,
            manual=bool(receipt.get("manual")), alreadyPaid=paid is not None,
            rewardXp=receipt.get("rewardXp", c["rewardXp"]), awardedXp=paid if paid is not None else receipt.get("awardedXp", 0),
            legacy=bool(receipt.get("legacy")), reviewedAt=receipt.get("reviewedAt")))
    return {"entries": sorted(entries, key=lambda e: (e["courseTitle"], e["learnerName"], e["learnerId"]))}


@router.get("")
def list_reviews(request: Request, actor: Actor = Depends(get_actor), session: Session = Depends(get_db)):
    require_super(session, actor)
    return envelope(request, completion_list(session, actor))


@router.post("")
def approve(request: Request, body: dict, actor: Actor = Depends(get_actor), session: Session = Depends(get_db)):
    from journey_api.course_learning import award, progress
    from journey_api.course_workspace_routes import learner_directory, lookup

    require_super(session, actor)
    principal = identifier(body.get("learnerId"))
    lock_learning_round(session, principal)
    row = lookup(session, actor, "academy", body.get("courseId"), live=True, lock=True)
    c = row.live
    owner = inherited_learner_ids(session, actor.organization_id, [principal]).get(principal, principal)
    revision = integer(body.get("revision"))
    if revision != c["learningRevision"]:
        fail("课程版本或学员档案已更新，请刷新后重试。", 409)
    if session.scalar(learner_directory(actor).where(User.id == principal)) is None or session.scalar(select(archived_owner(actor.organization_id, owner))):
        fail("未找到当前可审核的学员。", 404)
    record = session.get(CourseStudyRecord, (row.id, owner, revision), with_for_update=True)
    if record is None:
        fail("学员尚未完成课程。", 409)
    if body.get("reviewKey") != review_key(row, owner, record.state):
        fail("课程版本或学员档案已更新，请刷新后重试。", 409)
    if not completion_receipt(record.state):
        from journey_api.course_link_time import link_totals

        steps = independent_steps(session, actor.organization_id, [row.id], {principal:owner})
        counts = work_counts(steps.get((row.id, principal), ()), record.state)
        course_times = link_totals(session, actor.organization_id, "academy", [row.id], [owner]).get((row.id, owner, revision))
        previous = session.scalar(select(CourseStudyAward.xp).where(
            CourseStudyAward.course_id == row.id, CourseStudyAward.user_id == owner,
            CourseStudyAward.award_key == "series-completion"))
        study = progress(c, record.state, scope="academy", link_times=course_times, settled=previous is not None)
        if completion_status(study, record.state, counts) != "pending":
            fail("学员还有未学完的材料或未通过的作业。", 409)
        credited = previous if previous is not None else award(
            session, replace(actor, id=owner), row, "series-completion", c["title"], c["rewardXp"],
            issuer_name=actor.display_name)
        timestamp = now().isoformat()
        receipt = dict(reviewedAt=timestamp, reviewedBy=str(actor.id), rewardXp=c["rewardXp"], awardedXp=credited,
                       assignmentCount=counts[0] + sum(len(chapter_assessments(ch)) for ch in c["chapters"]))
        record.state = {**record.state, "completionReview": receipt, "updatedAt": timestamp}
        audit(session, request, actor, "academy.course-completion.approve", row.id)
        session.commit()
    return envelope(request, completion_list(session, actor))
