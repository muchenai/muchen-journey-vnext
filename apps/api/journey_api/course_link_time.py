"""Server-side elapsed time for reading external course resources."""
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, literal, select
from sqlalchemy.orm import Session

from journey_api.academy_routes import course_row, fail
from journey_api.auth import Actor, get_company_learner_actor
from journey_api.course_workspace_models import CourseLinkTimer as Timer
from journey_api.db import get_db
from journey_api.models import User
from journey_api.review_admin_routes import envelope

router = APIRouter(prefix="/api/v1/me/course-link-time")
MAX_GAP = timedelta(seconds=95)


def clock():
    return datetime.now(UTC)


class LinkTimeCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sessionId: UUID
    scope: Literal["academy", "village", "legacy"]
    courseId: UUID
    revision: int = Field(gt=0)
    materialId: str = Field(min_length=1, max_length=120)
    action: Literal["start", "heartbeat", "stop"]
    # Provided by the Academy media clock. Ordinary document timers are unchanged.
    playedMs: int | None = Field(default=None, strict=True, ge=0, le=2_000_000_000)


def check_target(session, actor, cmd):
    from journey_api.academy_bilibili import video_reference

    if cmd.scope == "legacy":
        row = course_row(session, actor, cmd.courseId, public=True)
        if row.kind == "video" and cmd.materialId == "video" and cmd.playedMs is not None:
            # Metadata edits keep the same video. A replacement has its own clock.
            cmd.materialId = f"video:{row.video_id}"
        elif row.kind not in ("link", "share") or cmd.materialId != "link":
            fail("请选择有效的外链课程。")
        media_timer = row.kind == "video" or bool(video_reference(row.content.get("url")))
        current_revision = row.revision
        workspace_row = None
    else:
        from journey_api.course_learning import access
        from journey_api.course_workspace_routes import lookup
        # Serialize JSON study-state updates with Academy publication and final review.
        workspace_row = lookup(session, actor, cmd.scope, cmd.courseId, live=True, lock=cmd.scope == "academy")
        access(session, actor, workspace_row)
        material = next((m for m in workspace_row.live["materials"] if m["id"] == cmd.materialId
                         and m["kind"] in ("link", "document") and not m.get("assetId")), None)
        if not material:
            fail("请选择有效的外链材料。")
        media_timer = cmd.scope == "academy" and bool(video_reference(material.get("url")))
        current_revision = workspace_row.live["learningRevision"]
    if current_revision != cmd.revision:
        fail("课程版本已更新，请重新打开学习材料。", 409)
    if media_timer != (cmd.playedMs is not None):
        fail("计时方式已更新，请刷新后重新打开学习材料。", 409)
    return workspace_row


def checkpoint(timer, at, *, stop, played_ms=None):
    if not timer.active:
        return
    at = max(at, timer.last_seen_at)
    gap = at - timer.last_seen_at
    # No heartbeat during a long disconnect or sleep: don't bill the missing interval.
    if gap <= MAX_GAP:
        if played_ms is None:
            timer.elapsed_ms += int(gap.total_seconds() * 1000)
        else:
            # Playback reports are cumulative within the interval. Never credit a
            # stalled media clock, a delayed stop request, or a duplicate checkpoint.
            bound = int((at - timer.started_at).total_seconds() * 1000)
            timer.elapsed_ms = max(timer.elapsed_ms, min(bound, played_ms))
    timer.last_seen_at = at
    timer.active = not (stop or gap > MAX_GAP)


def _is_embedded_video(session, timer):
    from journey_api.academy_bilibili import video_reference
    from journey_api.academy_models import AcademyCourse
    from journey_api.course_workspace_models import WorkspaceCourse

    if timer.scope == "legacy":
        if timer.material_id.startswith("video:"):
            return True
        row = session.get(AcademyCourse, timer.course_id)
        url = row.content.get("url") if row else None
    elif timer.scope == "academy":
        row = session.get(WorkspaceCourse, timer.course_id)
        url = next((m.get("url") for m in (row.live or {}).get("materials", ())
                    if m["id"] == timer.material_id), None) if row else None
    else:
        return False
    return bool(video_reference(url))


def carry_over_legacy_time(session, actor, cmd):
    """Transfer the old 1x bookmark once, before the first timed viewing."""
    from journey_api.academy_models import AcademyLearningRecord

    if session.scalar(select(Timer.id).where(
        Timer.organization_id == actor.organization_id, Timer.user_id == actor.id,
        Timer.scope == "legacy", Timer.course_id == cmd.courseId, Timer.material_id == cmd.materialId,
    ).limit(1)) is not None:
        return
    prior = session.get(AcademyLearningRecord, (actor.organization_id, actor.id, cmd.courseId))
    if prior and prior.seconds > 0:
        session.add(Timer(id=uuid4(), organization_id=actor.organization_id, user_id=actor.id,
                          scope="legacy", course_id=cmd.courseId, revision=cmd.revision,
                          material_id=cmd.materialId, started_at=prior.updated_at, last_seen_at=prior.updated_at,
                          elapsed_ms=min(2_000_000_000, int(prior.seconds * 1000)), active=False))


@router.post("")
def update_timer(cmd: LinkTimeCommand, request: Request, actor: Actor = Depends(get_company_learner_actor),
                 session: Session = Depends(get_db)):
    # Take the same course lock as readMaterial before serializing an account's
    # timers. Otherwise a concurrent first open can block on the user FK while
    # the timer waits for the course. NO KEY UPDATE permits those FK checks.
    workspace_row = check_target(session, actor, cmd)
    session.execute(select(User.id).where(User.id == actor.id, User.organization_id == actor.organization_id)
                    .with_for_update(key_share=True)).one()
    row = session.get(Timer, cmd.sessionId)
    owner = (actor.organization_id, actor.id, cmd.scope, cmd.courseId, cmd.revision, cmd.materialId)
    at = clock()
    if row:
        if (row.organization_id, row.user_id, row.scope, row.course_id, row.revision, row.material_id) != owner:
            fail("找不到此次学习计时。", 404)
        if cmd.action != "start":
            checkpoint(row, at, stop=cmd.action == "stop", played_ms=cmd.playedMs)
    elif cmd.action == "start":
        if cmd.scope == "legacy" and cmd.materialId.startswith("video:"):
            carry_over_legacy_time(session, actor, cmd)
        # At most one external resource may accrue time for an account.
        for previous in session.scalars(select(Timer).where(Timer.user_id == actor.id, Timer.active.is_(True))):
            # If the tab was closed before the stop was delivered, an old video
            # interval has no proof of playback beyond its last successful report.
            checkpoint(previous, at, stop=True,
                       played_ms=previous.elapsed_ms if _is_embedded_video(session, previous) else None)
        row = Timer(id=cmd.sessionId, organization_id=actor.organization_id, user_id=actor.id,
                    scope=cmd.scope, course_id=cmd.courseId, revision=cmd.revision, material_id=cmd.materialId,
                    started_at=at, last_seen_at=at, elapsed_ms=0, active=True)
        session.add(row)
    else:
        fail("此次计时尚未开始，请重新打开材料。", 409)
    session.flush()
    query = select(func.sum(Timer.elapsed_ms)).where(
        Timer.organization_id == actor.organization_id, Timer.user_id == actor.id,
        Timer.scope == cmd.scope, Timer.course_id == cmd.courseId, Timer.material_id == cmd.materialId)
    if cmd.scope != "legacy":
        query = query.where(Timer.revision == cmd.revision)
    total_ms = session.scalar(query)
    seconds = int(total_ms or 0) // 1000
    if workspace_row is not None:
        from copy import deepcopy
        from journey_api.course_learning import settle, study_record
        rec = study_record(session, actor, workspace_row)
        st = deepcopy(rec.state)
        link_sec = dict(st.get("linkSeconds") or {})
        if link_sec.get(cmd.materialId, 0) != seconds:
            link_sec[cmd.materialId] = seconds
            st["linkSeconds"] = link_sec
            if not st.get("updatedAt"):
                st["updatedAt"] = at.isoformat()
            rec.state = st
            settle(session, actor, workspace_row, st)
    result = {"active": row.active, "seconds": seconds}
    if cmd.playedMs is not None:
        result.update(totalMs=int(total_ms or 0), sessionMs=row.elapsed_ms)
    session.commit()
    return envelope(request, result)


def link_totals(session, org, scope, courses, owners):
    result = defaultdict(dict)
    if not courses or not owners:
        return result
    revision_key = literal(0) if scope == "legacy" else Timer.revision
    query = (select(Timer.course_id, Timer.user_id, revision_key, Timer.material_id,
                    func.sum(Timer.elapsed_ms), func.max(Timer.last_seen_at))
             .where(Timer.organization_id == org, Timer.scope == scope, Timer.course_id.in_(courses),
                    Timer.user_id.in_(owners))
             .group_by(Timer.course_id, Timer.user_id, Timer.material_id))
    if scope != "legacy":
        query = query.group_by(Timer.revision)
    for course, owner, revision, material, elapsed, updated in session.execute(query):
        result[course, owner, revision][material] = (int(elapsed) // 1000, updated.isoformat())
    return result


def study_metrics(times, *, watched, completed, started, updated=None):
    seconds = {m: entry[0] for m, entry in times.items()}
    timestamps = [t for _, t in times.values()]
    if updated:
        timestamps.append(updated)
    return dict(linkSecondsById=seconds, linkStudySeconds=sum(seconds.values()),
                studySeconds=int(watched) + sum(seconds.values()),
                studyStatus="completed" if completed else "learning" if started or times else "not_started",
                studyUpdatedAt=max(timestamps) if timestamps else None)
