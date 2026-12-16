"""Academy video playback is tied to a published material and to actual play time."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pytest

from journey_api import academy_bilibili, course_link_time, course_watch
from journey_api.academy_routes import now
from journey_api.db import SessionLocal
from journey_api.models import Role, User
from test_course_workspace import ME, OPS, data, draft, identity, people  # noqa: F401

PLAY = "/api/v1/me/academy/bilibili-playback"
TIMER = "/api/v1/me/course-link-time"
BILI = "https://www.bilibili.com/video/BV1NGVo6BEgu/?p=2"
CDN = "https://edge.bilivideo.com/media.mp4"
EPISODES = [dict(index=p, page=p, bvid="BV1NGVo6BEgu", aid="10", cid=str(100 + p),
                 title=f"第 {p} 集", durationSeconds=460) for p in (1, 2)]


def publish(owner, *, video=False):
    raw = draft(reviewer=owner, video=video)
    if not video:
        raw["materials"][0]["url"] = BILI
    raw["chapters"][0]["requiredSeconds"] = 1800
    return data(owner.post(OPS, json=dict(action="saveCourse", intent="publish", course=raw)))["courses"][0]


def test_only_published_course_episode_is_resolved(people, monkeypatch):
    owner, _, student, _uid = people
    course = publish(owner)
    params = dict(courseId=course["id"], scope="academy", revision=course["learningRevision"], materialId="m1")
    resolved = []

    def episodes(bvid, aid):
        assert bvid == "BV1NGVo6BEgu" and aid == ""
        return dict(mode="pages", episodes=EPISODES)

    def sources(episode):
        resolved.append(episode["cid"])
        return [CDN]

    monkeypatch.setattr(academy_bilibili, "resolve_bilibili_episodes", episodes)
    monkeypatch.setattr(academy_bilibili, "public_sources", sources)
    assert data(student.get(PLAY, params=params)) == dict(mode="pages", episodes=EPISODES, index=2, sources=[CDN])
    assert data(student.get(PLAY, params={**params, "episode": 1, "bvid": "BV1xx411c7mD"}))["index"] == 1
    assert student.get(PLAY, params={**params, "materialId": "unknown"}).status_code == 404
    assert student.get(PLAY, params={**params, "revision": 99}).status_code == 409
    assert student.get(PLAY, params={**params, "episode": 3}).status_code == 404
    assert student.get(PLAY, params={**params, "scope": "village"}).status_code == 422
    assert resolved == ["102", "101"]


def test_public_playback_has_no_credentials_and_rejects_previews_and_untrusted_urls(monkeypatch):
    item = dict(url=CDN, length=459802, backup_url=[
        CDN, "http://b.bilivideo.cn/video.mp4", "https://edge.bilivideo.com.evil.example/stream",
        "https://name@edge.bilivideo.com/private",
    ])
    stream = dict(format="mp4", durl=[item])

    def upstream(url, headers, timeout):
        assert url.startswith("https://api.bilibili.com/x/player/playurl?") and "cid=101" in url
        assert set(headers) == {"User-Agent", "Accept"}
        return 200, json.dumps(dict(code=0, data=stream))

    monkeypatch.setattr(academy_bilibili, "_http_get", upstream)
    assert academy_bilibili.public_sources(EPISODES[0]) == [CDN, "https://b.bilivideo.cn/video.mp4"]
    for change in (dict(is_preview=1), dict(need_pay=1), dict(format="dash"),
                   dict(durl=[{**item, "length": 5000}]), dict(durl=[item, item]),
                   dict(durl=[dict(url="https://example.com/other", length=460000)])):
        stream = dict(format="mp4", durl=[item]) | change
        assert academy_bilibili.public_sources(EPISODES[0]) == []
    assert academy_bilibili.video_reference(BILI) == ("BV1NGVo6BEgu", "", 2, "")
    assert academy_bilibili.video_reference("https://example.org/video/BV1NGVo6BEgu") is None
    assert academy_bilibili.video_reference("https://user@www.bilibili.com/video/BV1NGVo6BEgu") is None


def test_pausing_seeking_and_abandoned_playback_do_not_credit_gaps(people, monkeypatch):
    owner, _, student, uid = people
    course = publish(owner)
    command = dict(scope="academy", courseId=course["id"], revision=course["learningRevision"], materialId="m1")
    stamp = now()
    monkeypatch.setattr(course_link_time, "clock", lambda: stamp)

    def send(action, token, played):
        return data(student.post(TIMER, json=dict(**command, action=action, sessionId=token, playedMs=played)))

    a, b, c = [str(uuid4()) for _ in range(3)]
    assert student.post(TIMER, json=dict(**command, action="start", sessionId=a)).status_code == 409
    assert send("start", a, 0)["totalMs"] == 0
    stamp += timedelta(seconds=10)
    assert student.post(TIMER, json=dict(**command, action="heartbeat", sessionId=a)).status_code == 409
    assert send("heartbeat", a, 4500)["totalMs"] == 4500
    stamp += timedelta(seconds=4)
    assert send("stop", a, 4500) == dict(active=False, totalMs=4500, sessionMs=4500, seconds=4)
    stamp += timedelta(seconds=30)
    assert send("stop", a, 14500)["totalMs"] == 4500
    assert send("start", b, 0)["totalMs"] == 4500
    stamp += timedelta(seconds=2)
    assert send("heartbeat", b, 9000)["totalMs"] == 6500
    stamp += timedelta(seconds=20)
    assert send("start", c, 0)["totalMs"] == 6500
    stamp += timedelta(milliseconds=1500)
    assert send("stop", c, 1500)["seconds"] == 8
    [view] = data(student.get(ME))["courses"]
    assert view["linkSecondsById"] == {"m1": 8}
    row = next(r for r in data(owner.get(OPS))["progress"] if r["learnerId"] == str(uid))
    assert row["linkStudySeconds"] == row["studySeconds"] == 8


def test_changing_speed_separates_study_time_from_coverage_and_cannot_skip(people, monkeypatch):
    owner, _, student, _ = people
    course = publish(owner, video=True)
    path = f"{ME}/{course['id']}/watch/m1?revision={course['learningRevision']}"
    stamp = now()
    monkeypatch.setattr(course_watch, "now", lambda: stamp)
    start = dict(action="start", position=0, duration=100)
    for invalid in [3, 0, True, "2"]:
        assert student.post(path, json=dict(**start, playbackRate=invalid)).status_code >= 400
    token = data(student.post(path, json=dict(**start, playbackRate=2)))["sessionId"]

    def save(at, rate, action="progress"):
        return student.post(path, json=dict(action=action, position=at, sessionId=token, playbackRate=rate))

    stamp += timedelta(seconds=4)
    first = data(save(8, 0.5))
    assert first["watchedSeconds"] == 8 and first["studySeconds"] == pytest.approx(4)
    stamp += timedelta(seconds=4)
    assert save(16, 2).status_code == 409
    paused = data(save(10, 0.5, "pause"))
    assert paused["watchedSeconds"] == 10 and paused["studySeconds"] == pytest.approx(8)
    stamp += timedelta(seconds=80)
    assert data(student.get(path))["studySeconds"] == pytest.approx(8)
    token = data(student.post(path, json=dict(action="start", position=10, duration=100, playbackRate=2)))["sessionId"]
    for pos in (30, 50, 70, 90, 100):
        stamp += timedelta(seconds=5 if pos == 100 else 10)
        result = data(save(pos, 2, "complete" if pos == 100 else "progress"))
    assert result["completed"] and result["watchedSeconds"] == 100
    assert result["studySeconds"] == pytest.approx(53)
    [summary] = data(student.get(ME))["courses"]
    assert summary["studySeconds"] == 53 and not summary["completed"]
    token = data(student.post(path, json=dict(action="start", position=0, duration=100, playbackRate=1.5)))["sessionId"]
    stamp += timedelta(seconds=4)
    replay = data(save(6, 1.5, "pause"))
    assert replay["completed"] and replay["watchedSeconds"] == 100
    assert replay["studySeconds"] == pytest.approx(57)


def test_concurrent_first_play_and_material_open_use_consistent_lock_order(people):
    owner, _, _, uid = people
    course = publish(owner)
    with SessionLocal() as db:
        org = db.get(User, uid).organization_id
    target = dict(revision=course["learningRevision"], materialId="m1")
    with ThreadPoolExecutor(max_workers=2) as pool:
        for index in range(6):
            student, _ = identity(org, Role.LEARNER, f"新学员 {index}")
            barrier = Barrier(2, timeout=10)

            def submit(path, body):
                barrier.wait()
                return data(student.post(path, json={**target, **body}))

            opening = pool.submit(submit, ME, dict(id=course["id"], command="readMaterial"))
            timing = pool.submit(submit, TIMER, dict(courseId=course["id"], scope="academy",
                                 sessionId=str(uuid4()), action="start", playedMs=0))
            assert opening.result(timeout=20)["openedMaterialIds"] == ["m1"]
            assert timing.result(timeout=20)["active"]
            [view] = data(student.get(ME))["courses"]
            assert view["openedMaterialIds"] == ["m1"] and view["studySeconds"] == 0
