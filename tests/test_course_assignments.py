import base64
import uuid

import pytest
from sqlalchemy import select

from journey_api.models import Role, User
from journey_api.db import SessionLocal
from journey_api.course_workspace_models import CourseStudyAward
from test_course_workspace import OPS, ME, data, draft, identity, people, assign_reviewer, approve_completion, restore_legacy_question_settings

REVIEW = "/api/v1/ops/academy-homework"


def test_old_chapter_questions_keep_designated_reviewers_without_individual_xp_after_edit(people):
    supervisor, publisher, learner, learner_id = people
    with SessionLocal() as session:
        org = session.get(User, learner_id).organization_id
    reviewer, rid = identity(org, Role.REVIEWER, "审核老师", "admin")
    other, oid = identity(org, Role.REVIEWER, "审核老师", "admin")
    course = draft()
    tasks = course["chapters"][0]["assessments"] = [
        dict(id="one", prompt="练习一", xp=5), dict(id="two", prompt="练习二", xp=4, reviewerId=str(oid))]

    def publish(edition):
        return publisher.post(OPS, json=dict(action="saveCourse", intent="publish", course=edition))
    def approve(pending):
        return supervisor.post(OPS, json=dict(action="reviewCourse", decision="approve",
                                              id=pending["id"], revision=pending["revision"]))
    def queue(client):
        return data(client.get(REVIEW))["chapterReviews"]
    options = data(publisher.get(OPS))["reviewers"]
    assert {p["id"] for p in options if p["name"] == "审核老师"} == {str(rid), str(oid)}
    tasks[0].update(reviewerId=str(rid), reviewerName="审核老师")
    pending = data(publish(course))["courses"][0]
    restore_legacy_question_settings(pending["id"], course)
    live = data(approve(pending))["courses"][0]
    cmd = dict(id=live["id"], revision=live["learningRevision"], chapterId="ch")
    data(learner.post(ME, json=dict(cmd, command="readMaterial", materialId="m1")))
    for tid in ("one", "two"):
        data(learner.post(ME, json=dict(cmd, command="assessment", assessmentId=tid,
                                       files=[dict(name=f"{tid}.txt", data="YWJj")])))
    first, = queue(reviewer)
    second, = queue(other)
    assert (first["assessmentId"], second["assessmentId"]) == ("one", "two")
    assert not queue(publisher)
    assert len(queue(supervisor)) == 2
    download = OPS + "/course-answers/" + first["submission"]["files"][0]["id"]
    assert reviewer.get(download).content == b"abc"
    assert other.get(download).status_code == publisher.get(download).status_code == 404
    report = data(publisher.get(OPS + "/village-reflections", params=dict(
        camp="academy",courseId=live["id"],learnerId=str(learner_id))))
    assert not report["chapters"][0]["assessments"]
    grade = dict(action="gradeChapter", courseId=live["id"], courseRevision=live["learningRevision"],
                 learnerId=str(learner_id), chapterId="ch", assessmentId="one", decision="pass",
                 revision=first["submission"]["revision"], submissionId=first["submission"]["id"])
    assert other.post(REVIEW, json=grade).status_code == publisher.post(REVIEW, json=grade).status_code == 403
    approved, = data(reviewer.post(REVIEW, json=grade))["chapterReviews"]
    # A stale client cannot reassign a historical attempt or grant individual XP.
    live["chapters"][0]["assessments"][0]["reviewerId"] = str(oid)
    updated = data(approve(data(publish(live))["courses"][0]))["courses"][0]
    assert updated["learningRevision"] == live["learningRevision"]
    assert len(queue(reviewer)) == len(queue(other)) == 1
    assert reviewer.get(download).content == b"abc" and other.get(download).status_code == 404
    award = dict(grade, action="awardChapter", revision=approved["submission"]["revision"], approvedXp=3)
    assert other.post(REVIEW, json=award).status_code == 403
    assert reviewer.post(REVIEW, json=award).status_code == 409
    assert approved["submission"]["status"] == "passed"
    assert approved["submission"]["awardedXp"] == 0


def test_new_chapter_task_uses_course_author_and_only_course_completion_grants_xp(people):
    supervisor, publisher, learner, learner_id = people
    raw = draft()
    raw["chapters"][0]["assessments"] = [dict(id="homework", prompt="提交文字说明", xp=70, reviewerId=str(learner_id),
                                             materialId="obsolete-video")]
    pending = data(publisher.post(OPS, json=dict(action="saveCourse", intent="publish", course=raw)))["courses"][0]
    live, = data(supervisor.post(OPS, json=dict(action="reviewCourse", decision="approve",
                                                id=pending["id"], revision=pending["revision"])))["courses"]
    question, = live["chapters"][0]["assessments"]
    assert question["xp"] == 0 and not {"reviewerId", "materialId", "reviewerName"}.intersection(question)
    with SessionLocal() as session:
        org = session.get(User, learner_id).organization_id
    outsider, _ = identity(org, Role.REVIEWER, "同事", "admin")
    cmd = dict(id=live["id"], revision=live["learningRevision"], chapterId="ch")
    data(learner.post(ME, json=dict(cmd, command="readMaterial", materialId="m1")))
    data(learner.post(ME, json=dict(cmd, command="assessment", assessmentId="homework", text="历史题提交")))
    entry, = data(publisher.get(REVIEW))["chapterReviews"]
    assert not data(outsider.get(REVIEW))["chapterReviews"]
    assert entry["learnerId"] == str(learner_id) and entry["reviewerId"] is None
    answer = entry["submission"]
    grade = dict(action="gradeChapter", decision="pass", learnerId=str(learner_id), courseId=live["id"],
                 courseRevision=cmd["revision"], chapterId="ch",assessmentId="homework",
                 submissionId=answer["id"], revision=answer["revision"])
    assert outsider.post(REVIEW, json=grade).status_code == 403
    reviewed, = data(publisher.post(REVIEW, json=grade))["chapterReviews"]
    assert reviewed["submission"]["status"] == "passed" and reviewed["submission"]["awardedXp"] == 0
    assert data(learner.get(ME))["academyXp"] == 0
    approve_completion(supervisor,live["id"],learner_id)
    assert data(learner.get(ME))["academyXp"] == live["rewardXp"]


def test_chapter_grading_defers_xp_to_course_completion_and_reuses_returned_files(people):
    owner, unrelated_teacher, student, uid = people
    course = draft(reviewer=owner)
    course["rewardXp"] = 20
    live = data(owner.post(OPS, json={"action":"saveCourse", "course":course, "intent":"publish"}))["courses"][0]
    restore_legacy_question_settings(live["id"], course)
    command = {"id":live["id"], "revision":live["learningRevision"], "chapterId":"ch"}
    data(student.post(ME, json={**command, "command":"readMaterial", "materialId":"m1"}))
    send = {**command, "command":"assessment", "assessmentId":"homework"}
    def answer(payload):
        return data(student.post(ME, json={**send, **payload}))["chapterProgress"]["ch"]["assessments"]["homework"]
    def awards():
        with SessionLocal() as session:
            return dict(session.execute(select(CourseStudyAward.award_key, CourseStudyAward.xp).where(
                CourseStudyAward.course_id == uuid.UUID(live["id"]), CourseStudyAward.user_id == uid)).all())
    def review(sub, action, **changes):
        return {"action":action, "courseId":live["id"], "courseRevision":live["learningRevision"], "learnerId":str(uid),
                "chapterId":"ch", "assessmentId":"homework", "revision":sub["revision"], "submissionId":sub["id"], **changes}
    def current(response):
        return data(response)["chapterReviews"][0]["submission"]
    first = answer({"text":"第一版", "files":[{"name":"练习.txt","data":"YWJj"}, {"name":"初稿.txt","data":"MTIz"}]})
    assert first["status"] == "submitted" and first["awardedXp"] == 0 and not awards()
    assert data(unrelated_teacher.get(REVIEW))["chapterReviews"] == []
    assert unrelated_teacher.post(REVIEW, json=review(first, "gradeChapter", decision="pass")).status_code == 403
    assert owner.post(REVIEW, json=review(first, "awardChapter", approvedXp=3)).status_code == 409
    assert owner.post(REVIEW, json=review(first, "gradeChapter", decision="return")).status_code == 422
    returned = current(owner.post(REVIEW, json=review(first, "gradeChapter", decision="return", feedback="请补充步骤")))
    assert returned["status"] == "returned" and not awards()
    assert student.post(ME, json={**send,"text":"旧请求"}).status_code == 409
    assert student.post(ME, json={**send,"submissionRevision":returned["revision"],
        "files":[{"id":str(uuid.uuid4())}]}).status_code == 422
    updated = answer({"text":"补充后的步骤", "submissionRevision":returned["revision"], "files":[{"id":first["files"][0]["id"]}]})
    assert updated["files"] == first["files"][:1] and updated["id"] != first["id"]
    prior, = current(owner.get(REVIEW))["history"]
    assert prior["id"] == first["id"] and prior["status"] == "returned"
    assert prior["text"] == "第一版" and prior["feedback"] == "请补充步骤"
    assert prior["files"][1]["url"].startswith("/api/review-native/course-answers/")
    original_file = OPS + "/course-answers/" + prior["files"][1]["id"]
    assert owner.get(original_file).content == b"123"
    assert unrelated_teacher.get(original_file).status_code == 404
    assert owner.post(REVIEW, json=review(updated, "gradeChapter", decision="pass", submissionId=first["id"])).status_code == 409
    approved = current(owner.post(REVIEW, json=review(updated, "gradeChapter", decision="pass", feedback="内容完整")))
    assert approved["status"] == "passed" and not awards()
    assert current(owner.get(REVIEW))["files"][0]["url"].startswith("/api/review-native/course-answers/")
    assert not data(student.get(ME))["courses"][0]["completed"]
    for amount in (3, 6):
        assert owner.post(REVIEW, json=review(approved, "awardChapter", approvedXp=amount)).status_code == 409
    assert not awards()
    assert not data(student.get(ME))["courses"][0]["completed"]
    approve_completion(owner, live["id"], uid)
    assert data(student.get(ME))["courses"][0]["completed"]
    assert awards() == {"series-completion":20}


@pytest.mark.parametrize("camp", ["academy", "village"])
def test_two_assignments_files_links_xp_and_authorized_downloads(people, camp):
    owner, _, student, uid = people
    with SessionLocal() as session:
        org = session.get(User, uid).organization_id
    other, _ = identity(org, Role.LEARNER, "另一学员")
    other_staff, _ = identity(org, Role.REVIEWER, "其他课程发布人", "admin")
    course = draft()
    course["chapters"][0]["assessments"] = [
        {"id":"one","prompt":"上传你的作品","xp":17},
        {"id":"two","prompt":"提交文档链接","xp":11},
    ]
    assign_reviewer(course, owner)
    staff_path = OPS + "?camp=" + camp
    path = ME + "?camp=" + camp
    result = data(owner.post(staff_path, json={"action":"saveCourse","course":course,"intent":"publish"}))
    live = result["courses"][0]
    command = {"id": live["id"], "revision":live["learningRevision"], "chapterId":"ch"}
    data(student.post(path, json={**command,"command":"readMaterial","materialId":"m1"}))
    feedback = {**command, "command":"reflection", "text":"已完成全部作业。"}
    assert student.post(path, json=feedback).status_code in ((409,) if camp == "village" else (409, 422))
    payload = {**command,"command":"assessment","assessmentId":"one","files":[
        {"name":"作品.custom-format", "data":base64.b64encode(b"\x00\xffcompiled example").decode()}]}
    submitted = data(student.post(path, json=payload))["chapterProgress"]["ch"]["assessments"]["one"]
    assert submitted["awardedXp"] == (0 if camp == "academy" else 17)
    assert submitted["files"][0]["name"] == "作品.custom-format"
    assert data(student.post(path, json=payload))["chapterProgress"]["ch"]["assessments"]["one"] == submitted
    assert student.post(path, json=feedback).status_code in ((409,) if camp == "village" else (409, 422))
    link = "https://example.org/doc/assignment"
    all_work = data(student.post(path, json={**command,"command":"assessment","assessmentId":"two","links":[link]}))
    assert all_work["chapterProgress"]["ch"]["assessments"]["two"]["awardedXp"] == (0 if camp == "academy" else 11)
    file_id = submitted["files"][0]["id"]
    learner_download = "/api/v1/me/course-answers/" + file_id
    staff_download = OPS + "/course-answers/" + file_id
    for client, resource in [(student,learner_download),(owner,staff_download)]:
        response = client.get(resource)
        assert response.status_code == 200 and response.content == b"\x00\xffcompiled example"
        assert response.headers["content-type"] == "application/octet-stream"
        assert response.headers["content-disposition"].startswith("attachment;")
    assert other.get(learner_download).status_code == 404
    assert other_staff.get(staff_download).status_code == 404
    report = data(owner.get(OPS+"/village-reflections",params={"camp":camp,"courseId":live["id"],"learnerId":str(uid)}))
    answers = report["chapters"][0]["assessments"]
    assert answers[0]["submission"]["files"][0]["url"].endswith(file_id)
    assert answers[1]["submission"]["links"] == [link]
    if camp == "village":
        assert data(student.post(path,json=feedback))["chapterProgress"]["ch"]["reflection"]["text"] == feedback["text"]
    else:
        assert student.post(path, json=feedback).status_code in (409, 422)


def test_named_homework_links_persist_and_renaming_preserves_learning_revision(people):
    owner, _, student, _ = people
    url = "https://zx6w57w0j34.feishu.cn/share/base/form/shrcnrAB1lToaJdWJxnJMeSeQ2c"
    raw = draft(title="命名作业链接课程")
    raw["chapters"][0]["assessments"] = [dict(
        id="exam1", prompt="阅读材料后填写表单考试。", xp=0,
        links=[url], linkTitles={url: "初步认识AI表单考试"}, linkKinds={url: "form"},
    )]
    live = next(c for c in data(owner.post(OPS, json=dict(action="saveCourse", course=raw, intent="publish")))["courses"] if c["title"] == "命名作业链接课程")
    task, = live["chapters"][0]["assessments"]
    assert task["linkTitles"] == {url: "初步认识AI表单考试"}
    assert task["linkKinds"] == {url: "form"}
    learner_course = next(c for c in data(student.get(ME))["courses"] if c["id"] == live["id"])
    assert learner_course["chapters"][0]["assessments"][0]["linkTitles"] == {url: "初步认识AI表单考试"}
    initial_rev = live["learningRevision"]
    live["chapters"][0]["assessments"][0]["linkTitles"] = {url: "新命名的课后考试"}
    updated = next(c for c in data(owner.post(OPS, json=dict(action="saveCourse", course=live, intent="publish")))["courses"] if c["id"] == live["id"])
    assert updated["learningRevision"] == initial_rev
    assert updated["chapters"][0]["assessments"][0]["linkTitles"] == {url: "新命名的课后考试"}
