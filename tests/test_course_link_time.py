from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from journey_api import course_link_time
from journey_api.db import SessionLocal
from journey_api.models import Role, User
from test_course_workspace import OPS, ME, data, draft, identity, people


def test_long_external_lesson_continues_while_heartbeats_arrive():
    start = datetime(2026, 12, 2, 10, tzinfo=UTC)
    timer = SimpleNamespace(started_at=start, last_seen_at=start, elapsed_ms=0, active=True)
    for tick in range(1, 481):
        course_link_time.checkpoint(timer, start + timedelta(seconds=tick * 15), stop=False)
    assert timer.active
    assert timer.elapsed_ms == 2 * 60 * 60 * 1000
    course_link_time.checkpoint(timer, start + timedelta(hours=2, seconds=4), stop=True)
    assert not timer.active
    assert timer.elapsed_ms == (2 * 60 * 60 + 4) * 1000


@pytest.mark.parametrize("scope", ["academy", "village", "legacy"])
def test_reading_intervals_roster_and_reload(people, monkeypatch, scope):
    staff, _admin, student, uid = people
    with SessionLocal() as db:
        org = db.get(User, uid).organization_id
    other, other_id = identity(org, Role.LEARNER, "同名学员")
    report_url = OPS + ("?camp=village" if scope == "village" else "")
    if scope == "legacy":
        item = data(staff.post("/api/v1/ops/academy/courses", json=dict(type="link",
            title="外链示例", summary="学习外部材料", minutes=45, url="https://example.com/unit", tags=[])))
        live, mid = "/api/v1/me/academy", "link"
    else:
        body = dict(action="saveCourse", course={**draft(reviewer=staff), "required": scope == "village"}, intent="publish")
        item = data(staff.post(report_url, json=body))["courses"][0]
        live, mid = ME + "?camp=" + scope, "m1"
    def details():
        return next(c for c in data(student.get(live))["courses"] if c["id"] == item["id"])
    original = details()
    t = datetime(2026, 12, 2, 10, tzinfo=UTC)
    monkeypatch.setattr(course_link_time, "clock", lambda: t)
    first, second = str(uuid4()), str(uuid4())
    def send(action, session_id, account=student, **extra):
        return account.post("/api/v1/me/course-link-time", json=dict(scope=scope, courseId=item["id"],
            revision=original["revision"], materialId=mid, sessionId=session_id, action=action, **extra))
    assert data(send("start", first)) == {"active": True, "seconds": 0}
    t += timedelta(seconds=13)
    assert data(send("heartbeat", first))["seconds"] == 13
    assert data(send("heartbeat", first))["seconds"] == 13
    assert send("stop", first, other).status_code == 404
    t += timedelta(seconds=2)
    assert data(send("start", second))["seconds"] == 15
    t += timedelta(seconds=4)
    assert data(send("heartbeat", first)) == {"active": False, "seconds": 15}
    assert data(send("stop", second)) == {"active": False, "seconds": 19}
    assert data(send("start", second))["active"] is False
    assert details()["linkSecondsById"] == {mid: 19}
    rows = {r["learnerId"]:r for r in data(staff.get(report_url))["progress"] if r["courseId"] == item["id"]}
    assert rows[str(uid)]["studyStatus"] == "learning"
    assert rows[str(uid)]["studySeconds"] == rows[str(uid)]["linkStudySeconds"] == 19
    assert rows[str(other_id)]["studyStatus"] == "not_started" and rows[str(other_id)]["studySeconds"] == 0
    third = str(uuid4())
    data(send("start", third))
    t += timedelta(hours=1)
    assert data(send("heartbeat", third)) == {"active": False, "seconds": 19}
    if scope == "legacy":
        data(student.post(f'{live}/courses/{item["id"]}/progress', json=dict(seconds=0, duration=2700, completed=True)))
        row = next(r for r in data(staff.get(report_url))["progress"] if r["learnerId"] == str(uid))
        assert row["studyStatus"] == "completed" and details()["studySeconds"] == 19
