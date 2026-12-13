import runpy
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from journey_api.course_learning import new_state
from journey_api.course_workspace_models import CourseStudyAward, CourseStudyRecord
from journey_api.db import SessionLocal
from journey_api.models import Organization, Role, User
from test_academy_homework import LEARNER, STAFF, work_for
from test_course_workspace import ME, OPS, data, draft, identity, people


FINAL = "/api/v1/ops/course-completions"


def publish_course(owner, *, tasks=(), xp=30):
    raw = draft(title="整课终审验证")
    raw["rewardXp"] = xp
    raw["materials"].append(dict(id="m2", title="第二份资料", kind="link", url="https://example.test/two"))
    chapter = raw["chapters"][0]
    chapter["sections"][0]["materialIds"].append("m2")
    chapter["assessments"] = list(tasks)
    return data(owner.post(OPS, json=dict(action="saveCourse", course=raw, intent="publish")))["courses"][0]


def approval_payload(row):
    return {k: row[k] for k in ("courseId", "learnerId", "revision", "reviewKey")}


def series_awards(course_id, user_id):
    with SessionLocal() as db:
        return list(db.scalars(select(CourseStudyAward.xp).where(CourseStudyAward.user_id == user_id,
            CourseStudyAward.course_id == UUID(course_id), CourseStudyAward.award_key == "series-completion")))


def test_only_super_admin_finalizes_after_all_personal_assignments_and_materials(people):
    owner, ordinary, student, uid = people
    reviewer = data(owner.get(OPS))["actorId"]
    course = publish_course(owner, tasks=[dict(id="q", prompt="复述要点", xp=0, reviewerId=reviewer)])
    with SessionLocal() as db:
        org = db.get(User, uid).organization_id
    _, peer_id = identity(org, Role.LEARNER, "同班学员")
    works = []
    for title, recipient in [("练习一", uid), ("练习二", uid), ("另一名学员的练习", peer_id)]:
        work = work_for(course, scope="selected", title=title, learnerIds=[str(recipient)], xp=4)
        data(owner.post(STAFF, json=dict(action="save", work=work, intent="publish")))
        works.append(work)

    command = dict(id=course["id"], revision=course["learningRevision"])
    assert data(owner.get(FINAL))["entries"] == []
    for mid in ("m1", "m2"):
        data(student.post(ME, json=dict(command, command="readMaterial", materialId=mid)))
        assert data(owner.get(FINAL))["entries"] == []
    submitted = data(student.post(ME, json=dict(command, command="assessment", chapterId="ch",
        assessmentId="q", submissionRevision=0, text="章节回答")))
    sub = submitted["chapterProgress"]["ch"]["assessments"]["q"]
    data(owner.post(STAFF, json=dict(action="gradeChapter", decision="pass", courseId=course["id"],
        learnerId=str(uid), courseRevision=command["revision"], chapterId="ch", assessmentId="q",
        submissionId=sub["id"], revision=sub["revision"])))
    assert data(student.get(ME))["courses"][0]["completionStatus"] == "assignments"
    for index, work in enumerate(works[:2]):
        data(student.post(LEARNER, json=dict(action="submit", id=work["id"], revision=0, text="回答")))
        grade = dict(id=work["id"], learnerId=str(uid))
        data(owner.post(STAFF, json=dict(grade, action="grade", revision=1, decision="pass")))
        if index == 0:
            assert not data(owner.get(FINAL))["entries"]
        assert owner.post(STAFF, json=dict(grade, action="award", revision=2, approvedXp=3)).status_code == 409

    learner_view = data(student.get(ME))["courses"][0]
    assert not learner_view["completed"] and learner_view["completionStatus"] == "pending"
    assert series_awards(course["id"], uid) == []
    [pending] = data(owner.get(FINAL))["entries"]
    assert (pending["learnerId"],pending["status"],pending["materialCount"],pending["assignmentCount"]) == (str(uid),"pending",2,3)
    assert ordinary.get(FINAL).status_code == ordinary.post(FINAL,json=approval_payload(pending)).status_code == 403
    other_org = uuid4()
    with SessionLocal.begin() as db:
        db.add(Organization(id=other_org,name="其他组织"))
    foreign, _ = identity(other_org, Role.REVIEWER,"其他组织负责人","super_admin")
    assert data(foreign.get(FINAL))["entries"] == []
    assert foreign.post(FINAL,json=approval_payload(pending)).status_code in (403,404)
    for _ in range(2):
        data(owner.post(FINAL,json=approval_payload(pending)))
    assert series_awards(course["id"], uid) == [30]
    approved = data(student.get(ME))["courses"][0]
    assert approved["completed"] and approved["completionStatus"] == "approved"


@pytest.mark.parametrize("xp", [0, 12])
def test_historical_study_without_series_credit_enters_final_review(people, xp):
    owner, _, student, uid = people
    course = publish_course(owner, xp=xp)
    state = new_state()
    state.update(opened=["m1","m2"], updatedAt="2026-01-02T12:00:00+00:00")
    with SessionLocal.begin() as db:
        db.add(CourseStudyRecord(course_id=UUID(course["id"]),user_id=uid,
            revision=course["learningRevision"],state=state))
    assert not data(student.get(ME))["courses"][0]["completed"]
    [row] = data(owner.get(FINAL))["entries"]
    assert row["status"] == "pending" and row["rewardXp"] == xp
    assert not series_awards(course["id"], uid)
    for _ in range(2):
        data(owner.post(FINAL,json=approval_payload(row)))
    final = data(student.get(ME))["courses"][0]
    assert final["completed"] and final["completionStatus"] == "approved"
    assert sum(series_awards(course["id"], uid)) == xp


def test_new_personal_assignment_invalidates_an_open_terminal_review(people):
    owner, _, learner, uid = people
    course = publish_course(owner)
    for mid in ("m1","m2"):
        data(learner.post(ME,json=dict(command="readMaterial",id=course["id"],revision=course["learningRevision"],materialId=mid)))
    [pending] = data(owner.get(FINAL))["entries"]
    work = work_for(course, scope="selected", learnerIds=[str(uid)], xp=0)
    data(owner.post(STAFF,json=dict(action="save",intent="publish",work=work)))
    assert owner.post(FINAL,json=approval_payload(pending)).status_code == 409
    assert data(owner.get(FINAL))["entries"] == [] and not series_awards(course["id"],uid)
    data(learner.post(LEARNER,json=dict(action="submit",id=work["id"],revision=0,text="补充答案")))
    data(owner.post(STAFF,json=dict(action="grade",id=work["id"],learnerId=str(uid),revision=1,decision="pass")))
    [updated] = data(owner.get(FINAL))["entries"]
    assert updated["assignmentCount"] == 1
    assert owner.post(FINAL,json={**approval_payload(updated), "reviewKey":"stale"}).status_code == 409
    data(owner.post(FINAL,json=approval_payload(updated)))
    assert series_awards(course["id"],uid) == [30]


def test_migration_preserves_paid_completed_records_without_approving_unearned_results(people, monkeypatch):
    from alembic import op

    owner, _, _, finished = people
    course = publish_course(owner, xp=11)
    course_id, revision = UUID(course["id"]), course["learningRevision"]
    with SessionLocal() as db:
        org = db.get(User,finished).organization_id
    _, partial = identity(org, Role.LEARNER, "只学了一部分")
    _, unpaid = identity(org, Role.LEARNER, "学完但尚未领经验")
    migration = runpy.run_path(str(Path(__file__).resolve().parents[1] / "migrations/versions/0071_academy_completion_review.py"))
    with SessionLocal() as db:
        for user_id, opened, paid in [(finished,["m1","m2"],True),(partial,["m1"],True),(unpaid,["m1","m2"],False)]:
            db.add(CourseStudyRecord(course_id=course_id,user_id=user_id,revision=revision,
                   state={**new_state(),"opened":opened}))
            if paid:
                db.add(CourseStudyAward(organization_id=org,user_id=user_id,course_id=course_id,scope="academy",
                    award_key="series-completion",title="旧课程奖励",xp=11))
        db.flush()
        monkeypatch.setattr(op,"get_bind",lambda:db.connection())
        migration["upgrade"]()
        db.expire_all()
        old = db.get(CourseStudyRecord,(course_id,finished,revision)).state["completionReview"]
        assert old["legacy"] and old["awardedXp"] == 11
        for uid in (partial,unpaid):
            assert "completionReview" not in db.get(CourseStudyRecord,(course_id,uid,revision)).state


def test_course_completion_xp_and_village_course_xp_deliver_learner_notifications(people):
    owner, _, learner, uid = people
    bell = "/api/v1/me/notifications"

    # 1. AI Academy course completion approval delivers an unread EXPERIENCE notification.
    academy_course = publish_course(owner, xp=30)
    for mid in ("m1", "m2"):
        data(learner.post(ME, json=dict(
            command="readMaterial", id=academy_course["id"], revision=academy_course["learningRevision"], materialId=mid,
        )))
    assert data(learner.get(bell))["unreadCount"] == 0
    [pending] = data(owner.get(FINAL))["entries"]
    for _ in range(2):
        data(owner.post(FINAL, json=approval_payload(pending)))
    inbox = data(learner.get(bell))
    assert inbox["unreadCount"] == 1
    [notice] = inbox["items"]
    assert notice["source"] == "EXPERIENCE"
    assert notice["eventType"] == "XP_CREDITED"
    assert notice["kind"] == "COURSE_XP"
    assert notice["batch"] == "AI 学院完课奖励"
    assert notice["taskTitle"] == academy_course["title"]
    assert notice["awardedXp"] == 30
    assert notice["issuerName"] == "负责人"
    data(learner.post(f"{bell}/{notice['id']}/read"))
    assert data(learner.get(bell))["unreadCount"] == 0

    # 2. Novice Village course completion delivers an unread EXPERIENCE notification automatically.
    village_raw = {**draft(title="新手村入职必修课"), "required": True, "rewardXp": 25}
    village_raw["chapters"][0]["homework"] = ""
    village_raw["chapters"][0]["homeworkXp"] = 0
    village_course = next(
        c for c in data(owner.post(OPS + "?camp=village", json=dict(action="saveCourse", course=village_raw, intent="publish")))["courses"]
        if c["title"] == "新手村入职必修课"
    )
    data(learner.post(ME + "?camp=village", json=dict(
        command="readMaterial", id=village_course["id"], revision=village_course["learningRevision"], materialId="m1",
    )))
    inbox2 = data(learner.get(bell))
    assert inbox2["unreadCount"] == 1
    [v_notice] = inbox2["items"]
    assert v_notice["source"] == "EXPERIENCE"
    assert v_notice["eventType"] == "XP_CREDITED"
    assert v_notice["kind"] == "COURSE_XP"
    assert v_notice["batch"] == "新手村完课奖励"
    assert v_notice["taskTitle"] == "新手村入职必修课"
    assert v_notice["awardedXp"] == 25
    data(learner.post(bell + "/read-all"))
    assert data(learner.get(bell))["unreadCount"] == 0

    # 3. 0-XP course completion never creates a zero-amount notification.
    zero_course = publish_course(owner, xp=0)
    for mid in ("m1", "m2"):
        data(learner.post(ME, json=dict(
            command="readMaterial", id=zero_course["id"], revision=zero_course["learningRevision"], materialId=mid,
        )))
    [zero_pending] = [e for e in data(owner.get(FINAL))["entries"] if e["courseId"] == zero_course["id"]]
    data(owner.post(FINAL, json=approval_payload(zero_pending)))
    assert data(learner.get(bell))["unreadCount"] == 0
