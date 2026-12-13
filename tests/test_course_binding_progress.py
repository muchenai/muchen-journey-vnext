from copy import deepcopy
from uuid import UUID

import pytest

from journey_api.account_reset_progress import apply_progress_reset, progress_plan
from journey_api.course_binding_progress import preserve_binding_material_progress
from journey_api.course_learning import new_state
from journey_api.course_workspace_models import CourseStudyRecord, WorkspaceCourse
from journey_api.db import SessionLocal
from test_academy_results import configure, source, sync, grade
from test_course_completion_reviews import FINAL, series_awards
from test_course_workspace import OPS, data, draft, people


def setup_video_course(author, uid, approver=None):
    raw = draft(video=True)
    raw["chapters"][0]["assessments"] = [dict(id="q",prompt="表单作业",xp=0)]
    course = data(author.post(OPS,json=dict(action="saveCourse",course=raw,intent="publish")))["courses"][0]
    if approver:
        course = data(approver.post(OPS,json=dict(action="reviewCourse",id=course["id"],revision=course["revision"],decision="approve")))["courses"][0]
    with SessionLocal.begin() as db:
        state = new_state()
        state.update(updatedAt="2026-12-10T00:00:00+00:00",completionReview={"legacy":True})
        state["watches"]["m1"] = dict(durationSeconds=100,watchedSeconds=100,positionSeconds=100,completed=True,
            session={"id":"stale-session"},updatedAt=state["updatedAt"])
        state["chapters"] = {"ch":{"assessments":{"q":{"status":"passed","text":"旧作业"}}}}
        db.add(CourseStudyRecord(course_id=UUID(course["id"]),user_id=uid,revision=course["learningRevision"],state=state))
    return course


@pytest.mark.parametrize("ordinary_author", [False, True])
def test_quiz_binding_preserves_video_but_requires_current_homework_review(people, ordinary_author):
    owner, ordinary, _, uid = people
    author = ordinary if ordinary_author else owner
    course = setup_video_course(author, uid, owner if ordinary_author else None)
    settings, oid = configure(uid)
    revised = deepcopy(course)
    revised["chapters"][0]["assessments"][0]["feishuQuizSet"] = "测试套题"
    updated = data(author.post(OPS,json=dict(action="saveCourse",course=revised,intent="publish")))["courses"][0]
    if ordinary_author:
        updated = data(owner.post(OPS,json=dict(action="reviewCourse",id=updated["id"],revision=updated["revision"],decision="approve")))["courses"][0]
    assert updated["learningRevision"] != course["learningRevision"]
    with SessionLocal() as db:
        state = db.get(CourseStudyRecord,(UUID(course["id"]),uid,updated["learningRevision"])).state
        assert state["watches"]["m1"]["completed"] is True
        assert state["watches"]["m1"]["session"] is None
        assert state["chapters"] == {} and "completionReview" not in state
    assert data(owner.get(FINAL))["entries"] == []
    first = source(oid, result="不及格", rid="recFail1")
    assert sync(settings, first)["updated"] == 1
    assert data(owner.get(FINAL))["entries"] == []
    assert sync(settings, source(oid, result="待人工复核", timestamp=first["fields"]["提交时间"] + 1000, rid="recPending1"))["updated"] == 1
    assert data(owner.get(FINAL))["entries"] == []
    data(grade(owner,updated,uid))
    [pending] = data(owner.get(FINAL))["entries"]
    assert pending["courseId"] == updated["id"] and pending["status"] == "pending"
    assert not series_awards(updated["id"],uid)


@pytest.mark.parametrize("change", ["video", "question"])
def test_actual_content_change_does_not_inherit_old_learning(people, change):
    owner, _, _, uid = people
    course = setup_video_course(owner, uid)
    revised = deepcopy(course)
    revised["chapters"][0]["assessments"][0]["feishuQuizSet"] = "测试套题"
    if change == "video": revised["materials"][0]["url"] = "https://example.com/replaced-video"
    else: revised["chapters"][0]["assessments"][0]["prompt"] = "新作业要求"
    updated = data(owner.post(OPS,json=dict(action="saveCourse",course=revised,intent="publish")))["courses"][0]
    with SessionLocal() as db:
        assert db.get(CourseStudyRecord,(UUID(course["id"]),uid,updated["learningRevision"])) is None
    assert data(owner.get(FINAL))["entries"] == []


def test_quiz_binding_does_not_restore_reset_account_progress(people):
    owner, _, _, uid = people
    course = setup_video_course(owner, uid)
    with SessionLocal.begin() as db:
        row = db.get(WorkspaceCourse,UUID(course["id"]))
        plan = progress_plan(db,row.organization_id,uid,lock=True)
        apply_progress_reset(db,row.organization_id,uid,plan)
    revised = deepcopy(course)
    revised["chapters"][0]["assessments"][0]["feishuQuizSet"] = "测试套题"
    updated = data(owner.post(OPS,json=dict(action="saveCourse",course=revised,intent="publish")))["courses"][0]
    with SessionLocal() as db:
        assert db.get(CourseStudyRecord,(UUID(course["id"]),uid,updated["learningRevision"])) is None


def test_inheritance_is_repeatable_and_keeps_new_review_and_progress(people):
    owner, _, _, uid = people
    course = setup_video_course(owner,uid)
    with SessionLocal.begin() as db:
        row = db.get(WorkspaceCourse,UUID(course["id"]))
        prior = deepcopy(row.live)
        current = deepcopy(prior)
        current["learningRevision"] += 1
        current["chapters"][0]["assessments"][0]["feishuQuizSet"] = "测试套题"
        existing = new_state()
        existing["chapters"] = {"ch":{"assessments":{"q":{"status":"passed","text":"新作业"}}}}
        db.add(CourseStudyRecord(course_id=row.id,user_id=uid,revision=current["learningRevision"],state=existing))
        db.flush()
        assert preserve_binding_material_progress(db,row,prior,current) == 1
        db.flush()
        assert preserve_binding_material_progress(db,row,prior,current) == 0
        state = db.get(CourseStudyRecord,(row.id,uid,current["learningRevision"])).state
        assert state["chapters"] == existing["chapters"] and state["watches"]["m1"]["completed"]
        assert "completionReview" not in state
