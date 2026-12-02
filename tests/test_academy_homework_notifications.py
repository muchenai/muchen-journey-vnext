import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from journey_api.account_reset_progress import apply_progress_reset, progress_plan
from journey_api.db import SessionLocal
from journey_api.errors import ApiError
from journey_api.models import Organization, Role, User
from test_academy_homework import LEARNER, STAFF, make_course, work_for
from test_course_workspace import ME, OPS, data, draft, identity, people, restore_legacy_question_settings

BELL = "/api/v1/me/notifications"


@pytest.mark.parametrize("historical_xp", [False, True])
def test_chapter_notifications_survive_retakes_and_only_settle_earned_experience(people, historical_xp):
    owner, _, learner, uid = people
    raw = draft(title="课程示例", reviewer=owner)
    course, = data(owner.post(OPS, json=dict(action="saveCourse", intent="publish", course=raw)))["courses"]
    if historical_xp:
        restore_legacy_question_settings(course["id"], raw)
    command = dict(id=course["id"], revision=course["learningRevision"], chapterId="ch")
    answer = dict(command, command="assessment", assessmentId="homework", text="这是私密答卷")
    assert learner.post(ME,json=answer).status_code == 409
    assert data(learner.get(BELL))["unreadCount"] == 0
    data(learner.post(ME,json=dict(command, command="readMaterial", materialId="m1")))
    for _ in range(2):
        first = data(learner.post(ME,json=answer))["chapterProgress"]["ch"]["assessments"]["homework"]
    notice, = data(learner.get(BELL))["items"]
    assert notice["eventType"] == "SUBMITTED" and notice["source"] == "ACADEMY"
    assert (notice["taskTitle"], notice["courseTitle"], notice["learningRevision"]) == ("写出应用步骤","课程示例",command["revision"])
    assert notice["courseId"] == course["id"] and notice["chapterId"] == "ch" and notice["assessmentId"] == "homework"
    assert "这是私密答卷" not in str(notice) and "assignmentId" not in notice and "feedback" not in notice
    review = dict(learnerId=str(uid), courseId=course["id"], chapterId="ch",assessmentId="homework",
                  courseRevision=command["revision"], action="gradeChapter")
    returned = dict(review, decision="return", submissionId=first["id"], revision=first["revision"], feedback="再举一个例子")
    for _ in range(2):
        data(owner.post(STAFF,json=returned))
    assert data(learner.get(BELL))["items"][0]["feedback"] == "再举一个例子"
    second = data(learner.post(ME,json=dict(answer, submissionRevision=2, text="补充例子")))["chapterProgress"]["ch"]["assessments"]["homework"]
    approve = dict(review, decision="pass", submissionId=second["id"], revision=second["revision"], feedback="证据完整")
    for _ in range(2):
        data(owner.post(STAFF,json=approve))
    expected = ["APPROVED","SUBMITTED","RETURNED","SUBMITTED"]
    if historical_xp:
        award = dict(approve, action="awardChapter", revision=second["revision"]+1, approvedXp=3, feedback="核准 3 经验")
        for _ in range(2):
            data(owner.post(STAFF,json=award))
        expected.insert(0, "XP_APPROVED")
    inbox = data(learner.get(BELL))
    assert inbox["unreadCount"] == len(expected) and [n["eventType"] for n in inbox["items"]] == expected
    assert len({n["id"] for n in inbox["items"]}) == len(expected)
    assert next(n for n in inbox["items"] if n["eventType"]=="APPROVED")["feedback"] == "证据完整"
    if historical_xp:
        assert inbox["items"][0]["awardedXp"] == 3 and inbox["items"][0]["feedback"] == "核准 3 经验"
    page = data(learner.get(BELL, params={"limit":2}))
    tail = data(learner.get(BELL, params={"limit":10, "cursor":page["nextCursor"]}))
    assert page["items"] + tail["items"] == inbox["items"]
    target = inbox["items"][0]["id"]
    for _ in range(2):
        data(learner.post(f"{BELL}/{target}/read"))
    assert data(learner.get(BELL))["unreadCount"] == len(expected)-1
    data(learner.post(BELL + "/read-all"))
    assert data(learner.get(BELL)) == {"items":[], "unreadCount":0, "nextCursor":None}


def test_independent_homework_notifications_are_atomic_private_and_learning_round_scoped(people, monkeypatch):
    import journey_api.academy_homework_routes as routes

    owner, _, learner, uid = people
    course = make_course(owner)
    work = work_for(course,scope="selected",learnerIds=[str(uid)])
    data(owner.post(STAFF, json=dict(action="save",intent="publish",work=work)))
    submit = dict(action="submit", id=work["id"], revision=0, text="我的作答")
    def fail_after_notice(*args, **kwargs):
        raise ApiError(409, "TEST_ROLLBACK", "回滚本次提交")
    with monkeypatch.context() as rollback:
        rollback.setattr(routes, "audit", fail_after_notice)
        assert learner.post(LEARNER,json=submit).status_code == 409
    assert data(learner.get(BELL))["unreadCount"] == 0
    assert data(learner.get(LEARNER))["works"][0]["submission"] is None
    with ThreadPoolExecutor(max_workers=2) as pool:
        concurrent = [pool.submit(learner.post,LEARNER,json=submit) for _ in range(2)]
    for result in concurrent:
        data(result.result())
    notice, = data(learner.get(BELL))["items"]
    assert (notice["eventType"],notice["workId"],notice["chapterId"]) == ("SUBMITTED",work["id"],"ch")
    assert notice["courseId"] == course["id"] and "assessmentId" not in notice
    with SessionLocal.begin() as db:
        org = db.get(User,uid).organization_id
        other_org = uuid.uuid4()
        db.add(Organization(id=other_org,name="其他机构"))
    for organization in [org, other_org]:
        other, _ = identity(organization, Role.LEARNER, "学员")
        assert data(other.get(BELL))["unreadCount"] == 0
        assert other.post(f'{BELL}/{notice["id"]}/read').status_code == 404
        assert other.get(BELL, params={"cursor":notice["id"]}).status_code == 404
    common = dict(id=work["id"],learnerId=str(uid))
    for _ in range(2):
        data(owner.post(STAFF,json=dict(common, action="grade", revision=1, decision="return", feedback="请补上附件")))
    data(learner.post(LEARNER,json=dict(submit,revision=2,text="已补交")))
    for _ in range(2):
        data(owner.post(STAFF,json=dict(common, action="grade", revision=3, decision="pass", feedback="附件完整")))
        data(owner.post(STAFF,json=dict(common, action="award", revision=4, approvedXp=8, feedback="核准通过")))
    notices = data(learner.get(BELL))["items"]
    assert [n["eventType"] for n in notices] == ["XP_APPROVED","APPROVED","SUBMITTED","RETURNED","SUBMITTED"]
    assert notices[0]["awardedXp"] == 8 and notices[0]["feedback"] == "核准通过" and notices[-2]["feedback"] == "请补上附件"
    with SessionLocal.begin() as db:
        apply_progress_reset(db,org,uid,progress_plan(db,org,uid,lock=True))
    assert data(learner.get(BELL))["items"] == []
    data(learner.post(LEARNER,json=submit))
    data(owner.post(STAFF,json=dict(common,action="grade",revision=1,decision="pass",feedback="重新学习后通过")))
    fresh = data(learner.get(BELL))["items"]
    assert len(fresh)==2 and fresh[0]["feedback"] == "重新学习后通过"
    assert {n["id"] for n in fresh}.isdisjoint(n["id"] for n in notices)
