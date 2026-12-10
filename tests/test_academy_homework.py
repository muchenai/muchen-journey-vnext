import base64
from uuid import UUID, uuid4

from sqlalchemy import select

from test_course_workspace import ME, OPS, data, draft, identity, people
from journey_api.account_reset_progress import apply_progress_reset, progress_plan
from journey_api.academy_homework_models import AcademyHomework, AcademyHomeworkSubmission
from journey_api.course_workspace_models import CourseStudyAward, WorkspaceCourse
from journey_api.db import SessionLocal
from journey_api.models import Organization, Role, User, UserStatus

STAFF = "/api/v1/ops/academy-homework"
LEARNER = "/api/v1/me/academy-homework"


def work_for(course, **changes):
    work = dict(id=str(uuid4()), revision=0, courseId=course["id"], chapterId="ch", title="课后练习",
                text="阅读材料并作答", links=["https://example.test/brief"], files=[], scope="all",
                learnerIds=[], xp=25, reviewMode="auto", reviewerId=course["author"]["id"])
    return work | changes


def make_course(owner):
    raw = draft()
    raw["chapters"][0]["assessments"] = []
    return data(owner.post(OPS, json={"action": "saveCourse", "course": raw, "intent": "publish"}))["courses"][0]


def test_review_publishers_follow_the_course_and_the_teacher_who_dispatched_the_work(people):
    supervisor, teacher, student, uid = people
    supervisor_id = data(supervisor.get(OPS))["actorId"]
    teacher_id = data(teacher.get(OPS))["actorId"]
    with SessionLocal.begin() as db:
        db.get(User, UUID(supervisor_id)).display_name = "同名老师"
        db.get(User, UUID(teacher_id)).display_name = "同名老师"

    course, = data(teacher.post(OPS, json=dict(action="saveCourse", intent="publish", course=draft())))["courses"]
    course, = data(supervisor.post(OPS, json=dict(action="reviewCourse", decision="approve",
                                                   id=course["id"], revision=course["revision"])))["courses"]
    chapter = dict(id=course["id"], revision=course["learningRevision"], chapterId="ch")
    data(student.post(ME, json=dict(chapter, command="readMaterial", materialId="m1")))
    data(student.post(ME, json=dict(chapter, command="assessment", assessmentId="homework", text="我的答案")))
    work = work_for(course)
    data(teacher.post(STAFF, json=dict(action="save", intent="draft", work=work)))
    data(supervisor.post(STAFF, json=dict(action="save", intent="publish", work=dict(work, revision=1))))
    data(student.post(LEARNER, json=dict(action="submit", id=work["id"], revision=0, text="学员提交")))
    for legacy in (False, True):
        if legacy:
            with SessionLocal.begin() as db:
                old = db.get(AcademyHomework, UUID(work["id"]))
                old.content = {k: v for k, v in old.content.items() if k != "publishedBy"}
        snapshot = data(teacher.get(STAFF))
        for row in (snapshot["courses"][0], snapshot["chapterReviews"][0]):
            assert (row["publisherId"], row["publisherName"]) == (teacher_id, "同名老师")
        independent, = snapshot["works"]
        assert (independent["publisherId"], independent["publisherName"]) == (supervisor_id, "同名老师")
        assert independent["recipients"][0]["id"] == str(uid)


def file_payload(name, content):
    return dict(name=name, data=base64.b64encode(content).decode("ascii"))


def test_standalone_homework_publishes_to_real_accounts_and_preserves_course_version(people):
    owner, ordinary, student, uid = people
    course = make_course(owner)
    with SessionLocal() as db:
        original = db.get(WorkspaceCourse, UUID(course["id"])).live.copy()
        org = db.get(User, uid).organization_id
    other, other_id = identity(org, Role.LEARNER, "未指派学员")
    raw = b"\x00\x01\xfforiginal"
    work = work_for(course, scope="selected",learnerIds=[str(uid)],text="",links=[],
                    files=[file_payload("阅读材料.bin",raw)],reviewMode="manual",type="reflection")
    assert ordinary.post(STAFF,json=dict(action="save",intent="publish",work=work)).status_code == 403
    draftrow = data(owner.post(STAFF,json=dict(action="save",intent="draft",work=work)))["works"][0]
    assert not data(student.get(LEARNER))["works"]
    brief_id = draftrow["files"][0]["id"]
    assert student.get("/api/v1/me/homework-files/"+brief_id).status_code == 404
    work.update(revision=1,files=[{"id":brief_id}])
    command = dict(action="save",intent="publish",work=work)
    for _ in range(2):
        published = data(owner.post(STAFF,json=command))["works"][0]
        assert [p["id"] for p in published["recipients"]] == [str(uid)]
    assert not data(other.get(LEARNER))["works"]
    assert other.get("/api/v1/me/homework-files/"+brief_id).status_code == 404
    own = data(student.get(LEARNER))["works"][0]
    assert own["id"] == work["id"] and "recipients" not in own and "learnerIds" not in own
    assert own["type"] == "reflection"
    assert student.get("/api/v1/me/homework-files/"+brief_id).content == raw
    answer = dict(action="submit",id=work["id"],revision=0,text="",links=[],
                  files=[file_payload("回答.bin",b"answer")])
    assert other.post(LEARNER,json=answer).status_code == 404
    for _ in range(2):
        submitted = data(student.post(LEARNER,json=answer))["works"][0]["submission"]
        assert submitted["status"] == "submitted" and submitted["awardedXp"] == 0
    answer_file = submitted["files"][0]["id"]
    assert owner.get("/api/v1/review-admin/homework-files/"+answer_file).content == b"answer"
    grade = dict(action="grade",id=work["id"],learnerId=str(uid),decision="return",revision=1,feedback="请补上链接")
    assert ordinary.post(STAFF,json=grade).status_code == 404
    data(owner.post(STAFF,json=grade))
    answer.update(revision=2,links=["https://example.test/answer"],files=[{"id":answer_file}])
    resubmitted = data(student.post(LEARNER,json=answer))["works"][0]["submission"]
    assert resubmitted["history"][0]["feedback"] == "请补上链接"
    grade.update(revision=3,decision="pass",feedback="")
    data(owner.post(STAFF,json=grade))
    data(owner.post(STAFF,json=grade))
    sub = data(student.get(LEARNER))["works"][0]["submission"]
    assert sub["status"] == "passed" and sub["awardedXp"] == 0
    assert student.post(LEARNER,json=answer | {"revision":sub["revision"]}).status_code == 409
    with SessionLocal() as db:
        assert not db.scalars(select(CourseStudyAward.xp).where(CourseStudyAward.user_id == uid)).all()
    credit = dict(action="award",id=work["id"],learnerId=str(uid),revision=sub["revision"],approvedXp=20,feedback="核准 20 经验")
    assert ordinary.post(STAFF,json=credit).status_code == 404
    for bad in (-1,26,False,1.5,None):
        assert owner.post(STAFF,json=credit | {"approvedXp":bad}).status_code == 409
    for _ in range(2):
        assert owner.post(STAFF,json=credit).status_code == 409
    assert owner.post(STAFF,json=credit | {"approvedXp":19}).status_code == 409
    sub = data(student.get(LEARNER))["works"][0]["submission"]
    assert sub["status"] == "passed" and sub["awardedXp"] == 0
    with SessionLocal() as db:
        assert db.get(WorkspaceCourse, UUID(course["id"])).live == original
        assert db.scalars(select(CourseStudyAward.xp).where(CourseStudyAward.user_id == uid)).all() == []


def test_old_auto_work_and_link_only_require_grading(people):
    owner, _, student, uid = people
    course = make_course(owner)
    work = work_for(course,text="",links=[])
    def publish():
        return owner.post(STAFF,json=dict(action="save", intent="publish", work=work))
    assert publish().status_code == 422
    work.update(links=["file:///etc/test"])
    assert publish().status_code == 422
    work.update(links=["https://example.test/doc"])
    assert data(publish())["works"][0]["recipients"][0]["id"] == str(uid)
    # Existing published rows may still contain the previous automatic mode.
    with SessionLocal.begin() as db:
        stored = db.get(AcademyHomework, UUID(work["id"]))
        stored.content = dict(stored.content,reviewMode="auto")
        stored.content.pop("type")
    live = data(student.get(LEARNER))["works"][0]
    assert live["reviewMode"] == "manual" and live["type"] == "assignment"
    answer = dict(action="submit",id=work["id"],revision=0,text="完成")
    for _ in range(2):
        result = data(student.post(LEARNER,json=answer))["works"][0]["submission"]
        assert result["status"] == "submitted" and result["awardedXp"] == 0
    assert student.post(LEARNER,json=answer | {"text":"另一个答案"}).status_code == 409
    assert owner.get(LEARNER).status_code in (401,403)
    with SessionLocal() as db:
        assert not db.scalars(select(CourseStudyAward.xp).where(CourseStudyAward.user_id == uid)).all()
    premature = dict(action="award",id=work["id"],learnerId=str(uid),revision=1,approvedXp=25)
    assert owner.post(STAFF,json=premature).status_code == 409
    data(owner.post(STAFF,json=dict(action="grade",id=work["id"],learnerId=str(uid),revision=1,decision="pass")))
    assert owner.post(STAFF,json=premature | {"revision":2,"approvedXp":0}).status_code == 409
    assert data(student.get(LEARNER))["works"][0]["submission"]["status"] == "passed"


def test_legacy_completed_credit_remains_settled_and_zero_reward_skips_second_review(people):
    owner, _, student, uid = people
    course = make_course(owner)
    work = work_for(course,xp=0,reviewMode="manual")
    assert owner.post(STAFF,json=dict(action="save",intent="publish",work=work | {"type":"unknown"})).status_code == 422
    data(owner.post(STAFF,json=dict(action="save",intent="publish",work=work)))
    answer = dict(action="submit",id=work["id"],revision=0,text="作答")
    data(student.post(LEARNER,json=answer))
    grade = dict(action="grade",id=work["id"],learnerId=str(uid),revision=1,decision="pass")
    data(owner.post(STAFF,json=grade))
    assert data(student.get(LEARNER))["works"][0]["submission"]["status"] == "passed"
    with SessionLocal() as db:
        assert not db.scalars(select(CourseStudyAward.xp).where(CourseStudyAward.user_id == uid)).all()
    old = work_for(course)
    data(owner.post(STAFF,json=dict(action="save",intent="publish",work=old)))
    with SessionLocal.begin() as db:
        stored = db.get(AcademyHomework, UUID(old["id"]))
        stored.content = dict(stored.content,reviewMode="auto")
        db.add(AcademyHomeworkSubmission(work_id=stored.id,user_id=uid,revision=1,status="passed",
               content=dict(text="历史回答",awardedXp=25)))
        db.add(CourseStudyAward(user_id=uid,course_id=stored.course_id,organization_id=stored.organization_id,
               scope="academy",title=stored.content["title"],award_key="homework:"+old["id"],xp=25))
    assert owner.post(STAFF,json=grade | {"id":old["id"]}).status_code == 409
    assert owner.post(STAFF,json=dict(action="award",id=old["id"],learnerId=str(uid),revision=1,approvedXp=25)).status_code == 409
    history = next(w for w in data(student.get(LEARNER))["works"] if w["id"] == old["id"])
    assert history["submission"]["awardedXp"] == 25
    with SessionLocal() as db:
        assert db.scalars(select(CourseStudyAward.xp).where(CourseStudyAward.user_id == uid)).all() == [25]


def test_inbox_delivery_survives_learning_reset_and_respects_course_removal(people):
    owner, _, student, uid = people
    course = make_course(owner)
    work = work_for(course,scope="selected",learnerIds=[str(uid)])
    data(owner.post(STAFF,json=dict(action="save",intent="publish",work=work)))
    answer = dict(action="submit",id=work["id"],revision=0,text="第一次")
    data(student.post(LEARNER,json=answer))
    with SessionLocal.begin() as db:
        org = db.get(User,uid).organization_id
        plan = progress_plan(db,org,uid,lock=True)
        next_owner = apply_progress_reset(db,org,uid,plan)
    assert data(student.get(LEARNER))["works"][0]["submission"] is None
    assigned = data(owner.get(STAFF))["works"][0]["recipients"]
    assert assigned == [{"id":str(uid),"name":"学员","submission":None}]
    data(student.post(LEARNER,json=answer | {"text":"重新完成"}))
    common = dict(id=work["id"],learnerId=str(uid))
    data(owner.post(STAFF,json=dict(common,action="grade",revision=1,decision="pass")))
    assert owner.post(STAFF,json=dict(common,action="award",revision=2,approvedXp=25)).status_code == 409
    with SessionLocal() as db:
        assert db.scalars(select(CourseStudyAward.xp).where(CourseStudyAward.user_id == next_owner)).all() == []
    data(owner.post(OPS,json=dict(action="unpublish",id=course["id"],revision=course["revision"])))
    assert not data(student.get(LEARNER))["works"]
    assert student.post(LEARNER,json=answer).status_code == 404


def test_reflection_is_an_explicit_academy_assignment_type(people):
    owner, _, learner, _ = people
    raw = draft()
    tasks = [{"id":"read","prompt":"写下视频心得","xp":15,"type":"reflection"},
             {"id":"quiz","prompt":"回答问题","xp":10}]
    reviewer = data(owner.get(OPS))["actorId"]
    for task in tasks:
        task["reviewerId"] = reviewer
    raw["chapters"][0]["assessments"] = tasks
    result = data(owner.post(OPS,json=dict(action="saveCourse",intent="publish",course=raw)))
    course = result["courses"][0]
    expected = ["reflection", "assignment"]
    assert [task["type"] for task in course["chapters"][0]["assessments"]] == expected
    info = data(learner.get("/api/v1/me/course-workspace"))
    assert [task["type"] for task in info["courses"][0]["chapters"][0]["assessments"]] == expected
    tasks[0]["type"] = "unknown"
    assert owner.post(OPS,json=dict(action="saveCourse",intent="publish",course=raw)).status_code == 422


def test_one_teacher_per_homework_controls_the_queue_both_decisions_and_evidence(people):
    super_admin, publisher, student, uid = people
    with SessionLocal() as db:
        org = db.get(User, uid).organization_id
    reviewer, rid = identity(org, Role.REVIEWER, "批改老师", "admin")
    unrelated, _ = identity(org, Role.REVIEWER, "其他老师", "admin")
    pending = make_course(publisher)
    course = data(super_admin.post(OPS, json=dict(action="reviewCourse", decision="approve",
        id=pending["id"], revision=pending["revision"])))["courses"][0]
    snapshot = data(reviewer.get(STAFF))
    assert snapshot["courses"] == [] and snapshot["learners"] == []
    assert {"id": str(rid), "name": "批改老师"} in snapshot["reviewers"]
    assert str(uid) not in [p["id"] for p in snapshot["reviewers"]]
    work = work_for(course, reviewerId=None)
    command = dict(action="save", intent="publish", work=work)
    for invalid in (None, "", str(uid), str(uuid4())):
        assert publisher.post(STAFF, json=command | {"work": work | {"reviewerId": invalid}}).status_code == 422
    assert data(publisher.post(STAFF, json=command | {"intent":"draft"}))["works"][0]["status"] == "draft"
    work.update(revision=1, reviewerId=str(rid), reviewerName="伪造的显示名称")
    result = data(publisher.post(STAFF, json=command))["works"][0]
    assert result["reviewerName"] == "批改老师" and not result["canReview"]
    another = work_for(course, title="另一道作业")
    data(publisher.post(STAFF, json=command | {"work": another}))
    submitted = data(student.post(LEARNER, json=dict(id=work["id"], action="submit", revision=0, text="我的答卷",
        files=[file_payload("原始材料.txt", b"file")])))
    answer = next(w["submission"] for w in submitted["works"] if w["id"] == work["id"])
    path = "/api/v1/review-admin/homework-files/" + answer["files"][0]["id"]
    mine = data(reviewer.get(STAFF))["works"]
    assert len(mine) == 1 and mine[0]["id"] == work["id"] and mine[0]["canReview"]
    assert mine[0]["recipients"][0]["submission"]["text"] == "我的答卷"
    owned = next(w for w in data(publisher.get(STAFF))["works"] if w["id"] == work["id"])
    assert owned["recipients"][0]["submission"] is None and owned["recipients"][0]["submissionStatus"] == "submitted"
    assert unrelated.get(path).status_code == publisher.get(path).status_code == 404
    assert reviewer.get(path).content == b"file" and super_admin.get(path).content == b"file"
    grade = dict(action="grade", id=work["id"], learnerId=str(uid), revision=1, decision="pass")
    credit = dict(action="award", id=work["id"], learnerId=str(uid), revision=2, approvedXp=7)
    for client in (unrelated, publisher):
        assert client.post(STAFF, json=grade).status_code == 404
    assert data(reviewer.post(STAFF, json=grade))["works"][0]["recipients"][0]["submission"]["status"] == "passed"
    for client in (unrelated, publisher):
        assert client.post(STAFF, json=credit).status_code == 404
    assert reviewer.post(STAFF, json=credit).status_code == 409
    final = data(reviewer.get(STAFF))["works"][0]["recipients"][0]["submission"]
    assert final["status"] == "passed" and final["awardedXp"] == 0
    with SessionLocal.begin() as db:
        # A legacy assignment without a reviewer stays with its course owner.
        legacy = db.get(AcademyHomework, UUID(work["id"]))
        legacy.content = {k:v for k,v in legacy.content.items() if k not in ("reviewerId","reviewerName")}
    assert publisher.get(path).content == b"file" and reviewer.get(path).status_code == 404


def test_reviewer_choice_excludes_disabled_revoked_and_other_organization_accounts(people):
    from journey_api.academy_routes import now
    from journey_api.review_admin_models import ReviewAdminAccess
    owner, _, _, uid = people
    course = make_course(owner)
    other_org = uuid4()
    with SessionLocal.begin() as db:
        org = db.get(User, uid).organization_id
        db.add(Organization(id=other_org, name="外部组织"))
    _, foreign = identity(other_org, Role.REVIEWER, "同名教师", "admin")
    _, disabled = identity(org, Role.REVIEWER, "同名教师", "admin")
    _, revoked = identity(org, Role.REVIEWER, "同名教师", "admin")
    _, current = identity(org, Role.REVIEWER, "同名教师", "admin")
    with SessionLocal.begin() as db:
        db.get(User, disabled).status = UserStatus.DISABLED
        db.get(ReviewAdminAccess, revoked).revoked_at = now()
    assert {r["id"] for r in data(owner.get(STAFF))["reviewers"] if r["name"]=="同名教师"} == {str(current)}
    for invalid in (foreign, disabled, revoked):
        work = work_for(course, reviewerId=str(invalid))
        for intent in ("draft","publish"):
            assert owner.post(STAFF,json=dict(action="save",intent=intent,work=work)).status_code == 422


def test_personal_chapter_homework_index_uses_only_published_deliveries(people):
    owner, _, student, uid = people
    with SessionLocal() as db:
        org = db.get(User, uid).organization_id
    other, _ = identity(org, Role.LEARNER, "同班同事")
    course = make_course(owner)
    selected = work_for(course,scope="selected",learnerIds=[str(uid)])
    draft_response = data(owner.post(STAFF,json=dict(action="save",intent="draft",work=selected)))
    def chapter_ids(client):
        return data(client.get("/api/v1/me/academy"))["courses"][0]["chapterHomeworkIds"]
    assert chapter_ids(student) == []
    assert chapter_ids(other) == []
    general = work_for(course,chapterId=None)
    data(owner.post(STAFF,json=dict(action="save",intent="publish",work=general)))
    assert chapter_ids(student) == []
    selected["revision"] = draft_response["works"][0]["revision"]
    data(owner.post(STAFF,json=dict(action="save",intent="publish",work=selected)))
    assert chapter_ids(student) == ["ch"] and chapter_ids(other) == []
    cmd = dict(command="readMaterial",id=course["id"],revision=course["learningRevision"],materialId="m1")
    assert data(student.post("/api/v1/me/course-workspace",json=cmd))["chapterHomeworkIds"] == ["ch"]
    assert data(other.post("/api/v1/me/course-workspace",json=cmd))["chapterHomeworkIds"] == []
