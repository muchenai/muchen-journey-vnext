"""Write a bell notification in the same transaction as a homework state change."""
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy.dialects.postgresql import insert

from journey_api.academy_homework_models import AcademyHomeworkNotification


def _record(session, organization_id, learner_id, event_key, event_type, title, details, answer):
    if event_type == "XP_APPROVED":
        details["awardedXp"] = answer.get("awardedXp", 0)
    feedback = answer.get("xpFeedback" if event_type == "XP_APPROVED" else "feedback")
    if event_type != "SUBMITTED" and feedback:
        details["feedback"] = feedback
    notice_id = uuid5(NAMESPACE_URL, f"journey/academy-homework/{learner_id}/{event_key}/{event_type}")
    session.execute(insert(AcademyHomeworkNotification).values(id=notice_id, organization_id=organization_id,
        learner_id=learner_id, event_type=event_type, title=title[:240], details=details)
        .on_conflict_do_nothing(index_elements=["id"]))


def notify_chapter(session, course, learner_id, chapter, task, answer, event_type):
    edition = course.live
    title = task.get("prompt", "").strip() or (chapter["title"] + " · 课后作业")
    details = dict(courseId=str(course.id), courseTitle=edition["title"], learningRevision=edition["learningRevision"],
                   chapterId=chapter["id"], assessmentId=task["id"])
    _record(session, course.organization_id, learner_id, f'chapter/{answer["id"]}/{answer["revision"]}', event_type,
            title, details, answer)


def notify_independent(session, work, learner_id, submission, event_type):
    details = dict(courseId=str(work.course_id), courseTitle=work.content["courseTitle"], workId=str(work.id))
    if work.content.get("chapterId"):
        details["chapterId"] = work.content["chapterId"]
    _record(session, work.organization_id, learner_id, f'independent/{work.id}/{submission.revision}', event_type,
            work.content["title"], details, submission.content)
