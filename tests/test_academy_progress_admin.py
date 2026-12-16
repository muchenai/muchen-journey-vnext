"""Exercise stage reporting and manual decisions through real staff and learner endpoints."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from journey_api.academy_homework_models import AcademyHomeworkNotification, AcademyHomeworkSubmission
from journey_api.academy_routes import now
from journey_api.course_workspace_models import CourseStudyRecord
from journey_api.db import SessionLocal
from journey_api.models import AuditEntry, Organization, Role, User
from test_academy_homework import STAFF, LEARNER, work_for
from test_academy_results import configure, form_links, source, sync
from test_account_reset_runtime import production_reset_role
from test_course_completion_reviews import FINAL, approval_payload, publish_course, series_awards
from test_course_workspace import ME, OPS, approve_completion, data, draft, graduation_link, identity, people


def detail_request(course, uid, legacy=False):
    return dict(action="progressDetail", courseId=course["id"], courseRevision=course["revision"],
                learnerId=str(uid), legacy=legacy)


def detail(owner, course, uid, legacy=False):
    return data(owner.post(OPS, json=detail_request(course, uid, legacy)))


def command(view, changes):
    return {k: view[k] for k in ("courseId", "courseRevision", "learnerId", "versionKey", "legacy")} | dict(
        action="adjustProgress", changes=changes, requestId=str(uuid4()), reason="核对旧班次已通过的学习记录")


def adjust(owner, course, uid, changes, legacy=False):
    return data(owner.post(OPS, json=command(detail(owner, course, uid, legacy), changes)))


def report(owner, uid, course):
    return next(r for r in data(owner.get(OPS))["progress"]
                if r["learnerId"] == str(uid) and r["courseId"] == course["id"])


def read(student, course, mid):
    return data(student.post(ME, json=dict(command="readMaterial", id=course["id"],
                revision=course["learningRevision"], materialId=mid)))


def reset(owner, uid, sections):
    path = f"/api/v1/review-admin/account-reset/accounts/{uid}"
    preview = data(owner.get(path + "/preview"))
    assert data(owner.post(path + "/reset", headers={"Idempotency-Key": str(uuid4())},
        json=dict(confirmedAccountId=str(uid), previewToken=preview["previewToken"], sections=sections)))["reset"]


def test_stage_follows_live_syllabus_and_personal_assignments(people):
    owner, _, student, uid = people
    course = publish_course(owner, tasks=[dict(id="q", prompt="完成练习"), dict(id="exam", **form_links())])
    [first, second, q, exam] = detail(owner, course, uid)["steps"]
    assert [s["label"] for s in (first, second, q, exam)] == ["课程任务 1", "课程任务 2", "课后作业 1", "课后作业 2"]
    assert exam["name"] == "测试套题"
    assert report(owner, uid, course)["stage"]["key"] == "material:m1"
    read(student, course, "m1")
    assert report(owner, uid, course)["stage"]["label"] == "待学习课程任务 2"
    read(student, course, "m2")
    assert report(owner, uid, course)["stage"]["label"] == "待完成课后作业 1"
    data(student.post(ME, json=dict(command="assessment", id=course["id"], revision=course["learningRevision"],
                                    chapterId="ch", assessmentId="q", text="提交的作业")))
    assert report(owner, uid, course)["stage"]["label"] == "课后作业 1 待审核"
    adjust(owner, course, uid, {"assessment:ch:q": "passed"})
    assert report(owner, uid, course)["stage"]["label"] == "待完成课后作业 2"
    settings, login = configure(uid)
    assert sync(settings, source(login, result="不及格"))["updated"] == 1
    assert "未及格" in report(owner, uid, course)["stage"]["label"]
    adjust(owner, course, uid, {"assessment:ch:exam": "passed"})
    assert report(owner, uid, course)["stage"]["label"] == "等待课程完成审核"
    [view] = data(student.get(ME))["courses"]
    assert view["completionStatus"] == "pending" and view["progress"] == 99
    assert not series_awards(course["id"], uid)
    [pending] = data(owner.get(FINAL))["entries"]
    assert pending["status"] == "pending"
    data(owner.post(FINAL, json=approval_payload(pending)))
    assert data(student.get(ME))["courses"][0]["completed"]
    assert series_awards(course["id"], uid) == [30]


def test_manual_completion_reopen_and_recomplete_are_atomic_and_idempotent(people, production_reset_role):
    owner, ordinary, student, uid = people
    course = publish_course(owner, tasks=[dict(id="q", prompt="未做的作业")])
    first = command(detail(owner, course, uid), {"course": "completed"})
    saved = data(owner.post(OPS, json=first))
    assert saved["awardedXp"] == 30
    assert data(owner.post(OPS, json=first))["idempotency_replay"]
    assert owner.post(OPS, json={**first, "reason": "不同内容"}).status_code == 409
    assert report(owner, uid, course)["studyStatus"] == "completed"
    [view] = data(student.get(ME))["courses"]
    assert view["completed"] and view["progress"] == 100 and view["completionStatus"] == "approved"
    assert view["openedMaterialIds"] == [] and not view["chapterProgress"]["ch"]["assessments"]
    [receipt] = data(owner.get(FINAL))["entries"]
    assert receipt["status"] == "approved" and receipt["awardedXp"] == 30
    assert receipt["manual"] and receipt["completedMaterialCount"] == receipt["passedAssignmentCount"] == 0
    assert data(ordinary.get(OPS))["progress"] == []  # Not this course's author.
    assert report(owner, uid, course)["stage"]["label"] == "课程已完成"
    adjust(owner, course, uid, {"course": "learning"})
    assert not data(owner.get(FINAL))["entries"]
    assert owner.post(FINAL, json=approval_payload(receipt)).status_code == 409
    [view] = data(student.get(ME))["courses"]
    assert view["studyStatus"] == "learning" and not view["completed"]
    assert data(student.get(ME))["academyXp"] == 30
    assert adjust(owner, course, uid, {"course": "completed"})["awardedXp"] == 0
    assert data(owner.get(FINAL))["entries"][0]["awardedXp"] == 30
    history = detail(owner, course, uid)["history"]
    assert len(history) == 3 and history[0]["actor"] and history[0]["reason"] == first["reason"]
    assert history[0]["changes"][0]["before"] == "learning"
    assert history[0]["changes"][0]["after"] == "completed"
    with SessionLocal() as db:
        notices = db.scalars(select(AcademyHomeworkNotification).where(
            AcademyHomeworkNotification.learner_id == uid, AcademyHomeworkNotification.event_type == "COURSE_XP")).all()
        assert len(notices) == 1 and notices[0].details["awardedXp"] == 30
        record = db.get(CourseStudyRecord, (UUID(course["id"]), uid, course["learningRevision"]))
        assert not record.state["chapters"] and not record.state["opened"] and not record.state["updatedAt"]
    adjust(owner, course, uid, {"course": "auto"})
    assert data(student.get(ME))["courses"][0]["studyStatus"] == "not_started"
    assert series_awards(course["id"], uid) == [30]


def test_history_for_combined_restore_matches_course_after_all_changes(people):
    owner, _, student, uid = people
    course = publish_course(owner)
    adjust(owner, course, uid, {"course": "learning", "material:m1": "completed"})
    adjust(owner, course, uid, {"course": "auto", "material:m1": "auto"})
    info = detail(owner, course, uid)
    restored = next(c for c in info["history"][0]["changes"] if c["key"] == "course")
    assert restored["after"] == info["status"] == "not_started"
    assert data(student.get(ME))["courses"][0]["studyStatus"] == "not_started"


def test_manual_results_survive_sync_and_republish_and_can_return_to_actual_grades(people):
    owner, _, student, uid = people
    settings, login = configure(uid)
    course = publish_course(owner, tasks=[dict(id="test", prompt="试题", **form_links())])
    key = "assessment:ch:test"
    actual = source(login, result="不及格", rid="recReal")
    assert sync(settings, actual)["updated"] == 1
    adjust(owner, course, uid, {key: "passed", "material:m1": "completed"})
    assert sync(settings, actual)["updated"] == 0
    changed = deepcopy(course)
    changed["materials"][0]["url"] = "https://example.test/new"
    changed["chapters"][0]["assessments"][0]["prompt"] = "修订要求"
    [updated] = data(owner.post(OPS, json=dict(action="saveCourse", intent="publish", course=changed)))["courses"]
    feedback = f"/api/v1/me/academy-results/{course['id']}"
    [row] = data(student.get(feedback))["rows"]
    assert row["manualStatus"] == "passed" and row["submission"]["feishuResult"]["result"] == "不及格"
    [view] = data(student.get(ME))["courses"]
    assert view["progress"] == 66 and view["openedMaterialIds"] == ["m1"]
    assert view["chapterProgress"]["ch"]["assessmentOverrides"]["test"] == "passed"
    [item] = data(owner.get(OPS))["learnerRosterDetails"][0]["items"]
    assert item["gradeStatus"] == "passed" and item["originalResultLabel"] == "不及格" and item["attemptCount"] == 1
    adjust(owner, updated, uid, {key: "auto", "material:m1": "auto"})
    [view] = data(student.get(ME))["courses"]
    assert not view["openedMaterialIds"] and view["progress"] == 0
    [after] = data(student.get(feedback))["rows"]
    assert not after.get("manualStatus") and after["submission"] == row["submission"]


def test_personal_assignment_and_no_cross_learner_credit(people):
    owner, _, student, uid = people
    course = publish_course(owner)
    settings, _ = configure(uid)
    peer, peer_id = identity(settings.feishu_learner_organization_id, Role.LEARNER, "学员")
    work = work_for(course, scope="selected", learnerIds=[str(uid)])
    data(owner.post(STAFF, json=dict(action="save", work=work, intent="publish")))
    key = "homework:" + work["id"]
    for mid in ("m1", "m2"):
        read(student, course, mid)
    assert report(owner, uid, course)["stage"]["key"] == key
    assert data(student.get(ME))["courses"][0]["completionStatus"] == "assignments"
    [delivered] = data(student.get(LEARNER))["works"]
    opened = dict(command="openAssignment", id=course["id"], workId=work["id"], workRevision=delivered["revision"])
    assert peer.post(ME, json=opened).status_code == 404
    assert student.post(ME, json={**opened, "workRevision": -1}).status_code == 409
    assert data(student.post(ME, json=opened))["recorded"]
    assert report(owner, uid, course)["stage"]["label"] == "正在做课后作业 1"
    assert owner.post(OPS, json=command(detail(owner, course, peer_id), {key: "passed"})).status_code == 422
    adjust(owner, course, uid, {key: "passed"})
    assert data(student.get(ME))["courses"][0]["completionStatus"] == "pending"
    [inbox] = data(student.get(LEARNER))["works"]
    assert inbox["manualStatus"] == "passed" and inbox["submission"] is None
    assert not data(peer.get(LEARNER))["works"]
    with SessionLocal() as db:
        assert not db.get(AcademyHomeworkSubmission, (UUID(work["id"]), uid))
    approve_completion(owner, course["id"], uid)
    assert data(student.get(ME))["academyXp"] == 30 and data(peer.get(ME))["academyXp"] == 0


def test_permissions_versions_reason_and_mixed_invalid_targets(people):
    owner, ordinary, student, uid = people
    course = publish_course(owner)
    request = detail_request(course, uid)
    payload = command(detail(owner, course, uid), {"course": "completed"})
    for client in [ordinary, student]:
        for action in (request, payload):
            assert client.post(OPS, json=action).status_code == 403
    assert owner.post(OPS + "?camp=village", json=payload).status_code == 422
    for changes in ({"course": "approved"}, {"course": "completed", "material:missing": "completed"},
                    {"material:m1": "passed"}, {"course": None}, {"course": []}, {}, []):
        assert owner.post(OPS, json={**payload, "changes": changes}).status_code == 422
    for reason in ("  ", "x" * 301, None):
        assert owner.post(OPS, json={**payload, "reason": reason}).status_code == 422
    with SessionLocal.begin() as db:
        org = uuid4()
        db.add(Organization(id=org, name="其他测试组织"))
    outsider, _ = identity(org, Role.REVIEWER, "外部管理员", "super_admin")
    _, foreign = identity(org, Role.LEARNER, "外部学员")
    assert outsider.post(OPS, json=payload).status_code == 404
    assert owner.post(OPS, json={**payload, "learnerId": str(foreign)}).status_code == 404
    assert not detail(owner, course, uid)["history"] and not series_awards(course["id"], uid)
    read(student, course, "m1")
    assert owner.post(OPS, json=payload).status_code == 409
    stale = command(detail(owner, course, uid), {"course": "completed"})
    adjust(owner, course, uid, {"course": "learning"})
    assert owner.post(OPS, json=stale).status_code == 409
    assert not series_awards(course["id"], uid)


def test_legacy_course_status_without_inventing_xp_or_changing_study_evidence(people):
    owner, _, student, uid = people
    course = data(owner.post("/api/v1/ops/academy/courses", json=dict(type="link", title="旧版学习链接",
                    summary="单项课程", minutes=15, url="https://example.test/legacy", tags=[])))
    path = f"/api/v1/me/academy/courses/{course['id']}"
    assert adjust(owner, course, uid, {"course": "completed"}, True)["awardedXp"] == 0
    assert data(student.get(path))["completed"] and report(owner, uid, course)["percent"] == 100
    adjust(owner, course, uid, {"course": "learning"}, True)
    view = data(student.post(path + "/progress", json=dict(seconds=30, duration=30, completed=True)))
    assert view["seconds"] == 30 and view["studyStatus"] == "learning" and not view["completed"]
    adjust(owner, course, uid, {"course": "auto"}, True)
    assert data(student.get(path))["completed"] and data(student.get(path))["seconds"] == 30
    adjust(owner, course, uid, {"course": "not_started"}, True)
    assert report(owner, uid, course)["studyStatus"] == "not_started"
    assert data(student.get("/api/v1/me/academy"))["courses"][0]["progress"] == 0
    reset(owner, uid, ["courses"])
    assert not data(student.get(path))["completed"]
    assert data(student.post(path + "/progress", json=dict(seconds=30, duration=30, completed=True)))["completed"]


def test_in_progress_video_remains_real_and_administrator_decision_is_reversible(people, monkeypatch):
    owner, teacher, student, uid = people
    raw = draft(video=True)
    raw["materials"][0]["taskTitle"] = "构造案例视频"
    raw["chapters"][0]["requiredSeconds"] = 1800
    [pending] = data(teacher.post(OPS, json=dict(action="saveCourse", intent="publish", course=raw)))["courses"]
    [course] = data(owner.post(OPS, json=dict(action="reviewCourse", id=pending["id"],
        revision=pending["revision"], decision="approve")))["courses"]
    stamp = now()
    monkeypatch.setattr("journey_api.course_watch.now", lambda: stamp)
    path = f"{ME}/{course['id']}/watch/m1?revision={course['learningRevision']}"
    session = data(student.post(path, json=dict(action="start", position=0, duration=100)))
    stamp += timedelta(seconds=10)
    data(student.post(path, json=dict(action="pause", sessionId=session["sessionId"], position=10)))
    stage = report(teacher, uid, course)["stage"]
    assert stage["label"] == "正在学习课程任务 1" and stage["detail"] == "构造案例视频"
    assert teacher.post(OPS, json=detail_request(course, uid)).status_code == 403
    adjust(owner, course, uid, {"material:m1": "completed"})
    assert "时长" in report(owner, uid, course)["stage"]["label"]
    adjust(owner, course, uid, {"duration:ch": "completed"})
    [view] = data(student.get(ME))["courses"]
    assert view["completedVideoIds"] == ["m1"] and view["studySeconds"] == 10
    assert view["chapterProgress"]["ch"]["durationSatisfied"]
    assert not data(student.get(path))["completed"]
    assert data(student.get(path))["watchedSeconds"] == 10
    assert "课后作业" in report(owner, uid, course)["stage"]["label"]
    adjust(owner, course, uid, {"material:m1": "not_started", "duration:ch": "auto"})
    [view] = data(student.get(ME))["courses"]
    assert view["progress"] == 0 and not view["completedVideoIds"]
    adjust(owner, course, uid, {"material:m1": "auto"})
    [view] = data(student.get(ME))["courses"]
    assert view["progress"] == 5 and view["studySeconds"] == 10
    assert not view["chapterProgress"]["ch"].get("durationSatisfied")
    adjust(owner, course, uid, {"course": "completed"})
    adjust(owner, course, uid, {"course": "auto"})
    [view] = data(student.get(ME))["courses"]
    assert not view["chapterProgress"]["ch"].get("durationSatisfied")
    assert not view["completed"] and view["studySeconds"] == 10
    assert series_awards(course["id"], uid) == [course["rewardXp"]]


def test_assignment_open_is_not_a_grade_and_last_opened_takes_priority(people):
    owner, _, student, uid = people
    course = publish_course(owner, tasks=[dict(id="a", prompt="第一题"), dict(id="q", **form_links())])
    for mid in ("m1", "m2"):
        read(student, course, mid)
    event = dict(command="openAssignment", id=course["id"], revision=course["learningRevision"],
                 chapterId="ch", assessmentId="q")
    assert student.post(ME, json={**event, "assessmentId": "wrong"}).status_code == 422
    assert student.post(ME, json={**event, "revision": 1000}).status_code == 409
    assert student.post(ME + "?camp=village", json=event).status_code == 422
    assert data(student.post(ME, json=event))["recorded"]
    assert report(owner, uid, course)["stage"]["label"] == "正在做课后作业 2"
    [view] = data(student.get(ME))["courses"]
    assert view["progress"] == 50 and not view["chapterProgress"]["ch"]["assessments"]
    settings, login = configure(uid)
    assert sync(settings, source(login, result="不及格"))["updated"] == 1
    assert report(owner, uid, course)["stage"]["label"] == "待完成课后作业 1"
    assert data(student.post(ME, json=event))["recorded"]
    assert report(owner, uid, course)["stage"]["label"] == "正在重做课后作业 2"
    adjust(owner, course, uid, {"assessment:ch:q": "passed"})
    assert report(owner, uid, course)["stage"]["label"] == "待完成课后作业 1"
    assert not series_awards(course["id"], uid)


def test_auto_review_after_manual_credit_reports_the_existing_award(people):
    owner, _, student, uid = people
    course = publish_course(owner)
    assert adjust(owner, course, uid, {"course": "completed"})["awardedXp"] == 30
    adjust(owner, course, uid, {"course": "auto"})
    for mid in ("m1", "m2"):
        read(student, course, mid)
    [pending] = data(owner.get(FINAL))["entries"]
    assert pending["status"] == "pending" and pending["alreadyPaid"] and pending["awardedXp"] == 30
    approve_completion(owner, course["id"], uid)
    [reviewed] = data(owner.get(FINAL))["entries"]
    assert reviewed["status"] == "approved" and not reviewed["manual"] and reviewed["awardedXp"] == 30
    assert series_awards(course["id"], uid) == [30]


def test_stale_or_concurrent_decisions_cannot_pay_twice_and_do_not_overwrite_real_approval(people):
    owner, _, student, uid = people
    course = publish_course(owner)
    read(student, course, "m1")
    read(student, course, "m2")
    [pending] = data(owner.get(FINAL))["entries"]
    adjust(owner, course, uid, {"course": "learning"})
    assert owner.post(FINAL, json=approval_payload(pending)).status_code == 409
    assert not series_awards(course["id"], uid)
    adjust(owner, course, uid, {"course": "auto"})
    approve_completion(owner, course["id"], uid)
    [approved] = data(owner.get(FINAL))["entries"]
    adjust(owner, course, uid, {"course": "learning"})
    [view] = data(student.get(ME))["courses"]
    assert not view["completed"] and view["progress"] == 99 and view["studyStatus"] == "learning"
    snapshot = detail(owner, course, uid)
    payloads = [command(snapshot, {"course": "completed"}) for _ in range(2)]
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda payload: owner.post(OPS, json=payload), payloads))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert series_awards(course["id"], uid) == [30]
    adjust(owner, course, uid, {"course": "auto"})
    [restored] = data(owner.get(FINAL))["entries"]
    assert restored["status"] == "approved" and restored["reviewedAt"] == approved["reviewedAt"]


def test_migrated_learner_uses_current_owner_and_reset_clears_manual_settings(people):
    owner, _, _, old_uid = people
    with SessionLocal() as db:
        org = db.get(User, old_uid).organization_id
    student, uid = identity(org, Role.LEARNER, "迁移后的账号")
    with SessionLocal.begin() as db:
        db.add(graduation_link(db.get(User, old_uid), uid))
    course = publish_course(owner)
    adjust(owner, course, uid, {"course": "completed", "material:m1": "completed"})
    [view] = data(student.get(ME))["courses"]
    assert view["completed"] and view["openedMaterialIds"] == ["m1"]
    assert series_awards(course["id"], old_uid) == [30] and not series_awards(course["id"], uid)
    stale = command(detail(owner, course, uid), {"course": "learning"})
    reset(owner, uid, ["courses"])
    assert owner.post(OPS, json=stale).status_code == 409
    [view] = data(student.get(ME))["courses"]
    assert view["studyStatus"] == "not_started" and not view["completed"] and not view["openedMaterialIds"]
    assert adjust(owner, course, uid, {"course": "completed"})["awardedXp"] == 0
    with SessionLocal() as db:
        audit = db.scalars(select(AuditEntry).where(AuditEntry.action == "academy.progress.adjust",
            AuditEntry.resource_id == UUID(course["id"]))).all()
        assert len(audit) == 2 and all(a.details["learnerId"] == str(uid) for a in audit)
