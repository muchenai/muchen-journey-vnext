"""Feishu grades bind to named forms, with separate Academy and Village completion rules."""
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from journey_api.academy_results import ingest, normalize_result, read_quiz_form_catalog, read_results, results_gateway
from journey_api.academy_homework_models import AcademyHomework
from journey_api.academy_routes import now
from journey_api.account_reset_progress import apply_progress_reset, progress_plan
from journey_api.course_workspace_models import CourseStudyAward, CourseStudyRecord, WorkspaceCourse
from journey_api.db import SessionLocal
from journey_api.errors import ApiError
from journey_api.models import ExternalIdentity, Role, User
from journey_api.review_admin_routes import directory_subject
from test_academy_homework import LEARNER, STAFF, work_for
from test_course_workspace import ME, OPS, data, draft, graduation_link, identity, people
from test_course_completion_reviews import FINAL, approval_payload, publish_course, series_awards


def form_links(name="测试套题", token="shrcnAcademyExam1"):
    url = f"https://training.feishu.cn/share/base/form/{token}"
    return dict(links=[url], linkTitles={url: name}, linkKinds={url: "form"})


def source(open_id, quiz="测试套题", result="及格", timestamp=None, rid="recOne"):
    return dict(record_id=rid, fields={"套题":quiz,"提交人":[{"id":open_id,"name":"同名学员"}],
        "结果":result,"提交时间":timestamp or int(now().timestamp()*1000),"总分":100,"答对题数":10})


def configure(uid):
    open_id = "ou_" + uuid4().hex
    with SessionLocal.begin() as db:
        org = db.get(User, uid).organization_id
        db.add(ExternalIdentity(id=uuid4(),organization_id=org,user_id=uid,provider="FEISHU",subject=directory_subject(open_id)))
    return SimpleNamespace(feishu_learner_organization_id=org), open_id


@pytest.mark.parametrize("robot_configured", [False, True])
def test_results_use_login_credentials_independently_of_points_robot(robot_configured):
    settings = SimpleNamespace(feishu_app_id="login", feishu_app_secret="synthetic-login-secret",
        feishu_mall_app_id="robot" if robot_configured else "",
        feishu_mall_app_secret="synthetic-robot-secret" if robot_configured else "")
    client = results_gateway(settings)
    assert client._app_id == "login"
    assert client._app_secret == "synthetic-login-secret"


@pytest.mark.parametrize("missing", ["feishu_app_id", "feishu_app_secret"])
def test_missing_login_credentials_never_fall_back_to_robot(missing):
    settings = SimpleNamespace(feishu_app_id="login", feishu_app_secret="synthetic-login-secret",
        feishu_mall_app_id="robot", feishu_mall_app_secret="synthetic-robot-secret")
    setattr(settings, missing, "")
    with pytest.raises(ApiError) as exc:
        results_gateway(settings)
    assert exc.value.code == "ACADEMY_RESULTS_LOGIN_NOT_CONFIGURED"


def test_grade_reader_preserves_login_open_id_and_only_reads_fields_and_records():
    calls = []
    raw = source("ou_login")
    class Client:
        def app_data(self, path, params, body=None):
            calls.append(path)
            if path.endswith("/fields"):
                assert body is None
                return dict(items=[dict(field_name=k,type=t) for k,t in
                    [("套题",3),("提交人",11),("结果",3),("提交时间",5)]],has_more=False)
            assert path.endswith("/records/search")
            assert params["user_id_type"] == "open_id"
            return dict(items=[raw],has_more=False)
    records = read_results(SimpleNamespace(academy_results_base_token="base",academy_results_table_id="table"),Client())
    assert len(calls) == 2
    assert records == [raw] and normalize_result(records[0])[0] == "ou_login"


def sync(settings, *records):
    with SessionLocal() as db:
        return ingest(db, settings, list(records))


def answer(owner, course):
    return next(r for r in data(owner.get(STAFF))["chapterReviews"] if r["courseId"]==course["id"])["submission"]


def grade(owner, course, uid, decision="pass"):
    sub=answer(owner,course)
    return owner.post(STAFF,json=dict(action="gradeChapter",courseId=course["id"],courseRevision=course["learningRevision"],
        chapterId="ch",assessmentId="q",learnerId=str(uid),submissionId=sub["id"],revision=sub["revision"],decision=decision,feedback="请补充"))


def test_sync_matches_feishu_identity_preserves_history_and_awards_only_at_final_review(people):
    owner, ordinary, student, uid = people
    settings, open_id = configure(uid)
    peer, peer_id = identity(settings.feishu_learner_organization_id, Role.LEARNER,"同名学员")
    course = publish_course(owner,tasks=[
        dict(id="q", prompt="完成表单一", xp=10, **form_links()),
        dict(id="q2", prompt="完成表单二", xp=10, **form_links("第二套题", "shrcnAcademyExam2")),
    ])
    failed_first = source(open_id, quiz="测试套题", result="不及格", rid="recZero")
    assert sync(settings, failed_first)["updated"]==1
    assert sync(settings, failed_first)["updated"]==0
    assert answer(owner,course)["status"]=="returned"
    path=f"/api/v1/me/academy-results/{course['id']}"
    assert data(student.get(path))["rows"][0]["submission"]["status"]=="returned"
    assert data(peer.get(path))["rows"][0]["submission"] is None
    raw = source(open_id, quiz="测试套题", result="及格", timestamp=failed_first["fields"]["提交时间"]+1000, rid="recOne")
    assert sync(settings,raw,failed_first)["updated"]==1
    assert sync(settings,raw)["updated"]==0
    sub=answer(owner,course)
    assert sub["status"]=="passed" and sub["feishuResult"]["result"]=="及格"
    history=data(student.get(path))["rows"][0]["history"]
    assert len(history)==1 and history[0]["status"]=="returned"
    assert ordinary.post(STAFF,json=dict(action="gradeChapter",courseId=course["id"],learnerId=str(uid))).status_code in (403,404,422)
    assert data(owner.get(FINAL))["entries"]==[]
    for mid in ("m1","m2"):
        data(student.post(ME,json=dict(command="readMaterial",id=course["id"],revision=course["learningRevision"],materialId=mid)))
    # Second assignment is still not passed, so whole-course review is not unlocked yet.
    assert not data(owner.get(FINAL))["entries"]
    second_failed = source(open_id, quiz="第二套题", result="不及格", timestamp=raw["fields"]["提交时间"]+1000, rid="recTwoFail")
    assert sync(settings, second_failed)["updated"]==1
    assert not data(owner.get(FINAL))["entries"]
    second_passed = source(open_id, quiz="第二套题", result="及格", timestamp=raw["fields"]["提交时间"]+2000, rid="recTwoPass")
    assert sync(settings, second_passed)["updated"]==1
    # All assignments passed without manual per-homework grading -> enters whole-course completion review!
    [pending]=data(owner.get(FINAL))["entries"]
    assert not series_awards(course["id"],uid)
    for _ in range(2): data(owner.post(FINAL,json=approval_payload(pending)))
    assert series_awards(course["id"],uid)==[30]
    assert sync(settings,source(open_id,quiz="测试套题",timestamp=raw["fields"]["提交时间"]+5000,rid="recThree"))["updated"]==0
    assert answer(owner,course)["status"]=="passed"
    with SessionLocal() as db:
        assert list(db.scalars(select(CourseStudyAward.award_key).where(CourseStudyAward.course_id==UUID(course["id"]))))==["series-completion"]


def test_independent_form_result_auto_passes_without_individual_review_or_award(people):
    owner, _, student, uid=people
    settings, open_id=configure(uid)
    course=publish_course(owner)
    work = work_for(course, scope="selected", learnerIds=[str(uid)], **form_links("独立套题"))
    data(owner.post(STAFF,json=dict(action="save",intent="publish",work=work)))
    assert sync(settings,source(open_id,quiz="独立套题",result=""))["updated"]==1
    sub=data(student.get(LEARNER))["works"][0]["submission"]
    assert sub["status"]=="sync_pending"
    assert owner.post(STAFF,json=dict(action="grade",id=work["id"],learnerId=str(uid),revision=1,decision="pass")).status_code==409
    assert sync(settings,source(open_id,quiz="独立套题",result="及格",timestamp=now().timestamp()*1000+1000))["updated"]==1
    sub=data(student.get(LEARNER))["works"][0]["submission"]
    assert sub["status"]=="passed"
    assert student.post(LEARNER,json=dict(action="submit",id=work["id"],revision=sub["revision"],text="自行修改")).status_code==409
    assert owner.post(STAFF,json=dict(action="award",id=work["id"],learnerId=str(uid),revision=sub["revision"],approvedXp=5)).status_code==409
    assert not series_awards(course["id"],uid)


def test_reset_never_resurrects_pre_reset_form_results(people):
    owner, _, _, uid=people
    settings, open_id=configure(uid)
    course = publish_course(owner, tasks=[dict(id="q", prompt="表单", xp=0, **form_links())])
    raw=source(open_id,timestamp=int((now()-timedelta(minutes=1)).timestamp()*1000))
    assert sync(settings,raw)["updated"]==1
    with SessionLocal.begin() as db:
        plan=progress_plan(db,settings.feishu_learner_organization_id,uid,lock=True)
        apply_progress_reset(db,settings.feishu_learner_organization_id,uid,plan)
    assert sync(settings,raw)["updated"]==0
    assert not data(owner.get(STAFF))["chapterReviews"]


def test_migrated_corporate_identity_receives_results_on_inherited_record(people):
    owner, _, _, old_uid=people
    with SessionLocal() as db:
        org=db.get(User,old_uid).organization_id
    corporate, corporate_uid=identity(org,Role.LEARNER,"飞书学员")
    with SessionLocal.begin() as db:
        db.add(graduation_link(db.get(User,old_uid),corporate_uid))
    settings,open_id=configure(corporate_uid)
    course = publish_course(owner, tasks=[dict(id="q", prompt="表单", xp=0, **form_links())])
    assert sync(settings,source(open_id))["updated"]==1
    with SessionLocal() as db:
        assert db.get(CourseStudyRecord,(UUID(course["id"]),old_uid,course["learningRevision"])) is not None
        assert db.get(CourseStudyRecord,(UUID(course["id"]),corporate_uid,course["learningRevision"])) is None
    assert data(corporate.get(f"/api/v1/me/academy-results/{course['id']}"))["rows"][0]["submission"]["status"]=="passed"


@pytest.mark.parametrize("change", [{"提交人":[{"name":"同名学员"}]},{"提交人":[None]},{"提交时间":float("nan")},{"结果":["及格"]}])
def test_malformed_provider_identity_or_result_is_not_accepted(change):
    raw=source("ou_test")
    raw["fields"].update(change)
    assert normalize_result(raw) is None


def test_partial_pagination_is_rejected_before_ingestion():
    fields=[dict(field_name=k,type=t) for k,t in [("套题",3),("提交人",11),("结果",3),("提交时间",5)]]
    class Client:
        def app_data(self,path,params,body=None):
            if path.endswith("/fields"): return dict(items=fields,has_more=False)
            return dict(items=[source("ou_test")],has_more=True,page_token="loop")
    with pytest.raises(ApiError):
        read_results(SimpleNamespace(academy_results_base_token="base",academy_results_table_id="table"),Client())


def test_legacy_quiz_binding_allows_in_platform_submission(people):
    owner, _, student, uid = people
    course = publish_course(owner, tasks=[dict(id="q", prompt="完成表单", xp=10, feishuQuizSet="历史套题")])
    assert not course["chapters"][0]["assessments"][0].get("feishuQuizSet")
    for mid in ("m1", "m2"):
        data(student.post(ME, json=dict(command="readMaterial", id=course["id"], revision=course["learningRevision"], materialId=mid)))
    res = data(student.post(ME, json=dict(command="assessment", id=course["id"], revision=course["learningRevision"], chapterId="ch", assessmentId="q", text="平台直接提交")))
    assert res["chapterProgress"]["ch"]["assessments"]["q"]["status"] == "submitted"
    work = work_for(course, scope="selected", learnerIds=[str(uid)], feishuQuizSet="历史独立套题")
    [published] = data(owner.post(STAFF, json=dict(action="save", intent="publish", work=work)))["works"]
    assert not published.get("feishuQuizSet")
    inbox = data(student.post(LEARNER, json=dict(action="submit", id=work["id"], revision=0, text="独立作业直接提交")))
    assert inbox["works"][0]["submission"]["status"] == "submitted"


@pytest.mark.parametrize("independent", [False, True])
def test_matching_trims_edges_only_and_ignores_stored_legacy_binding(people, independent):
    owner, _, student, uid = people
    settings, open_id = configure(uid)
    links = form_links("  AI 进阶（一）  ")
    course = publish_course(owner, tasks=[] if independent else [dict(id="q", prompt="表单考试", **links)])
    if independent:
        work = work_for(course, **links)
        data(owner.post(STAFF, json=dict(action="save", intent="publish", work=work)))
    # Simulate pre-existing rows, including a name retained for an already removed link.
    with SessionLocal.begin() as db:
        if independent:
            row = db.get(AcademyHomework, UUID(work["id"]))
            content = item = deepcopy(row.content)
        else:
            row = db.get(WorkspaceCourse, UUID(course["id"]))
            content = deepcopy(row.live)
            item = content["chapters"][0]["assessments"][0]
        item["feishuQuizSet"] = "历史套题"
        item["linkTitles"]["https://training.feishu.cn/share/base/form/shrcnRemoved"] = "失效材料"
        if independent:
            row.content = content
        else:
            row.live = content
    names = ["历史套题", "失效材料", "AI进阶（一）", "ai 进阶（一）", "AI 进阶(一)", "AI 进阶（一）课后作业"]
    assert sync(settings, *(source(open_id, quiz=name, rid=f"rec{i}") for i, name in enumerate(names)))["updated"] == 0
    exact = source(open_id, quiz="　AI 进阶（一） ", rid="recExact")
    assert sync(settings, exact)["updated"] == 1
    [result] = data(student.get(f"/api/v1/me/academy-results/{course['id']}"))["rows"]
    assert result["quizSet"] == "AI 进阶（一）"
    assert result["submission"]["feishuResult"]["recordId"] == "recExact"


@pytest.mark.parametrize("independent", [False, True])
def test_unconfigured_legacy_form_does_not_replace_reviewed_answers_or_history(people, independent):
    owner, _, student, uid = people
    settings, open_id = configure(uid)
    course = publish_course(owner, tasks=[] if independent else [dict(id="q", prompt="旧作业", **form_links())])
    if independent:
        work = work_for(course, **form_links())
        data(owner.post(STAFF, json=dict(action="save", intent="publish", work=work)))
    first = source(open_id, result="不及格", rid="recFirst")
    submitted = first["fields"]["提交时间"]
    assert sync(settings, first)["updated"] == 1
    assert sync(settings, source(open_id, result="待人工复核", timestamp=submitted + 1000, rid="recNext"))["updated"] == 1
    if independent:
        data(owner.post(STAFF, json=dict(action="grade", id=work["id"], learnerId=str(uid), revision=2, decision="pass")))
    else:
        data(grade(owner, course, uid))
    path = f"/api/v1/me/academy-results/{course['id']}"
    [before] = data(student.get(path))["rows"]
    assert before["submission"]["status"] == "passed" and before["submission"]["reviewedAt"]
    assert [h["status"] for h in before["history"]] == ["returned"]
    with SessionLocal.begin() as db:
        if independent:
            row = db.get(AcademyHomework, UUID(work["id"]))
            row.content = dict(row.content, linkTitles={}, feishuQuizSet="测试套题")
        else:
            row = db.get(WorkspaceCourse, UUID(course["id"]))
            live = deepcopy(row.live)
            live["chapters"][0]["assessments"][0].update(linkTitles={}, feishuQuizSet="测试套题")
            row.live = live
    newer = source(open_id, timestamp=submitted + 2000, result="不及格", rid="recUnbound")
    with SessionLocal() as db:
        assert ingest(db, settings, [newer], form_quiz_sets={"shrcnAcademyExam1": "测试套题"})["updated"] == 0
    [after] = data(student.get(path))["rows"]
    assert after["submission"] == before["submission"] and after["history"] == before["history"]


@pytest.mark.parametrize("independent", [False, True])
def test_academy_ignores_course_chapter_prompt_and_non_form_link_names(people, independent):
    owner, _, student, uid = people
    settings, open_id = configure(uid)
    doc = "https://training.feishu.cn/docx/guide"
    link = "https://example.test/share/base/form/shrcnAnotherForm"
    links = dict(links=[doc, link], linkTitles={doc: "文件名称", link: "普通链接名称"})
    course = publish_course(owner, tasks=[] if independent else [dict(id="q", prompt="作业名称", **links)])
    if independent:
        work = work_for(course, title="作业名称", **links)
        data(owner.post(STAFF, json=dict(action="save", intent="publish", work=work)))
    title = course["title"]
    names = [title, title + "课后作业", "模拟" + title + "小测", "第一章", "作业名称", "文件名称", "普通链接名称"]
    records = [source(open_id, quiz=name, rid=f"rec{i}") for i, name in enumerate(names)]
    assert sync(settings, *records)["updated"] == 0
    [row] = data(student.get(f"/api/v1/me/academy-results/{course['id']}"))["rows"]
    assert row["submission"] is None and not row["quizSet"]


def test_academy_only_matches_form_material_name_even_if_catalog_points_elsewhere(people):
    owner, _, student, uid = people
    settings, open_id = configure(uid)
    form_url = "https://zx6w57w0j34.feishu.cn/share/base/form/shrcnrAB1lToaJdWJxnJMeSeQ2c"
    raw_course = draft(title="ai无问教程（副本）")
    raw_course["chapters"][0]["assessments"] = [dict(
        id="q", prompt="看链接填表", xp=0, links=[form_url], linkTitles={form_url: "考试选择题"},
    )]
    course = next(c for c in data(owner.post(OPS, json=dict(action="saveCourse", course=raw_course, intent="publish")))["courses"] if c["title"] == "ai无问教程（副本）")

    class CatalogClient:
        def app_data(self, path, params, body=None):
            if path.endswith("/tables"):
                return dict(items=[dict(table_id="tblCatalog", name="题库合集")], has_more=False)
            return dict(items=[dict(record_id="recCat1", fields={
                "套题名称": "吴恩达《AI for Everyone》课后作业",
                "表单链接": {"link": "https://zx6w57w0j34.feishu.cn/share/base/shrcnrAB1lToaJdWJxnJMeSeQ2c"},
            })], has_more=False)

    form_map = read_quiz_form_catalog(SimpleNamespace(academy_results_base_token="base"), CatalogClient())
    assert form_map == {"shrcnrAB1lToaJdWJxnJMeSeQ2c": "吴恩达《AI for Everyone》课后作业"}
    raw = source(open_id, quiz="吴恩达《AI for Everyone》课后作业", result="及格")
    with SessionLocal() as db:
        res = ingest(db, settings, [raw], form_quiz_sets=form_map)
    assert res["updated"] == 0
    path = f"/api/v1/me/academy-results/{course['id']}"
    assert data(student.get(path))["rows"][0]["submission"] is None
    with SessionLocal() as db:
        exact = source(open_id, quiz="考试选择题", rid="recTitled")
        res = ingest(db, settings, [exact], catalog_loader=lambda: pytest.fail("Academy must not read the catalog"))
    assert res["updated"] == 1
    [row] = data(student.get(path))["rows"]
    assert row["quizSet"] == row["submission"]["feishuResult"]["quizSet"] == "考试选择题"


def test_ambiguous_legacy_material_names_cannot_grade_multiple_assignments(people):
    owner, _, student, uid = people
    settings, open_id = configure(uid)
    course = publish_course(owner, tasks=[dict(id="q", prompt="章节作业", **form_links())])
    work = work_for(course, **form_links("不同套题", "shrcnOther"))
    data(owner.post(STAFF, json=dict(action="save", intent="publish", work=work)))
    with SessionLocal.begin() as db:
        row = db.get(AcademyHomework, UUID(work["id"]))
        row.content = dict(row.content, linkTitles={work["links"][0]: " 测试套题 "})
    result = sync(settings, source(open_id))
    assert result["updated"] == 0 and result["ambiguous"] == 1
    rows = data(student.get(f"/api/v1/me/academy-results/{course['id']}"))["rows"]
    assert len(rows) == 2 and all(r["submission"] is None for r in rows)


def test_village_required_course_feishu_form_homework_syncs_and_settles_xp(people):
    owner, _, student, uid = people
    settings, open_id = configure(uid)
    form_url = "https://zx6w57w0j34.feishu.cn/share/base/form/shrcnVillageMandatory1"
    raw_course = {**draft(title="新手村入职必修课"), "required": True, "rewardXp": 25}
    raw_course["chapters"][0]["assessments"] = [dict(
        id="exam1", prompt="阅读材料后填写表单考试",
        links=[form_url], linkTitles={form_url: "入职必修考试表单"}, linkKinds={form_url: "form"},
    )]
    published = data(owner.post(OPS + "?camp=village", json=dict(action="saveCourse", course=raw_course, intent="publish")))
    course = next(c for c in published["courses"] if c["title"] == "新手村入职必修课")
    assert course["chapters"][0]["assessments"][0]["xp"] == 0
    assert course["chapters"][0]["assessments"][0]["linkKinds"] == {form_url: "form"}

    data(student.post(ME + "?camp=village", json=dict(
        command="readMaterial", id=course["id"], revision=course["learningRevision"], materialId="m1",
    )))
    assert data(student.get(ME + "/village-summary"))["requiredRemaining"] == 1
    assert series_awards(course["id"], uid) == []

    form_map = {"shrcnVillageMandatory1": "新手村入职必修套题"}
    failed = source(open_id, quiz="新手村入职必修套题", result="不及格", rid="recVilFail")
    with SessionLocal() as db:
        assert ingest(db, settings, [failed], form_quiz_sets=form_map)["updated"] == 1
    feedback_rows = data(student.get(f"/api/v1/me/academy-results/{course['id']}"))["rows"]
    assert feedback_rows[0]["submission"]["status"] == "returned"
    assert data(student.get(ME + "/village-summary"))["requiredRemaining"] == 1

    passed = source(open_id, quiz="新手村入职必修套题", result="及格",
                    timestamp=failed["fields"]["提交时间"] + 2000, rid="recVilPass")
    with SessionLocal() as db:
        assert ingest(db, settings, [passed], form_quiz_sets=form_map)["updated"] == 1
    feedback_rows = data(student.get(f"/api/v1/me/academy-results/{course['id']}"))["rows"]
    assert feedback_rows[0]["submission"]["status"] == "passed"
    assert data(student.get(ME + "/village-summary"))["requiredRemaining"] == 0
    assert series_awards(course["id"], uid) == [25]


def test_academy_learner_roster_details_expose_employee_no_quiz_content_score_and_grade(people):
    from journey_api.config import get_settings
    from journey_api.directory_cache_models import DirectoryMember

    owner, _, student, uid = people
    settings, open_id = configure(uid)
    real_settings = get_settings()
    with SessionLocal.begin() as db:
        org = db.get(User, uid).organization_id
        db.add(DirectoryMember(
            organization_id=org,
            app_id=real_settings.feishu_app_id,
            open_id=open_id,
            search_name="李忠旭",
            profile={
                "name": "李忠旭",
                "employee_no": "MCE0088",
                "job_title": "AI工程师",
                "departments": ["研发部"],
                "department_paths": ["技术中心 / 研发部"],
                "avatar": "",
            },
        ))
    form_url = "https://zx6w57w0j34.feishu.cn/share/base/form/shrcnRosterExam01"
    raw_course = draft(title="AI核心实训")
    raw_course["chapters"][0]["assessments"] = [dict(
        id="q1", prompt="完成实训测验", links=[form_url], linkTitles={form_url: "AI核心实训套题"}, linkKinds={form_url: "form"},
    )]
    course = next(c for c in data(owner.post(OPS, json=dict(action="saveCourse", course=raw_course, intent="publish")))["courses"]
                  if c["title"] == "AI核心实训")
    raw = source(open_id, quiz="AI核心实训套题", result="及格")
    raw["fields"]["总分"] = 96
    raw["fields"]["答对题数"] = 16
    assert sync(settings, raw)["updated"] == 1

    original_feishu_org = real_settings.feishu_learner_organization_id
    real_settings.feishu_learner_organization_id = settings.feishu_learner_organization_id
    try:
        snapshot = data(owner.get(OPS))
    finally:
        real_settings.feishu_learner_organization_id = original_feishu_org

    entry = next(r for r in snapshot["learnerRosterDetails"] if r["id"] == str(uid))
    assert entry["name"] == "李忠旭"
    assert entry["employeeNo"] == "MCE0088"
    assert entry["jobTitle"] == "AI工程师"
    assert entry["departments"] == ["研发部"]
    assert entry["accountType"] == "feishu"
    quiz_item = next(item for item in entry["items"] if item["courseId"] == course["id"])
    assert quiz_item["workTitle"] == "AI核心实训套题"
    assert quiz_item["score"] == 96
    assert quiz_item["correctCount"] == 16
    assert quiz_item["gradeStatus"] == "passed"
    assert quiz_item["resultLabel"] == "及格"
