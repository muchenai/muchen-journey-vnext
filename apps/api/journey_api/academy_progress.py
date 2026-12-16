"""Project administrator decisions over the learner's original Academy evidence."""

from collections import defaultdict

from sqlalchemy import select

from journey_api.academy_homework_models import AcademyHomework, AcademyHomeworkRecipient, AcademyHomeworkSubmission
from journey_api.academy_material_names import material_names
from journey_api.course_answers import assessment_answer, assessment_passed
from journey_api.course_workspace_content import chapter_assessments


OPTIONS = {
    "course": ("not_started", "learning", "completed"),
    "material": ("not_started", "learning", "completed"),
    "duration": ("completed",),
    "assessment": ("todo", "returned", "passed"),
    "homework": ("todo", "returned", "passed"),
}


def manual_statuses(state):
    return (state or {}).get("manualStatuses") or {}


def completion_receipt(state):
    """A historical receipt proves XP was granted, not that a reopened course is complete."""
    choice = manual_statuses(state).get("course")
    if choice == "completed":
        return state.get("manualCompletion") or state.get("completionReview")
    if choice:
        return None
    return (state or {}).get("completionReview")


def duration_exempt(state, settled):
    """A retained reward after reopening must not satisfy a new time requirement."""
    return bool((settled and not state.get("manualRewardIssued"))
                or state.get("completionReview") or state.get("durationGrandfathered"))


def work_status(answer):
    if not answer:
        return "todo"
    return "passed" if assessment_passed(answer) else answer.get("status", "submitted")


def chapter_work_passed(chapter_state, task_id):
    choice = chapter_state.get("assessmentOverrides", {}).get(task_id)
    return choice == "passed" if choice else assessment_passed(assessment_answer(chapter_state, task_id))


def effective_study(course, state):
    """Use a disposable view. Never write artificial watches, answers or test scores."""
    choices = manual_statuses(state)
    if not choices:
        return state
    result = {**state, "opened": list(state["opened"]), "watches": dict(state["watches"]),
              "chapters": dict(state["chapters"])}
    for m in course["materials"]:
        mid = m["id"]
        choice = choices.get("material:" + mid)
        if not choice:
            continue
        if m["kind"] == "video":
            result["watches"][mid] = {**state["watches"].get(mid, {}), "completed": choice == "completed",
                                      "manualStatus": choice}
        elif choice == "completed" and mid not in result["opened"]:
            result["opened"].append(mid)
        elif choice != "completed" and mid in result["opened"]:
            result["opened"].remove(mid)
    for chapter in course["chapters"]:
        cid = chapter["id"]
        cs = dict(state["chapters"].get(cid, {}))
        if choices.get("duration:" + cid) == "completed":
            cs["durationSatisfied"] = True
        overrides = {t["id"]: choice for t in chapter_assessments(chapter)
                     if (choice := choices.get(f"assessment:{cid}:{t['id']}"))}
        if overrides:
            cs["assessmentOverrides"] = overrides
        result["chapters"][cid] = cs
    return result


def independent_steps(session, organization_id, course_ids, owners, *, lock=False):
    """Only assignments delivered to the login, with answers from its current record owner."""
    if not course_ids or not owners:
        return {}
    query = (select(AcademyHomework, AcademyHomeworkRecipient.user_id)
             .join(AcademyHomeworkRecipient, AcademyHomeworkRecipient.work_id == AcademyHomework.id)
             .where(AcademyHomework.organization_id == organization_id, AcademyHomework.course_id.in_(course_ids),
                    AcademyHomework.status == "published", AcademyHomeworkRecipient.user_id.in_(owners))
             .order_by(AcademyHomework.updated_at, AcademyHomework.id))
    if lock:
        query = query.with_for_update(of=AcademyHomework)
    delivered = session.execute(query).all()
    if not delivered:
        return {}
    answers = {(wid, uid): (status, revision) for wid, uid, status, revision in session.execute(
        select(AcademyHomeworkSubmission.work_id, AcademyHomeworkSubmission.user_id,
               AcademyHomeworkSubmission.status, AcademyHomeworkSubmission.revision)
        .where(AcademyHomeworkSubmission.work_id.in_({w.id for w, _ in delivered}),
               AcademyHomeworkSubmission.user_id.in_(set(owners.values()))))}
    result = defaultdict(list)
    for work, person in delivered:
        status, revision = answers.get((work.id, owners[person]), ("todo", 0))
        result[work.course_id, person].append(dict(
            key=f"homework:{work.id}", kind="homework", name=work.content.get("title") or "独立作业",
            chapterId=work.content.get("chapterId"), revision=revision, workRevision=work.revision,
            actual="passed" if status == "awaiting_xp" else status))
    return result


def work_counts(steps, state):
    choices = manual_statuses(state)
    return len(steps), sum(choices.get(s["key"], s["actual"]) == "passed" for s in steps)


def _assignment_name(task):
    names = material_names(task)
    if names:
        return "、".join(names)
    title = next((v.strip() for v in (task.get("linkTitles") or {}).values() if v.strip()), "")
    return title or (task.get("prompt") or "").strip().split("\n")[0] or "课后作业"


def course_steps(course, state, independent, link_times, learning=None):
    """Order by the published syllabus, including per-chapter and whole-course assignments."""
    from journey_api.course_learning import chapter_elapsed_seconds, merged_link_seconds

    data = state or {}
    watches = data.get("watches", {})
    opened = set(data.get("opened", ()))
    times = merged_link_seconds(data, link_times)
    by_id = {m["id"]: m for m in course["materials"]}
    choices = manual_statuses(data)
    activity = data.get("assignmentActivity") or {}
    remaining = list(independent)
    steps = []
    material_no = assignment_no = 0

    def add(key, kind, label, name, actual, **fields):
        if (kind in ("assessment", "homework") and activity.get("key") == key
                and activity.get("revision") == fields.get("revision")
                and activity.get("workRevision") == fields.get("workRevision")
                and actual in ("todo", "returned")):
            fields["lastActive"] = activity["openedAt"]
            if actual == "todo":
                actual = "doing"
        steps.append(dict(key=key, kind=kind, label=label, name=name[:240], actual=actual,
                          manual=choices.get(key), status=choices.get(key, actual), **fields))

    def add_independent(step, heading):
        nonlocal assignment_no
        assignment_no += 1
        add(step["key"], "homework", f"课后作业 {assignment_no}", step["name"], step["actual"],
            chapter=heading, revision=step["revision"], workRevision=step["workRevision"])

    for idx, chapter in enumerate(course["chapters"], 1):
        cid = chapter["id"]
        heading = f"第 {idx} 章 · {chapter['title']}"
        cs = data.get("chapters", {}).get(cid, {})
        for section in chapter["sections"]:
            for mid in section["materialIds"]:
                material_no += 1
                material = by_id[mid]
                watch = watches.get(mid, {})
                completed = watch.get("completed") if material["kind"] == "video" else mid in opened
                started = watch.get("watchedSeconds") or watch.get("session") or times.get(mid)
                actual = "completed" if completed else "learning" if started else "not_started"
                name = material.get("taskTitle") or material.get("title") or "学习材料"
                add(f"material:{mid}", "material", f"课程任务 {material_no}", name, actual,
                    chapter=heading, lastActive=watch.get("updatedAt"))
        required = chapter.get("requiredSeconds", 0)
        if required:
            elapsed = chapter_elapsed_seconds(chapter, watches, times)
            met = elapsed >= required or cs.get("durationSatisfied") or data.get("durationGrandfathered")
            if not choices.get(f"duration:{cid}") and learning:
                met = met or learning["chapterProgress"][cid].get("durationSatisfied")
            add(f"duration:{cid}", "duration", f"第 {idx} 章学习时长",
                f"已累计 {elapsed} 秒，要求 {required} 秒", "completed" if met else "learning", chapter=heading)
        for task in chapter_assessments(chapter):
            assignment_no += 1
            answer = assessment_answer(cs, task["id"])
            add(f"assessment:{cid}:{task['id']}", "assessment", f"课后作业 {assignment_no}",
                _assignment_name(task), work_status(answer), chapter=heading,
                revision=(answer or {}).get("revision", 0), feishu=bool((answer or {}).get("feishuResult")))
        for step in remaining[:]:
            if step["chapterId"] == cid:
                add_independent(step, heading)
                remaining.remove(step)
    for step in remaining:
        add_independent(step, "整门课程")
    return steps


def current_stage(learning, steps):
    """Infer the next action from evidence. An unopened form is not an active attempt."""
    if learning["status"] == "passed":
        return dict(label="课程已完成", detail="管理员设置" if learning.get("manualCourseStatus") else "已通过课程审核")
    if learning["status"] == "pending":
        return dict(label="等待课程完成审核", detail="学习任务和作业已完成")
    if learning.get("manualCourseStatus") == "not_started":
        return dict(label="未开始", detail="管理员设置")
    remaining = [s for s in steps if s["status"] not in ("completed", "passed")]
    if not remaining:
        return dict(label="学习中", detail="管理员设置" if learning.get("manualCourseStatus") else "学习任务已完成")
    active = [s for s in remaining if (s["kind"] == "material" and s["status"] == "learning")
              or (s["kind"] in ("assessment", "homework") and s.get("lastActive") and not s["manual"])]
    step = max(active, key=lambda s: s.get("lastActive") or "") if active else remaining[0]
    label, status = step["label"], step["status"]
    if step["kind"] == "material":
        label = ("正在学习" if status == "learning" else "待学习") + label
    elif step["kind"] == "duration":
        label = f"{label}未达标"
    elif status == "doing":
        label = "正在做" + label
    elif status == "returned" and step.get("lastActive") and not step["manual"]:
        label = "正在重做" + label
    elif status == "submitted":
        label += " 待审核"
    elif status == "sync_pending":
        label += " 等待飞书结果"
    elif status == "returned":
        label += " 未及格" if step.get("feishu") or step["manual"] else " 待修改"
    else:
        label = "待完成" + label
    return dict(label=label, detail=step["name"], chapter=step.get("chapter"), key=step["key"])
