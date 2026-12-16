"""Preserve learning evidence when a published course is edited."""
from copy import deepcopy

from sqlalchemy import select

from journey_api.account_learning_owner import archived_owner
from journey_api.course_workspace_content import chapter_assessments
from journey_api.course_workspace_models import CourseStudyAward, CourseStudyRecord


def learning_requirements(course):
    """Only the structure needed to evaluate a learner before an Academy edit."""
    materials = []
    for m in course["materials"]:
        item = {"id": m["id"], "kind": m["kind"]}
        if m["kind"] == "video":
            item.update(durationSeconds=m["durationSeconds"], source=m.get("assetId") or m.get("url"))
        materials.append(item)
    chapters = [
        dict(id=ch["id"], requiredSeconds=ch.get("requiredSeconds", 0),
             sections=[{"materialIds": sorted(mid for s in ch["sections"] for mid in s["materialIds"])}],
             assessments=[{"id": tid} for tid in sorted(t["id"] for t in chapter_assessments(ch))])
        for ch in course["chapters"]
    ]
    return dict(materials=sorted(materials, key=lambda m: m["id"]),
                chapters=sorted(chapters, key=lambda ch: ch["id"]))


def _update_watches(state, previous_videos, videos):
    for mid, entry in state.get("watches", {}).items():
        video = videos.get(mid)
        if video == previous_videos.get(mid) and video:
            continue
        # An old player cannot send new checkpoints for a replacement resource.
        entry["session"] = None
        if not video:
            continue
        duration = video["durationSeconds"]
        old_duration = entry.get("durationSeconds") or duration
        if duration != old_duration:
            # Map the playback position, not the number of seconds actually studied.
            entry.setdefault("studySeconds", entry["watchedSeconds"])
            entry["watchedSeconds"] = duration if entry["completed"] else min(
                duration, entry["watchedSeconds"] / old_duration * duration)
            entry["positionSeconds"] = min(entry["watchedSeconds"],
                                           entry.get("positionSeconds", 0) / old_duration * duration)
            entry["durationSeconds"] = duration


def preserve_academy_progress(session, row, prior, current):
    """The record stays in place. Reconcile only requirements that actually changed."""
    from journey_api.course_learning import completed_chapter_ids, progress
    from journey_api.course_link_time import link_totals

    requirements = learning_requirements(current)
    if prior == requirements:
        return
    rev = current["learningRevision"]
    records = session.scalars(select(CourseStudyRecord).where(
        CourseStudyRecord.course_id == row.id,
        CourseStudyRecord.revision == rev,
        ~archived_owner(row.organization_id, CourseStudyRecord.user_id)).with_for_update()).all()
    if not records:
        return
    times = link_totals(session, row.organization_id, row.scope, [row.id], [r.user_id for r in records])
    old_videos = {m["id"]: m for m in (prior or {}).get("materials", []) if m["kind"] == "video"}
    videos = {m["id"]: m for m in requirements["materials"] if m["kind"] == "video"}
    timed = {ch["id"] for ch in requirements["chapters"] if ch["requiredSeconds"]}
    for record in records:
        state = deepcopy(record.state)
        user_times = times.get((row.id, record.user_id, rev))
        _update_watches(state, old_videos, videos)
        if prior:
            # Manual decisions are reversible and must not become permanent study evidence.
            original = {k: v for k, v in record.state.items() if k != "manualStatuses"}
            if timed:
                done = completed_chapter_ids(prior, original, link_times=user_times)
                for cid in timed & done:
                    state["chapters"].setdefault(cid, {})["durationSatisfied"] = True
            if not state.get("completionReview"):
                before = progress(prior, original, scope="academy", link_times=user_times)
                after = progress(current, {k: v for k, v in state.items() if k != "manualStatuses"},
                                 scope="academy", link_times=user_times)
                if before["percent"] > after["percent"]:
                    state["progressFloor"] = max(state.get("progressFloor", 0), min(99, before["percent"]))
        if state != record.state:
            record.state = state


def preserve_completed_duration_progress(session, row, prior, current):
    """Preserve already-completed courses and chapters when requiredSeconds is added or raised."""
    from journey_api.course_learning import completed_chapter_ids, progress
    from journey_api.course_link_time import link_totals

    if not prior or prior.get("learningRevision") != current.get("learningRevision"):
        return 0
    prior_req = {ch["id"]: max(0, int(ch.get("requiredSeconds") or 0)) for ch in prior.get("chapters", ())}
    curr_req = {ch["id"]: max(0, int(ch.get("requiredSeconds") or 0)) for ch in current.get("chapters", ())}
    increased_chapters = {cid for cid, req in curr_req.items() if req > prior_req.get(cid, 0)}
    if not increased_chapters:
        return 0

    rev = current["learningRevision"]
    records = session.scalars(select(CourseStudyRecord).where(
        CourseStudyRecord.course_id == row.id,
        CourseStudyRecord.revision == rev,
        ~archived_owner(row.organization_id, CourseStudyRecord.user_id)).with_for_update()).all()
    if not records:
        return 0

    user_ids = [r.user_id for r in records]
    times = link_totals(session, row.organization_id, row.scope, [row.id], user_ids)
    settled_users = set(session.scalars(select(CourseStudyAward.user_id).where(
        CourseStudyAward.organization_id == row.organization_id,
        CourseStudyAward.course_id == row.id,
        CourseStudyAward.user_id.in_(user_ids),
        CourseStudyAward.award_key == "series-completion",
    )))

    changed = 0
    for record in records:
        state = deepcopy(record.state) if isinstance(record.state, dict) else {}
        previous = deepcopy(state)
        user_times = times.get((row.id, record.user_id, rev))
        is_settled = record.user_id in settled_users
        prior_prog = progress(prior, state, scope=row.scope, link_times=user_times, settled=is_settled)
        course_done = bool(
            is_settled
            or state.get("completionReview")
            or state.get("durationGrandfathered")
            or prior_prog["status"] == "passed"
        )
        if course_done:
            state["durationGrandfathered"] = True
            chapters_map = state.setdefault("chapters", {})
            for ch in current.get("chapters", ()):
                chapters_map.setdefault(ch["id"], {})["durationSatisfied"] = True
        else:
            done_ch_ids = completed_chapter_ids(prior, state, link_times=user_times, settled=is_settled)
            if done_ch_ids & increased_chapters:
                chapters_map = state.setdefault("chapters", {})
                for cid in sorted(done_ch_ids & increased_chapters):
                    chapters_map.setdefault(cid, {})["durationSatisfied"] = True
        if state != previous:
            record.state = state
            session.add(record)
            changed += 1
    return changed
