"""Only credit playback time supported by server timestamps and the active session."""

import math
import uuid
from copy import deepcopy

from journey_api.academy_routes import fail, now
from journey_api.course_learning import settle, study_record
from journey_api.course_workspace_models import CourseStudyRecord


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def watch(session, actor, row, material_id, revision, command):
    if row.live["learningRevision"] != revision:
        fail("课程内容已更新，请重新打开。", 409)
    media = next((m for m in row.live["materials"] if m["id"] == material_id and m["kind"] == "video"), None)
    if not media:
        fail("视频材料不存在。", 404)
    duration = media["durationSeconds"]
    record = (
        session.get(CourseStudyRecord, (row.id, actor.id, revision))
        if command is None
        else study_record(session, actor, row)
    )
    state = deepcopy(record.state) if record else {"watches": {}}
    entry = state["watches"].get(
        material_id,
        dict(
            durationSeconds=duration,
            watchedSeconds=0,
            positionSeconds=0,
            completed=False,
            updatedAt=None,
            session=None,
        ),
    )
    if command is None:
        return {k: v for k, v in entry.items() if k != "session"}
    position, action = command.get("position"), command.get("action")
    rate = command.get("playbackRate", 1)
    allowed_rates = (0.5, 0.75, 1, 1.25, 1.5, 2) if row.scope == "academy" else (1,)
    if not finite(rate) or rate not in allowed_rates:
        fail("播放倍速无效。")
    if not finite(position) or not 0 <= position <= duration + 1:
        fail("播放位置无效。")
    at = min(position, duration)
    stamp = now()
    clock = stamp.timestamp()
    if action == "start":
        state.pop("assignmentActivity", None)
        reported = command.get("duration")
        if not finite(reported) or abs(reported - duration) > 1:
            fail("视频时长发生变化，请联系管理员。", 409)
        if at > entry["watchedSeconds"] + 0.15:
            fail("只能从已学过的位置播放。", 409)
        entry["session"] = dict(
            id=str(uuid.uuid4()), last=clock, start=clock, frontier=entry["watchedSeconds"],
            position=at, rate=rate, mediaBudget=0,
        )
    elif action in ("progress", "pause", "complete"):
        active = entry["session"]
        if not active or active["id"] != command.get("sessionId"):
            fail("播放会话已结束，请重新开始。", 409)
        elapsed, whole = clock - active["last"], clock - active["start"]
        # A speed change applies only after its checkpoint. Never apply the new
        # rate to the whole session, or to the interval just reported.
        previous_rate = active.get("rate", 1)
        budget = active.get("mediaBudget", max(0, whole - elapsed)) + max(0, elapsed) * previous_rate
        if (
            elapsed > 15
            or at > max(active["position"], entry["watchedSeconds"]) + elapsed * previous_rate + 0.65
            or at > active["frontier"] + budget * 1.01 + 0.4
        ):
            fail("播放连接中断或进度跳跃，请从已保存位置继续。", 409)
        earned = min(at, active["frontier"] + budget * 1.005)
        previous = entry["watchedSeconds"]
        entry["watchedSeconds"] = max(earned, previous)
        if action == "complete":
            if at < duration - 0.1 or entry["watchedSeconds"] < duration - min(0.25, duration * 0.02):
                fail("视频尚未播放到结尾。", 409)
            entry.update(completed=True, watchedSeconds=duration)
        if row.scope == "academy" and "playbackRate" in command:
            # Replaying a completed video counts towards a chapter's minimum
            # time, without increasing coverage. Rewinding itself earns nothing.
            movement = at - active["position"]
            if movement < 0 or movement > max(0, elapsed) * previous_rate + 0.65:
                movement = 0
            start_time = active.setdefault("studyStart", entry.get("studySeconds", previous))
            active["played"] = active.get("played", 0) + movement / previous_rate
            entry["studySeconds"] = start_time + min(max(0, whole), active["played"])
        elif "studySeconds" in entry or previous_rate != 1:
            # Clients without speed controls retain the original coverage rule.
            entry["studySeconds"] = entry.get("studySeconds", previous) + (
                entry["watchedSeconds"] - previous
            ) / previous_rate
        active.update(position=at, last=clock, mediaBudget=budget, rate=rate)
        if action != "progress":
            entry["session"] = None
    else:
        fail("进度指令无效。")
    entry["positionSeconds"] = min(at, entry["watchedSeconds"])
    state["updatedAt"] = entry["updatedAt"] = stamp.isoformat()
    state["watches"][material_id] = entry
    record.state = state
    settle(session, actor, row, state)
    session.commit()
    return {
        **{k: v for k, v in entry.items() if k != "session"},
        "sessionId": entry["session"]["id"] if entry["session"] else None,
    }
