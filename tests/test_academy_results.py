"""Grade synchronization uses provider identity and never grants credit itself."""
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from journey_api.academy_results import ingest, normalize_result, read_results, results_gateway
from journey_api.academy_routes import now
from journey_api.account_reset_progress import apply_progress_reset, progress_plan
from journey_api.course_workspace_models import CourseStudyAward, CourseStudyRecord
from journey_api.db import SessionLocal
from journey_api.errors import ApiError
from journey_api.models import ExternalIdentity, Role, User
from journey_api.review_admin_routes import directory_subject
from test_academy_homework import LEARNER, STAFF, work_for
from test_course_workspace import ME, OPS, data, graduation_link, identity, people
from test_course_completion_reviews import FINAL, approval_payload, publish_course, series_awards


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
    course = publish_course(owner,tasks=[dict(id="q",prompt="完成表单",xp=10,feishuQuizSet="测试套题")])
    raw = source(open_id)
    assert sync(settings,raw)["updated"]==1
    assert sync(settings,raw)["updated"]==0
    sub=answer(owner,course)
    assert sub["status"]=="submitted" and sub["feishuResult"]["result"]=="及格"
    path=f"/api/v1/me/academy-results/{course['id']}"
    assert data(student.get(path))["rows"][0]["submission"]["feishuResult"]["result"]=="及格"
    assert data(peer.get(path))["rows"][0]["submission"] is None
    assert ordinary.post(STAFF,json=dict(action="gradeChapter",courseId=course["id"],learnerId=str(uid))).status_code in (403,404,422)
    assert data(owner.get(FINAL))["entries"]==[]
    assert student.post(ME,json=dict(command="assessment",id=course["id"],revision=course["learningRevision"],chapterId="ch",assessmentId="q",text="替代答案")).status_code==409
    data(grade(owner,course,uid,"return"))
    assert sync(settings,raw)["updated"]==0  # preserve the teacher's return on duplicate reads
    retry=source(open_id,result="不及格",timestamp=raw["fields"]["提交时间"]+1000,rid="recTwo")
    assert sync(settings,retry,raw)["updated"]==1
    assert answer(owner,course)["status"]=="submitted"
    history=data(student.get(path))["rows"][0]["history"]
    assert len(history)==1 and history[0]["status"]=="returned"
    data(grade(owner,course,uid))
    assert not data(owner.get(FINAL))["entries"]  # materials still incomplete
    for mid in ("m1","m2"):
        data(student.post(ME,json=dict(command="readMaterial",id=course["id"],revision=course["learningRevision"],materialId=mid)))
    [pending]=data(owner.get(FINAL))["entries"]
    assert not series_awards(course["id"],uid)
    for _ in range(2): data(owner.post(FINAL,json=approval_payload(pending)))
    assert series_awards(course["id"],uid)==[30]
    assert sync(settings,source(open_id,timestamp=retry["fields"]["提交时间"]+1000,rid="recThree"))["updated"]==0
    assert answer(owner,course)["status"]=="passed"
    with SessionLocal() as db:
        assert list(db.scalars(select(CourseStudyAward.award_key).where(CourseStudyAward.course_id==UUID(course["id"]))))==["series-completion"]


def test_independent_form_result_waits_for_review_and_has_no_individual_award(people):
    owner, _, student, uid=people
    settings, open_id=configure(uid)
    course=publish_course(owner)
    work=work_for(course,scope="selected",learnerIds=[str(uid)],feishuQuizSet="独立套题")
    data(owner.post(STAFF,json=dict(action="save",intent="publish",work=work)))
    assert sync(settings,source(open_id,quiz="独立套题",result=""))["updated"]==1
    sub=data(student.get(LEARNER))["works"][0]["submission"]
    assert sub["status"]=="sync_pending"
    assert owner.post(STAFF,json=dict(action="grade",id=work["id"],learnerId=str(uid),revision=1,decision="pass")).status_code==409
    assert sync(settings,source(open_id,quiz="独立套题",timestamp=now().timestamp()*1000+1000))["updated"]==1
    sub=data(student.get(LEARNER))["works"][0]["submission"]
    assert student.post(LEARNER,json=dict(action="submit",id=work["id"],revision=sub["revision"],text="自行修改")).status_code==409
    data(owner.post(STAFF,json=dict(action="grade",id=work["id"],learnerId=str(uid),revision=sub["revision"],decision="pass")))
    assert data(student.get(LEARNER))["works"][0]["submission"]["status"]=="passed"
    assert owner.post(STAFF,json=dict(action="award",id=work["id"],learnerId=str(uid),revision=sub["revision"]+1,approvedXp=5)).status_code==409
    assert not series_awards(course["id"],uid)


def test_duplicate_quiz_binding_rejected_across_chapter_and_independent_work(people):
    owner, _, _, uid=people
    course=publish_course(owner,tasks=[dict(id="q",prompt="表单",xp=0,feishuQuizSet="同套题")])
    work=work_for(course,feishuQuizSet="同套题")
    assert owner.post(STAFF,json=dict(action="save",intent="publish",work=work)).status_code==409


def test_reset_never_resurrects_pre_reset_form_results(people):
    owner, _, _, uid=people
    settings, open_id=configure(uid)
    course=publish_course(owner,tasks=[dict(id="q",prompt="表单",xp=0,feishuQuizSet="测试套题")])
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
    course=publish_course(owner,tasks=[dict(id="q",prompt="表单",xp=0,feishuQuizSet="测试套题")])
    assert sync(settings,source(open_id))["updated"]==1
    with SessionLocal() as db:
        assert db.get(CourseStudyRecord,(UUID(course["id"]),old_uid,course["learningRevision"])) is not None
        assert db.get(CourseStudyRecord,(UUID(course["id"]),corporate_uid,course["learningRevision"])) is None
    assert data(corporate.get(f"/api/v1/me/academy-results/{course['id']}"))["rows"][0]["submission"]["status"]=="submitted"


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
