"""Retain material learning when only a Feishu quiz binding changes."""
from copy import deepcopy

from sqlalchemy import select

from journey_api.account_learning_owner import archived_owner
from journey_api.course_workspace_content import study_signature
from journey_api.course_workspace_models import CourseStudyRecord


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
