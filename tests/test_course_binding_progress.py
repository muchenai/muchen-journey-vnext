from copy import deepcopy
from uuid import UUID

from sqlalchemy import select

import pytest

from journey_api.account_reset_progress import apply_progress_reset, progress_plan
from journey_api.course_learning import new_state
from journey_api.course_workspace_content import publish_edition
from journey_api.course_workspace_models import CourseStudyRecord, WorkspaceCourse
from journey_api.db import SessionLocal
from test_academy_results import configure, form_links, source, sync
from test_course_completion_reviews import FINAL, series_awards
from test_course_workspace import OPS, data, draft, people


def setup_video_course(author, uid, approver=None):
    raw = draft(video=True)
    raw["chapters"][0]["assessments"] = [dict(id="q", prompt="表单作业", xp=0, **form_links())]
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


@pytest.mark.parametrize("ordinary_author,legacy", [(False, False), (True, True)])
def test_ignoring_old_binding_and_filling_in_form_name_preserves_study(people, ordinary_author, legacy):
    owner, ordinary, _, uid = people
    author = ordinary if ordinary_author else owner
    course = setup_video_course(author, uid, owner if ordinary_author else None)
    if legacy:
        # An older published edition may have only the deprecated binding and no material name.
        with SessionLocal.begin() as db:
            row = db.get(WorkspaceCourse, UUID(course["id"]))
            for key in ("draft", "live"):
                content = deepcopy(getattr(row, key))
                content["chapters"][0]["assessments"][0].update(feishuQuizSet="历史套题", linkTitles={})
                setattr(row, key, content)
    revised = deepcopy(course)
    revised["chapters"][0]["assessments"][0]["feishuQuizSet"] = "旧客户端提交的新绑定"
    updated = data(author.post(OPS,json=dict(action="saveCourse",course=revised,intent="publish")))["courses"][0]
    if ordinary_author:
        updated = data(owner.post(OPS,json=dict(action="reviewCourse",id=updated["id"],revision=updated["revision"],decision="approve")))["courses"][0]
    assert updated["learningRevision"] == course["learningRevision"]
    task = updated["chapters"][0]["assessments"][0]
    assert task.get("feishuQuizSet") != "旧客户端提交的新绑定"
    assert task["linkTitles"] == form_links()["linkTitles"]
    with SessionLocal() as db:
        state = db.get(CourseStudyRecord, (UUID(course["id"]), uid, updated["learningRevision"])).state
        assert state["watches"]["m1"]["completed"] is True
        assert state["chapters"]["ch"]["assessments"]["q"]["text"] == "旧作业"
        assert state["completionReview"] == {"legacy": True}


def publish_legacy_binding(course):
    # Exercise old stored editions directly. New API requests cannot create this kind of change.
    with SessionLocal.begin() as db:
        row = db.get(WorkspaceCourse, UUID(course["id"]))
        revised = deepcopy(row.live)
        revised["revision"] += 1
        revised["chapters"][0]["assessments"][0]["feishuQuizSet"] = "旧版绑定"
        publish_edition(row, revised, session=db)
        row.draft = revised
    return revised


def test_legacy_quiz_binding_preserves_video_answers_and_final_review(people):
    owner, _, _, uid = people
    course = setup_video_course(owner, uid)
    settings, oid = configure(uid)
    updated = publish_legacy_binding(course)
    assert updated["learningRevision"] == course["learningRevision"]
    with SessionLocal() as db:
        state = db.get(CourseStudyRecord,(UUID(course["id"]),uid,updated["learningRevision"])).state
        assert state["watches"]["m1"]["completed"] is True
        assert state["chapters"]["ch"]["assessments"]["q"]["text"] == "旧作业"
        assert state["completionReview"] == {"legacy": True}
    first = source(oid, result="不及格", rid="recFail1")
    assert sync(settings, first)["updated"] == 0
    [entry] = data(owner.get(FINAL))["entries"]
    assert entry["courseId"] == updated["id"] and entry["status"] == "approved"
    assert not series_awards(updated["id"],uid)


@pytest.mark.parametrize("change", ["video", "question"])
def test_actual_content_change_keeps_learning_and_final_review(people, change):
    owner, _, _, uid = people
    course = setup_video_course(owner, uid)
    revised = deepcopy(course)
    revised["chapters"][0]["assessments"][0].update(form_links("新套题"))
    if change == "video": revised["materials"][0]["url"] = "https://example.com/replaced-video"
    else: revised["chapters"][0]["assessments"][0]["prompt"] = "新作业要求"
    updated = data(owner.post(OPS,json=dict(action="saveCourse",course=revised,intent="publish")))["courses"][0]
    with SessionLocal() as db:
        state = db.get(CourseStudyRecord,(UUID(course["id"]),uid,updated["learningRevision"])).state
        assert state["watches"]["m1"]["completed"]
        if change == "video":
            assert state["watches"]["m1"]["session"] is None
        assert state["chapters"]["ch"]["assessments"]["q"]["status"] == "passed"
    assert data(owner.get(FINAL))["entries"][0]["status"] == "approved"


def test_quiz_binding_does_not_restore_reset_account_progress(people):
    owner, _, _, uid = people
    course = setup_video_course(owner, uid)
    with SessionLocal.begin() as db:
        row = db.get(WorkspaceCourse,UUID(course["id"]))
        plan = progress_plan(db,row.organization_id,uid,lock=True)
        current_owner = apply_progress_reset(db,row.organization_id,uid,plan)
    updated = publish_legacy_binding(course)
    assert updated["learningRevision"] == course["learningRevision"]
    with SessionLocal() as db:
        assert db.get(CourseStudyRecord,(UUID(course["id"]),current_owner,updated["learningRevision"])) is None
        if current_owner != uid:
            archived = db.get(CourseStudyRecord, (UUID(course["id"]), uid, course["learningRevision"]))
            assert archived.state["completionReview"] == {"legacy": True}


def test_repeated_publication_keeps_one_record_and_does_not_scale_watch_twice(people):
    owner, _, _, uid = people
    course = setup_video_course(owner, uid)
    for duration in (120, 120, 90):
        course["materials"][0]["durationSeconds"] = duration
        course = data(owner.post(OPS, json=dict(action="saveCourse", intent="publish", course=course)))["courses"][0]
        with SessionLocal() as db:
            record = db.scalars(select(CourseStudyRecord).filter_by(course_id=UUID(course["id"]), user_id=uid)).one()
            assert record.revision == course["learningRevision"]
            assert record.state["completionReview"] == {"legacy": True}
            assert record.state["chapters"]["ch"]["assessments"]["q"]["text"] == "旧作业"
            watch = record.state["watches"]["m1"]
            assert watch["completed"] and watch["durationSeconds"] == watch["watchedSeconds"] == duration
            assert watch["session"] is None and watch["studySeconds"] == 100


def test_adding_required_seconds_preserves_already_completed_and_pending_review_learners(people):
    from journey_api.models import Role, User
    from test_course_workspace import ME, identity

    owner, _, approved_client, approved_uid = people
    with SessionLocal() as db:
        org = db.get(User, approved_uid).organization_id
    pending_client, pending_uid = identity(org, Role.LEARNER, "已学完待终审学员")
    fresh_client, fresh_uid = identity(org, Role.LEARNER, "新开始学习学员")

    raw = draft(title="要求时长不回退已完成学员")
    raw["chapters"][0]["assessments"] = []
    course = data(owner.post(OPS, json=dict(action="saveCourse", course=raw, intent="publish")))["courses"][0]
    rev = course["learningRevision"]

    # Both approved_client and pending_client complete the course BEFORE requiredSeconds is configured
    data(approved_client.post(ME, json=dict(command="readMaterial", id=course["id"], revision=rev, materialId="m1")))
    data(pending_client.post(ME, json=dict(command="readMaterial", id=course["id"], revision=rev, materialId="m1")))

    entries = {e["learnerId"]: e for e in data(owner.get(FINAL))["entries"] if e["courseId"] == course["id"]}
    assert str(approved_uid) in entries and str(pending_uid) in entries
    data(owner.post(FINAL, json={k: entries[str(approved_uid)][k] for k in ("courseId", "learnerId", "revision", "reviewKey")}))

    # Now admin configures requiredSeconds = 1800 (30 minutes) on the live course and republishes
    revised = deepcopy(course)
    revised["chapters"][0]["requiredSeconds"] = 1800
    snap = data(owner.post(OPS, json=dict(action="saveCourse", course=revised, intent="publish")))
    updated = next(c for c in snap["courses"] if c["id"] == course["id"])

    # learningRevision MUST NOT bump so no historical study records are orphaned
    assert updated["learningRevision"] == rev
    assert updated["chapters"][0]["requiredSeconds"] == 1800

    # 1. Approved learner stays 100% completed in learner view and admin roster
    approved_view = next(c for c in data(approved_client.get(ME))["courses"] if c["id"] == course["id"])
    assert approved_view["completed"] is True and approved_view["progress"] == 100
    assert approved_view["completedChapters"] == 1
    assert approved_view["chapterProgress"]["ch"]["durationSatisfied"] is True

    # 2. Pending-review learner stays 99% pending_review and remains in super-admin completion review queue
    pending_view = next(c for c in data(pending_client.get(ME))["courses"] if c["id"] == course["id"])
    assert pending_view["completionStatus"] == "pending" and pending_view["progress"] == 99
    assert pending_view["completedChapters"] == 1
    pending_entries = {e["learnerId"]: e for e in data(owner.get(FINAL))["entries"] if e["courseId"] == course["id"]}
    assert pending_entries[str(pending_uid)]["status"] == "pending"

    # 3. Admin learnerRosterDetails preserves completed & pending_review stages
    roster_by_id = {p["id"]: p for p in snap["learnerRosterDetails"]}
    approved_item = next(i for i in roster_by_id[str(approved_uid)]["items"] if i["courseId"] == course["id"])
    pending_item = next(i for i in roster_by_id[str(pending_uid)]["items"] if i["courseId"] == course["id"])
    assert approved_item["studyStage"] == "completed" and approved_item["percent"] == 100
    assert pending_item["studyStage"] == "pending_review" and pending_item["percent"] == 99

    # 4. New learner opening material AFTER requiredSeconds=1800 is NOT completed until studying 1800s
    data(fresh_client.post(ME, json=dict(command="readMaterial", id=course["id"], revision=rev, materialId="m1")))
    fresh_view = next(c for c in data(fresh_client.get(ME))["courses"] if c["id"] == course["id"])
    assert fresh_view["completed"] is False and fresh_view["completedChapters"] == 0
    assert fresh_view["progress"] == 0
    assert str(fresh_uid) not in {e["learnerId"] for e in data(owner.get(FINAL))["entries"] if e["courseId"] == course["id"]}
