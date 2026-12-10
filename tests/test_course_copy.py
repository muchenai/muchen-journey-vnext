"""Copy an Academy workspace edition through the same authenticated routes as the UI."""
import base64
import uuid
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from copy import deepcopy
from journey_api.course_workspace_models import CourseStudyAward, CourseStudyRecord
from journey_api.db import SessionLocal
from journey_api.models import Organization, Role, User, UserStatus
from test_academy_homework import LEARNER, STAFF, work_for
from test_course_workspace import ME, OPS, data, draft, identity, people, restore_legacy_question_settings


def by_id(rows, uid):
    return next(row for row in rows if row["id"] == uid)


def upload(client, purpose, name, content):
    path = "/api/v1/review-admin/content-assets"
    asset = data(client.post(path, json={"name": name, "purpose": purpose, "size": len(content)}))["id"]
    data(client.put(f"{path}/{asset}/chunks/0", content=content))
    data(client.post(f"{path}/{asset}/complete"))
    return asset


def duplicate_command(course):
    return dict(action="duplicateCourse", creationId=str(uuid.uuid4()), id=course["id"], revision=course["revision"])


def test_duplicate_visible_course_splits_ownership_learning_and_assignments_and_keeps_uploads(people):
    owner, teacher, learner, learner_id = people
    guide = upload(owner, "course", "讲义.txt", b"course text")
    image_bytes = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+iRZkAAAAASUVORK5CYII=")
    cover = upload(owner, "course", "封面.png", image_bytes)
    handout = upload(owner, "coursework", "模板.drawio", b"template")
    raw = draft(title="原始课程", reviewer=owner)
    raw.update(cover={"assetId": cover}, materials=[{"assetId":guide, "id":"m1", "title":"阅读讲义"}], rewardXp=32)
    raw["chapters"][0]["assessments"][0].update(files=[{"id":handout}], links=["https://example.test/task"])
    original, = data(owner.post(OPS, json=dict(action="saveCourse", course=raw, intent="publish")))["courses"]
    restore_legacy_question_settings(original["id"], raw)
    original, = data(owner.get(OPS))["courses"]
    cmd = dict(id=original["id"], revision=original["learningRevision"], chapterId="ch")
    data(learner.post(ME, json=dict(cmd, command="readMaterial", materialId="m1")))
    data(learner.post(ME, json=dict(cmd, command="assessment", assessmentId="homework", text="我的回答")))
    work = work_for(original)
    data(owner.post(STAFF, json=dict(action="save", intent="publish", work=work)))
    submitted, = data(owner.get(STAFF))["chapterReviews"]
    approve = dict(courseId=original["id"], courseRevision=original["learningRevision"], chapterId="ch",
                   learnerId=str(learner_id), assessmentId="homework", submissionId=submitted["submission"]["id"])
    reviewed, = data(owner.post(STAFF, json=dict(approve, action="gradeChapter", decision="pass",
                                                revision=submitted["submission"]["revision"])))["chapterReviews"]
    # Preserve a real legacy award shape; the removed per-task award action cannot create one now.
    with SessionLocal.begin() as db:
        record = db.get(CourseStudyRecord, (uuid.UUID(original["id"]), learner_id, original["learningRevision"]))
        state = deepcopy(record.state)
        state["chapters"]["ch"]["assessments"]["homework"]["awardedXp"] = 3
        record.state = state
        db.add(CourseStudyAward(organization_id=db.get(User,learner_id).organization_id, user_id=learner_id,
            course_id=uuid.UUID(original["id"]), scope="academy", title="历史作业", award_key="ch/homework", xp=3))

    changed = dict(original, title="仅作者可见的修改")
    edited, = data(owner.post(OPS, json=dict(action="saveCourse", course=changed, intent="draft")))["courses"]
    assert edited["revision"] > original["revision"]
    assert teacher.post(OPS, json=duplicate_command(edited)).status_code == 409
    command = duplicate_command(original)
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = [pool.submit(teacher.post, OPS, json=command) for _ in range(2)]
    first, second = [data(reply.result()) for reply in replies]
    uid = first["duplicatedCourseId"]
    assert uid == second["duplicatedCourseId"] and uid != original["id"]
    assert len(second["courses"]) == 2
    copy = by_id(first["courses"], uid)
    assert copy["title"] == "原始课程（副本）" and copy["author"]["id"] == first["actorId"]
    assert copy["status"] == "draft" and copy["revision"] == 1 and copy["liveRevision"] is None
    for field in ("materials","cover","rewardXp","minutes","tags","summary"):
        assert copy[field] == original[field]
    original_task, = original["chapters"][0]["assessments"]
    copied_task, = copy["chapters"][0]["assessments"]
    assert copied_task == {**{k:v for k,v in original_task.items() if k not in ("reviewerId","reviewerName","feishuQuizSet")}, "xp":0}
    assert "learningRevision" not in copy and {r["id"] for r in data(learner.get(ME))["courses"]} == {original["id"]}
    assert len(data(learner.get(LEARNER))["works"]) == 1

    pending = by_id(data(teacher.post(OPS, json=dict(action="saveCourse", course=dict(copy, title="我的课程"),
                                                     intent="publish")))["courses"], uid)
    assert pending["status"] == "pending"
    live = by_id(data(owner.post(OPS, json=dict(action="reviewCourse", decision="approve", id=uid,
                                                revision=pending["revision"])))["courses"], uid)
    learner_courses = data(learner.get(ME))["courses"]
    assert by_id(learner_courses, original["id"])["chapterProgress"]["ch"]["assessments"]["homework"]["awardedXp"] == 3
    untouched = by_id(learner_courses, uid)
    assert untouched["progress"] == 0 and untouched["openedMaterialIds"] == [] and untouched["chapterHomeworkIds"] == []
    assert not untouched["chapterProgress"]["ch"].get("assessments")
    with SessionLocal() as db:
        assert list(db.scalars(select(CourseStudyAward.course_id).where(CourseStudyAward.user_id == learner_id))) == [uuid.UUID(original["id"])]
    data(owner.post(OPS, json=dict(action="deleteCourse", id=original["id"], revision=edited["revision"])))
    for asset, content in ((cover, image_bytes), (guide, b"course text"), (handout, b"template")):
        assert learner.get(f"/api/v1/me/course-assets/{asset}").content == content
    data(teacher.post(OPS, json=dict(action="deleteCourse", id=uid, revision=live["revision"])))
    assert learner.get(f"/api/v1/me/course-assets/{handout}").status_code == 404


def test_copy_private_draft_access_scope_revision_and_inactive_reviewer(people):
    owner, teacher, learner, learner_id = people
    raw = draft(title="课" * 150, reviewer=teacher)
    private, = data(owner.post(OPS, json=dict(action="saveCourse", intent="draft", course=raw)))["courses"]
    restore_legacy_question_settings(private["id"], raw)
    cmd = duplicate_command(private)
    assert teacher.post(OPS, json=cmd).status_code == 404
    assert learner.post(OPS, json=cmd).status_code in (401,403)
    assert owner.post(OPS, params={"camp":"village"}, json=cmd).status_code == 422
    assert owner.post(OPS, json=dict(cmd, revision=0)).status_code == 409
    other_org = uuid.uuid4()
    with SessionLocal.begin() as db:
        db.add(Organization(id=other_org, name="另一机构"))
        db.get(User, uuid.UUID(raw["chapters"][0]["assessments"][0]["reviewerId"])).status = UserStatus.DISABLED
    outsider, _ = identity(other_org, Role.REVIEWER, "公司管理员", "super_admin")
    assert outsider.post(OPS, json=cmd).status_code == 404
    response = data(owner.post(OPS, json=cmd))
    copy = by_id(response["courses"], response["duplicatedCourseId"])
    assert copy["title"] == "课"*146 + "（副本）"
    task, = copy["chapters"][0]["assessments"]
    assert "reviewerId" not in task and "reviewerName" not in task
    assert by_id(data(owner.post(OPS, json=dict(action="saveCourse", intent="publish",
                                                course=copy)))["courses"],copy["id"])["status"] == "published"
    assert owner.post(OPS, json=dict(cmd, id=copy["id"])).status_code == 409


def test_copy_unpublished_multichapter_video_course_keeps_question_relationships(people):
    owner, teacher, learner, _ = people
    owner_id = data(owner.get(OPS))["actorId"]
    teacher_id = data(teacher.get(OPS))["actorId"]
    raw = draft(video=True)
    raw["materials"].append(dict(id="m2", kind="document", title="补充材料", url="https://example.test/guide"))
    tasks = [dict(id="a", materialId="m1", type="reflection", prompt="写心得", xp=6, reviewerId=owner_id),
             dict(id="b", materialId="m1", type="assignment", prompt="写报告", xp=12, reviewerId=teacher_id)]
    raw["chapters"][0]["assessments"] = tasks
    raw["chapters"].append(dict(id="ch2", title="活动", sections=[dict(id="s2", title="阅读", materialIds=["m2"])],
                                assessments=[dict(id="practice", prompt="画图", xp=4, reviewerId=teacher_id)]))
    live, = data(owner.post(OPS, json=dict(action="saveCourse", course=raw, intent="publish")))["courses"]
    restore_legacy_question_settings(live["id"], raw)
    # The new editor may omit every retired setting when it posts an existing course.
    for ch in live["chapters"]:
        for question in ch["assessments"]:
            for field in ("xp", "reviewerId", "reviewerName", "materialId"):
                question.pop(field, None)
    preserved, = data(owner.post(OPS, json=dict(action="saveCourse", course=live, intent="publish")))["courses"]
    assert preserved["learningRevision"] == live["learningRevision"]
    assert preserved["chapters"][0]["assessments"][1]["reviewerId"] == teacher_id
    assert preserved["chapters"][0]["assessments"][1]["xp"] == 0
    live = preserved
    original, = data(owner.post(OPS, json=dict(action="unpublish", id=live["id"], revision=live["revision"])))["courses"]
    response = data(owner.post(OPS, json=duplicate_command(original)))
    copy = by_id(response["courses"], response["duplicatedCourseId"])
    assert [ch["sections"] for ch in copy["chapters"]] == [ch["sections"] for ch in original["chapters"]]
    assert [{k:v for k,v in t.items() if k in ("id","prompt","type")} for t in copy["chapters"][0]["assessments"]] == [
        {k:v for k,v in t.items() if k in ("id","prompt","type")} for t in tasks]
    assert all(not {"materialId", "reviewerId", "reviewerName"}.intersection(t) and t["xp"] == 0
               for ch in copy["chapters"] for t in ch["assessments"])
    assert original["chapters"][0]["assessments"][0]["materialId"] == "m1"
    copy["chapters"][0]["assessments"][0]["prompt"] = "仅修改副本"
    copy = by_id(data(owner.post(OPS, json=dict(action="saveCourse", course=copy, intent="publish")))["courses"], copy["id"])
    assert copy["learningRevision"] == copy["revision"]
    data(owner.post(OPS, json=dict(action="deleteCourse", id=copy["id"], revision=copy["revision"])))
    source, = data(owner.get(OPS))["courses"]
    assert source["status"] == "unpublished" and source["chapters"][0]["assessments"][0]["prompt"] == "写心得"
    data(owner.post(OPS, json=dict(action="saveCourse", course=source, intent="publish")))
    original_again, = data(learner.get(ME))["courses"]
    assert original_again["id"] == original["id"] and original_again["revision"] == live["learningRevision"]
