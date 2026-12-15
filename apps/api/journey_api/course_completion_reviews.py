"""Super-admin approval of an Academy learning record and its one-time series reward."""
from collections import defaultdict
from dataclasses import replace
from hashlib import sha256

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from journey_api.academy_homework_models import AcademyHomework, AcademyHomeworkRecipient, AcademyHomeworkSubmission
from journey_api.academy_routes import audit, fail, now, require_staff_entry
from journey_api.account_learning_owner import archived_owner, lock_learning_round
from journey_api.auth import Actor, get_actor, inherited_learner_ids
from journey_api.course_workspace_content import chapter_assessments, identifier, integer
from journey_api.course_workspace_models import CourseStudyRecord, WorkspaceCourse
from journey_api.db import get_db
from journey_api.models import User
from journey_api.review_admin_access import require_super
from journey_api.review_admin_routes import envelope

router = APIRouter(prefix="/api/v1/ops/course-completions", dependencies=[Depends(require_staff_entry)])


def independent_counts(session, organization_id, course_ids, owners):
    """Count only published assignments actually delivered to each current login."""
    if not course_ids or not owners:
        return {}
    delivered = session.execute(select(AcademyHomework.course_id, AcademyHomework.id, AcademyHomeworkRecipient.user_id)
        .join(AcademyHomeworkRecipient, AcademyHomeworkRecipient.work_id == AcademyHomework.id)
        .where(AcademyHomework.organization_id == organization_id, AcademyHomework.course_id.in_(course_ids),
               AcademyHomework.status == "published", AcademyHomeworkRecipient.user_id.in_(owners))).all()
    if not delivered:
        return {}
    passed = set(session.execute(select(AcademyHomeworkSubmission.work_id, AcademyHomeworkSubmission.user_id)
        .where(AcademyHomeworkSubmission.work_id.in_({work for _, work, _ in delivered}),
               AcademyHomeworkSubmission.user_id.in_(set(owners.values())), AcademyHomeworkSubmission.status.in_(("passed", "awaiting_xp")))).all())
    counts = defaultdict(lambda: [0, 0])
    for course, work, person in delivered:
        count = counts[course, person]
        count[0] += 1
        count[1] += int((work, owners[person]) in passed)
    return counts


def completion_status(study, state, independent=(0, 0)):
    if (state or {}).get("completionReview"):
        return "approved"
    if study["status"] != "passed":
        return None
    return "pending" if independent[0] == independent[1] else "assignments"


def review_key(row, owner):
    return sha256(f"{row.id}/{owner}/{row.live['learningRevision']}/{row.live['revision']}".encode()).hexdigest()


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
    counts = independent_counts(session, actor.organization_id, record_course_ids,
                                {p.id: owner for owner, p in by_owner.items()})
    times = link_totals(session, actor.organization_id, "academy", record_course_ids, list(by_owner)) if record_course_ids else {}
    entries = []
    for row, record in records:
        c = row.live
        if record.revision != c["learningRevision"]:
            continue
        person = by_owner[record.user_id]
        assignments = counts.get((row.id, person.id), (0, 0))
        course_times = times.get((row.id, record.user_id, c["learningRevision"]))
        status = completion_status(progress(c, record.state, scope="academy", link_times=course_times), record.state, assignments)
        if status not in ("pending", "approved"):
            continue
        receipt = record.state.get("completionReview") or {}
        entries.append(dict(courseId=str(row.id), courseTitle=c["title"], learnerId=str(person.id),
            learnerName=person.display_name, revision=record.revision, reviewKey=review_key(row, record.user_id),
            status=status, materialCount=len(c["materials"]),
            assignmentCount=receipt.get("assignmentCount", assignments[0] + sum(len(chapter_assessments(ch)) for ch in c["chapters"])),
            rewardXp=receipt.get("rewardXp", c["rewardXp"]), awardedXp=receipt.get("awardedXp", 0),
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
    if revision != c["learningRevision"] or body.get("reviewKey") != review_key(row, owner):
        fail("课程版本或学员档案已更新，请刷新后重试。", 409)
    if session.scalar(learner_directory(actor).where(User.id == principal)) is None or session.scalar(select(archived_owner(actor.organization_id, owner))):
        fail("未找到当前可审核的学员。", 404)
    record = session.get(CourseStudyRecord, (row.id, owner, revision), with_for_update=True)
    if record is None:
        fail("学员尚未完成课程。", 409)
    if not record.state.get("completionReview"):
        from journey_api.course_link_time import link_totals

        counts = independent_counts(session, actor.organization_id, [row.id], {principal:owner}).get((row.id, principal), (0, 0))
        course_times = link_totals(session, actor.organization_id, "academy", [row.id], [owner]).get((row.id, owner, revision))
        if completion_status(progress(c, record.state, scope="academy", link_times=course_times), record.state, counts) != "pending":
            fail("学员还有未学完的材料或未通过的作业。", 409)
        credited = award(session, replace(actor, id=owner), row, "series-completion", c["title"], c["rewardXp"],
                         issuer_name=actor.display_name)
        timestamp = now().isoformat()
        receipt = dict(reviewedAt=timestamp, reviewedBy=str(actor.id), rewardXp=c["rewardXp"], awardedXp=credited,
                       assignmentCount=counts[0] + sum(len(chapter_assessments(ch)) for ch in c["chapters"]))
        record.state = {**record.state, "completionReview": receipt, "updatedAt": timestamp}
        audit(session, request, actor, "academy.course-completion.approve", row.id)
        session.commit()
    return envelope(request, completion_list(session, actor))
