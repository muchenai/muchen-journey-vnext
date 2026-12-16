"""An Academy course edit must preserve each learner's work and earned credit."""
from copy import deepcopy
from datetime import timedelta
from uuid import uuid4

import pytest

from journey_api.academy_routes import now
from journey_api.models import Role
from test_academy_homework import STAFF
from test_academy_results import configure, form_links, source, sync
from test_course_completion_reviews import FINAL, approval_payload, publish_course, series_awards
from test_course_workspace import ME, OPS, approve_completion, data, draft, identity, people


def publish(owner, author, course):
    [saved] = data(author.post(OPS, json=dict(action="saveCourse", course=course, intent="publish")))["courses"]
    if author is not owner:
        assert saved["status"] == "pending"
        review = dict(action="reviewCourse", decision="approve", id=saved["id"], revision=saved["revision"])
        [saved] = data(owner.post(OPS, json=review))["courses"]
    assert saved["status"] == "published"
    return saved


def learn(learner, course, command, **payload):
    return data(learner.post(ME, json=dict(id=course["id"], revision=course["learningRevision"],
                                           command=command, **payload)))


def review(owner, uid, assessment, decision="pass", feedback=""):
    entries = data(owner.get(STAFF))["chapterReviews"]
    entry = next(e for e in entries if e["learnerId"] == str(uid) and e["assessmentId"] == assessment)
    sub = entry["submission"]
    request = {k: entry[k] for k in ("courseId", "courseRevision", "chapterId", "assessmentId", "learnerId")}
    data(owner.post(STAFF, json=dict(request, action="gradeChapter", decision=decision, feedback=feedback,
                                     submissionId=sub["id"], revision=sub["revision"])))


def study_materials(learner, course, monkeypatch, video_seconds):
    stamp = now()
    monkeypatch.setattr("journey_api.course_link_time.clock", lambda: stamp)
    monkeypatch.setattr("journey_api.course_watch.now", lambda: stamp)
    learn(learner, course, "readMaterial", materialId="m1")
    timer = dict(scope="academy", courseId=course["id"], revision=course["learningRevision"],
                 materialId="m1", sessionId=str(uuid4()))
    path = "/api/v1/me/course-link-time"
    data(learner.post(path, json=dict(timer, action="start")))
    stamp += timedelta(seconds=18)
    assert data(learner.post(path, json=dict(timer, action="stop")))["seconds"] == 18
    watch = f"{ME}/{course['id']}/watch/video?revision={course['learningRevision']}"
    session = data(learner.post(watch, json=dict(action="start", duration=10, position=0)))
    stamp += timedelta(seconds=video_seconds)
    action = "complete" if video_seconds == 10 else "pause"
    data(learner.post(watch, json=dict(action=action, sessionId=session["sessionId"], position=video_seconds)))


def two_chapters():
    course = draft(title="初始课程")
    course["chapters"][0]["assessments"] = [
        dict(id="quiz", prompt="完成测验", **form_links()),
        dict(id="written", prompt="提交实践案例"),
    ]
    course["materials"].append(dict(id="video", kind="video", title="视频", durationSeconds=10,
                                    url="https://example.test/video"))
    course["chapters"].append(dict(id="second", title="第二章", assessments=[],
                                   sections=[dict(id="lesson", title="观看", materialIds=["video"])]))
    return course


@pytest.mark.parametrize("via_review", [False, True])
@pytest.mark.parametrize("completed", [False, True])
def test_edited_course_keeps_progress_form_results_written_feedback_and_credit(people, monkeypatch, via_review, completed):
    owner, teacher, learner, uid = people
    author = teacher if via_review else owner
    settings, open_id = configure(uid)
    course = publish(owner, author, two_chapters())
    video_seconds = 10 if completed else 4
    study_materials(learner, course, monkeypatch, video_seconds)
    assert sync(settings, source(open_id))["updated"] == 1
    written = dict(chapterId="ch", assessmentId="written")
    learn(learner, course, "assessment", **written, text="初稿", files=[dict(name="初稿.txt", data="YWJj")])
    review(owner, uid, "written", decision="return", feedback="请补充实施步骤")
    feedback_path = f"/api/v1/me/academy-results/{course['id']}"

    def answers():
        return {r["id"]: r for r in data(learner.get(feedback_path))["rows"]}

    returned = answers()["ch/written"]["submission"]
    learn(learner, course, "assessment", **written, text="补充实施步骤后的作业", submissionRevision=returned["revision"])
    if completed:
        review(owner, uid, "written", feedback="步骤完整")
        approve_completion(owner, course["id"], uid)
    before = answers()
    assert before["ch/quiz"]["submission"]["feishuResult"]["result"] == "及格"
    assert before["ch/written"]["submission"]["status"] == ("passed" if completed else "submitted")
    assert before["ch/written"]["history"][0]["feedback"] == "请补充实施步骤"
    # One read, one passed quiz, 40% of a video and an ungraded answer give 60%.
    expected = 100 if completed else 60
    assert data(learner.get(ME))["courses"][0]["progress"] == expected

    changed = deepcopy(course)
    changed.update(title="改名后的课程", summary="更新后的简介")
    changed["materials"][0].update(title="新版讲义", url="https://example.test/revised")
    changed["materials"][1].update(title="新版视频", url="https://example.test/revised-video")
    quiz, assignment = changed["chapters"][0]["assessments"]
    quiz.update(form_links("新版测验", "shrcnRevised"))
    assignment["prompt"] = "补充两条实践案例"
    changed["chapters"].reverse()
    [saved] = data(author.post(OPS, json=dict(action="saveCourse", course=changed, intent="draft")))["courses"]
    [still_live] = data(learner.get(ME))["courses"]
    assert still_live["title"] == course["title"] and still_live["progress"] == expected
    publish(owner, author, saved)

    [current] = data(learner.get(ME))["courses"]
    assert current["title"] == changed["title"] and current["summary"] == changed["summary"]
    assert [ch["id"] for ch in current["chapters"]] == ["second", "ch"]
    assert current["progress"] == expected and current["completed"] is completed
    assert current["openedMaterialIds"] == ["m1"] and current["linkSecondsById"] == {"m1": 18}
    video = current["videoProgressById"]["video"]
    assert video["watchedSeconds"] == video["positionSeconds"] == video_seconds
    assert video["completed"] is completed
    after = answers()
    assert after["ch/written"]["title"] == assignment["prompt"]
    for key in before:
        assert after[key]["submission"] == before[key]["submission"]
        assert after[key]["history"] == before[key]["history"]
    old_file = returned["files"][0]["id"]
    assert learner.get(f"/api/v1/me/course-answers/{old_file}").content == b"abc"
    assert owner.get(f"{OPS}/course-answers/{old_file}").content == b"abc"

    staff = data(owner.get(OPS))
    [report] = staff["progress"]
    assert report["percent"] == expected and report["studySeconds"] == video_seconds + 18
    [roster] = staff["learnerRosterDetails"]
    assert {i["percent"] for i in roster["items"]} == {expected}
    assert next(i for i in roster["items"] if i["isFeishu"])["gradeStatus"] == "passed"
    assert next(i for i in roster["items"] if not i["isFeishu"])["attemptCount"] == 2
    if completed:
        [entry] = data(owner.get(FINAL))["entries"]
        assert entry["status"] == "approved"
        data(owner.post(FINAL, json=approval_payload(entry)))
        assert series_awards(course["id"], uid) == [course["rewardXp"]]
    else:
        assert data(owner.get(FINAL))["entries"] == [] and not series_awards(course["id"], uid)
        review(owner, uid, "written")


@pytest.mark.parametrize("via_review", [False, True])
def test_new_work_only_blocks_learners_who_had_not_completed_the_course(people, via_review):
    owner, teacher, done, done_id = people
    author = teacher if via_review else owner
    settings, _ = configure(done_id)
    active, active_id = identity(settings.feishu_learner_organization_id, Role.LEARNER, "仍在学习")
    fresh, _ = identity(settings.feishu_learner_organization_id, Role.LEARNER, "尚未学习")
    course = publish(owner, author, draft())
    for learner in (done, active):
        learn(learner, course, "readMaterial", materialId="m1")
        learn(learner, course, "assessment", chapterId="ch", assessmentId="homework", text="已有作答")
    review(owner, done_id, "homework")
    approve_completion(owner, course["id"], done_id)
    [receipt] = data(owner.get(FINAL))["entries"]

    changed = deepcopy(course)
    changed["chapters"][0]["assessments"].append(dict(id="new", prompt="新增练习"))
    updated = publish(owner, author, changed)
    [completed] = data(done.get(ME))["courses"]
    assert completed["progress"] == 100 and completed["completed"]
    assert completed["completionStatus"] == "approved"
    assert completed["requirementsPreserved"]
    assert "new" not in completed["chapterProgress"]["ch"]["assessments"]
    assert data(done.get(ME))["academyXp"] == receipt["awardedXp"] == course["rewardXp"]
    [current] = data(owner.get(FINAL))["entries"]
    assert current["status"] == "approved" and current["reviewedAt"] == receipt["reviewedAt"]
    assert data(fresh.get(ME))["courses"][0]["progress"] == 0
    [waiting] = data(active.get(ME))["courses"]
    assert waiting["progress"] == 50 and not waiting["completed"]
    assert waiting["chapterProgress"]["ch"]["assessments"]["homework"]["status"] == "submitted"

    review(owner, active_id, "homework")
    [ongoing] = data(active.get(ME))["courses"]
    tasks = ongoing["chapterProgress"]["ch"]["assessments"]
    assert tasks["homework"]["status"] == "passed" and tasks["homework"]["text"] == "已有作答"
    assert not tasks.get("new") and ongoing["openedMaterialIds"] == ["m1"]
    assert not ongoing["completed"] and 0 < ongoing["progress"] < 100
    assert all(e["learnerId"] != str(active_id) for e in data(owner.get(FINAL))["entries"])
    learn(active, updated, "assessment", chapterId="ch", assessmentId="new", text="完成新增练习")
    review(owner, active_id, "new")
    approve_completion(owner, course["id"], active_id)
    assert data(active.get(ME))["courses"][0]["completed"]
    for uid in (done_id, active_id):
        assert series_awards(course["id"], uid) == [course["rewardXp"]]


def test_replacing_only_a_form_link_preserves_pending_review_but_cannot_undo_reset(people):
    owner, _, learner, uid = people
    settings, open_id = configure(uid)
    course = publish_course(owner, tasks=[dict(id="q", prompt="测验", **form_links())])
    for mid in ("m1", "m2"):
        learn(learner, course, "readMaterial", materialId=mid)
    attempt = source(open_id, timestamp=int((now() - timedelta(minutes=1)).timestamp() * 1000))
    assert sync(settings, attempt)["updated"] == 1
    [pending] = data(owner.get(FINAL))["entries"]
    assert pending["status"] == "pending"
    course["chapters"][0]["assessments"][0].update(form_links(token="shrcnRevisedForm"))
    changed = publish(owner, owner, course)
    [current] = data(learner.get(ME))["courses"]
    assert current["completionStatus"] == "pending" and current["progress"] == 99
    assert set(current["openedMaterialIds"]) == {"m1", "m2"}
    [entry] = data(owner.get(FINAL))["entries"]
    assert entry["status"] == "pending" and entry["learnerId"] == str(uid)
    assert sync(settings, attempt)["updated"] == 0
    # Use the real admin endpoint, which also records the cutoff for historical grades.
    reset_path = f"/api/v1/review-admin/account-reset/accounts/{uid}"
    preview = data(owner.get(reset_path + "/preview"))
    assert data(owner.post(reset_path + "/reset", headers={"Idempotency-Key": str(uuid4())}, json=dict(
        confirmedAccountId=str(uid), previewToken=preview["previewToken"], sections=["courses"])))["reset"]
    changed["chapters"][0]["assessments"][0].update(form_links())
    publish(owner, owner, changed)
    assert sync(settings, attempt)["updated"] == 0
    [reset] = data(learner.get(ME))["courses"]
    assert reset["progress"] == 0 and not reset["openedMaterialIds"]
    assert not reset["chapterProgress"]["ch"]["assessments"]
    assert data(owner.get(FINAL))["entries"] == [] and not series_awards(course["id"], uid)


def test_unpublished_draft_and_changed_video_keep_progress_and_real_study_time(people, monkeypatch):
    owner, _, learner, uid = people
    course = draft(video=True)
    course["chapters"][0]["assessments"] = []
    course["materials"][0]["durationSeconds"] = 10
    live = publish(owner, owner, course)
    stamp = now()
    monkeypatch.setattr("journey_api.course_watch.now", lambda: stamp)
    path = f"{ME}/{live['id']}/watch/m1?revision={live['learningRevision']}"
    player = data(learner.post(path, json=dict(action="start", duration=10, position=0)))
    stamp += timedelta(seconds=6)
    data(learner.post(path, json=dict(action="progress", sessionId=player["sessionId"], position=6)))
    assert data(learner.get(ME))["courses"][0]["progress"] == 60

    edited = deepcopy(live)
    edited["materials"][0].update(url="https://example.test/longer", durationSeconds=20)
    edited["materials"].append(dict(id="extra", title="新增资料", kind="link", url="https://example.test/new"))
    edited["chapters"][0]["sections"][0]["materialIds"].append("extra")
    [saved] = data(owner.post(OPS, json=dict(action="saveCourse", course=edited, intent="draft")))["courses"]
    [retired] = data(owner.post(OPS, json=dict(action="unpublish", id=saved["id"],
                                               revision=saved["revision"])))["courses"]
    assert "_retiredLearning" not in retired
    assert not data(learner.get(ME))["courses"]
    updated = publish(owner, owner, retired)
    [view] = data(learner.get(ME))["courses"]
    assert view["progress"] == 60 and view["studySeconds"] == 6
    assert "extra" not in view["openedMaterialIds"]
    assert view["videoProgressById"]["m1"]["positionSeconds"] == 12
    assert learner.post(path, json=dict(action="progress", sessionId=player["sessionId"], position=7)).status_code == 409
    resumed = data(learner.post(path, json=dict(action="start", duration=20, position=12)))
    stamp += timedelta(seconds=8)
    data(learner.post(path, json=dict(action="complete", sessionId=resumed["sessionId"], position=20)))
    [view] = data(learner.get(ME))["courses"]
    assert view["studySeconds"] == 14 and view["completedVideoIds"] == ["m1"]
    assert view["progress"] == 60 and not view["completed"]
    assert not data(owner.get(FINAL))["entries"]
    learn(learner, updated, "readMaterial", materialId="extra")
    approve_completion(owner, updated["id"], uid)
    assert data(learner.get(ME))["courses"][0]["progress"] == 100


def test_switching_forms_does_not_replace_an_earned_pass_with_an_unrelated_historical_attempt(people):
    owner, _, learner, uid = people
    settings, open_id = configure(uid)
    course = publish_course(owner, tasks=[dict(id="q", prompt="测验", **form_links())])
    stamp = int((now() - timedelta(minutes=2)).timestamp() * 1000)
    original = source(open_id, timestamp=stamp, rid="recOriginal")
    assert sync(settings, original)["updated"] == 1
    course["chapters"][0]["assessments"][0].update(form_links("新版测验", "shrcnRevisedForm"))
    publish(owner, owner, course)
    historical = source(open_id, quiz="新版测验", result="不及格", timestamp=stamp + 1000, rid="recOldOther")
    assert sync(settings, historical)["updated"] == 0
    path = f"/api/v1/me/academy-results/{course['id']}"
    [row] = data(learner.get(path))["rows"]
    assert row["submission"]["status"] == "passed"
    assert row["submission"]["feishuResult"]["recordId"] == "recOriginal"
    fresh = source(open_id, quiz="新版测验", timestamp=int(now().timestamp() * 1000) + 1000, rid="recNewOther")
    assert sync(settings, fresh)["updated"] == 1
    [row] = data(learner.get(path))["rows"]
    assert row["submission"]["feishuResult"]["recordId"] == "recNewOther"
    assert row["history"][0]["feishuResult"]["recordId"] == "recOriginal"
