"""Retain material learning when only a Feishu quiz binding changes."""
from copy import deepcopy

from sqlalchemy import select

from journey_api.account_learning_owner import archived_owner
from journey_api.course_workspace_content import study_signature
from journey_api.course_workspace_models import CourseStudyAward, CourseStudyRecord


def binding_only_change(prior, current):
    if not prior or prior.get("scope") != "academy" or current.get("scope") != "academy":
        return False
    def without_bindings(course):
        clean = deepcopy(course)
        for chapter in clean["chapters"]:
            for task in chapter.get("assessments", []):
                task.pop("feishuQuizSet", None)
        return study_signature(clean)
    return (study_signature(prior) != study_signature(current)
            and without_bindings(prior) == without_bindings(current))


def preserve_binding_material_progress(session, row, prior, current):
    """Copy only verified material progress; answers and approvals belong to each edition."""
    from journey_api.course_learning import new_state

    if (not binding_only_change(prior, current)
            or prior["learningRevision"] == current["learningRevision"]):
        return 0
    sources = session.scalars(select(CourseStudyRecord).where(
        CourseStudyRecord.course_id == row.id,
        CourseStudyRecord.revision == prior["learningRevision"],
        ~archived_owner(row.organization_id, CourseStudyRecord.user_id)).with_for_update()).all()
    changed = 0
    for source in sources:
        if not source.state.get("opened") and not source.state.get("watches"):
            continue
        target = session.get(CourseStudyRecord, (row.id, source.user_id, current["learningRevision"]), with_for_update=True)
        state = deepcopy(target.state) if target else new_state()
        previous = deepcopy(state)
        state["opened"] = sorted(set(state.get("opened", [])) | set(source.state.get("opened", [])))
        for material_id, watched in source.state.get("watches", {}).items():
            if material_id not in state.setdefault("watches", {}):
                state["watches"][material_id] = {**deepcopy(watched), "session": None}
        if state == previous:
            continue
        state["updatedAt"] = state.get("updatedAt") or source.state.get("updatedAt")
        state["materialProgressInheritedFrom"] = prior["learningRevision"]
        if target is None:
            target = CourseStudyRecord(course_id=row.id, user_id=source.user_id, revision=current["learningRevision"])
        target.state = state
        session.add(target)
        changed += 1
    return changed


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
