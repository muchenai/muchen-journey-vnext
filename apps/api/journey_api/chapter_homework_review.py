"""Teacher review of learner submissions embedded in AI Academy course chapters."""
from copy import deepcopy
from dataclasses import replace

from sqlalchemy import select

from journey_api.academy_routes import audit, fail, now
from journey_api.account_learning_owner import archived_owner, lock_learning_round
from journey_api.auth import inherited_learner_ids
from journey_api.course_answers import assessment_answer, put_answer
from journey_api.course_learning import award_assessment, settle
from journey_api.course_workspace_content import chapter_assessments, identifier, integer, key, text
from journey_api.course_workspace_models import CourseStudyRecord
from journey_api.course_workspace_routes import learner_directory, lookup
from journey_api.idempotency import find_replay, store_result
from journey_api.models import User
from journey_api.homework_reviewers import can_review


def review_submission_view(answer):
    return dict(answer, status=answer.get("status", "passed"), revision=answer.get("revision", 0),
                submittedAt=answer.get("time"), files=[dict(f, url="/api/review-native/course-answers/" + f["id"])
                                                      for f in answer.get("files", [])])


def chapter_review_rows(session, actor, rights, courses, people):
    authorized = {}
    for row in courses:
        tasks = [(ch, task) for ch in row.live["chapters"] for task in chapter_assessments(ch)
                 if can_review(actor, rights, task.get("reviewerId"), row.author_id)]
        if tasks:
            authorized[row.id] = (row.live, tasks)
    if not authorized or not people:
        return []
    owners = inherited_learner_ids(session, actor.organization_id, [p.id for p in people])
    accounts = {owners.get(p.id, p.id): p for p in people}
    records = session.scalars(select(CourseStudyRecord).where(CourseStudyRecord.course_id.in_(authorized),
        CourseStudyRecord.user_id.in_(accounts), ~archived_owner(actor.organization_id, CourseStudyRecord.user_id)))
    rows = []
    for record in records:
        course, tasks = authorized[record.course_id]
        person = accounts[record.user_id]
        if course["learningRevision"] != record.revision:
            continue
        for chapter, task in tasks:
            state = record.state.get("chapters", {}).get(chapter["id"], {})
            answer = assessment_answer(state, task["id"])
            if not answer:
                continue
            submission = review_submission_view(answer)
            history = state.get("assessmentReviewHistory", {}).get(task["id"], [])
            if history:
                submission["history"] = [review_submission_view(attempt) for attempt in history]
            rows.append(dict(courseId=str(record.course_id), courseRevision=record.revision,
                courseTitle=course["title"], chapterId=chapter["id"], chapterTitle=chapter["title"],
                assessmentId=task["id"], prompt=task["prompt"], type=task.get("type", "assignment"),
                reviewerId=task.get("reviewerId"), reviewerName=task.get("reviewerName"),
                learnerId=str(person.id), learnerName=person.display_name, xp=answer.get("expectedXp", task["xp"]),
                submission=submission))
    return sorted(rows, key=lambda item: item["submission"]["submittedAt"] or "", reverse=True)


def review_chapter(session, request, actor, rights, body):
    principal = identifier(body.get("learnerId"))
    lock_learning_round(session, principal)
    row = lookup(session, actor, "academy", body.get("courseId"), live=True, lock=True)
    if session.scalar(learner_directory(actor).where(User.id == principal)) is None:
        fail("未找到当前学员。", 404)
    owner = inherited_learner_ids(session, actor.organization_id, [principal]).get(principal, principal)
    if session.scalar(select(archived_owner(actor.organization_id, owner))):
        fail("该学习记录已归档。", 409)
    revision = integer(body.get("courseRevision"))
    if row.live["learningRevision"] != revision:
        fail("课程内容已更新，请刷新审核列表。", 409)
    chapter_id, task_id = key(body.get("chapterId")), key(body.get("assessmentId"))
    chapter = next((ch for ch in row.live["chapters"] if ch["id"] == chapter_id), None)
    task = next((t for t in chapter_assessments(chapter) if t["id"] == task_id), None) if chapter else None
    if task and not can_review(actor, rights, task.get("reviewerId"), row.author_id):
        fail("这份作业由其他老师审核。", 403)
    record = session.get(CourseStudyRecord, (row.id, owner, revision))
    if not task or not record:
        fail("未找到这份章节作业。", 404)
    state = deepcopy(record.state)
    cs = state["chapters"].get(chapter_id, {})
    sub = assessment_answer(cs, task_id)
    sub_id, expected = str(identifier(body.get("submissionId"))), integer(body.get("revision"))
    action = body["action"]
    replay = dict(actor_id=actor.id, command="academy.homework." + action,
                  key=f"{owner}/{sub_id}/{expected}", payload=body)
    if find_replay(session, **replay):
        return
    if not sub or sub.get("id") != sub_id or sub.get("revision") != expected:
        fail("提交记录已有更新，请刷新后重试。", 409)
    learner = replace(actor, id=owner)
    xp = sub["expectedXp"]
    timestamp = now().isoformat()
    if action == "gradeChapter":
        decision = body.get("decision")
        if sub.get("status") != "submitted":
            fail("没有等待作业审核的提交。", 409)
        if decision not in ("pass", "return"):
            fail("请选择通过或退回修改。")
        feedback = text(body.get("feedback"), 4000, decision == "return")
        status = "returned" if decision == "return" else ("awaiting_xp" if xp else "passed")
        sub.update(status=status, feedback=feedback, reviewedAt=timestamp, reviewedBy=str(actor.id))
    elif action == "awardChapter":
        if sub.get("status") != "awaiting_xp":
            fail("作业尚未通过审核，或经验已经核准。", 409)
        approved = integer(body.get("approvedXp"), 0, xp)
        feedback = text(body.get("feedback"), 4000)
        granted = award_assessment(session, learner, row, chapter, task, approved)
        sub.update(status="passed", xpFeedback=feedback, xpReviewedAt=timestamp, xpReviewedBy=str(actor.id),
                   approvedXp=approved, awardedXp=granted)
    else:
        fail("审核操作无效。")
    sub["revision"] += 1
    from journey_api.academy_homework_notifications import notify_chapter
    event_type = "XP_APPROVED" if action == "awardChapter" else "RETURNED" if sub["status"] == "returned" else "APPROVED"
    notify_chapter(session, row, owner, chapter, task, sub, event_type)
    put_answer(cs, task_id, sub)
    state["updatedAt"] = timestamp
    record.state = state
    settle(session, learner, row, state)
    audit(session, request, actor, replay["command"], row.id)
    store_result(session, **replay, response={"id": str(row.id)})
    session.commit()
