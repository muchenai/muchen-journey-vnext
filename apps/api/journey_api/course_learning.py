"""Account-bound course progress, study evidence and verified viewing checkpoints."""

import math
import uuid
from hashlib import sha256
from copy import deepcopy

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from journey_api.academy_routes import fail, now
from journey_api.course_answers import assessment_answer, put_answer, submission_body
from journey_api.academy_progress import (
    chapter_work_passed, duration_exempt, effective_study, independent_steps, manual_statuses, work_counts, work_status,
)
from journey_api.academy_homework_notifications import notify_chapter
from journey_api.course_workspace_content import chapter_assessments, presented, text
from journey_api.course_workspace_models import (
    CourseStudyAward,
    CourseStudyPreference,
    CourseStudyRecord,
    WorkspaceCourse,
)


def records_for(session, actor, rows):
    ids = [r.id for r in rows]
    result = session.scalars(
        select(CourseStudyRecord).where(
            CourseStudyRecord.course_id.in_(ids), CourseStudyRecord.user_id == actor.id
        )
    )
    return {(r.course_id, r.revision): r.state for r in result}


def new_state():
    return {"opened": [], "chapters": {}, "watches": {}, "updatedAt": None}


def study_record(session, actor, row):
    rev = row.live["learningRevision"]
    record = session.get(CourseStudyRecord, (row.id, actor.id, rev))
    if record is None:
        record = CourseStudyRecord(course_id=row.id, user_id=actor.id, revision=rev, state=new_state())
        session.add(record)
        session.flush()
    return record


def recorded_reflection(reflection):
    # Older records may have been saved before an AI decision or marked for retry.
    if not reflection or not (reflection.get("text") or "").strip():
        return None
    return {"status": "passed", "text": reflection["text"], "time": reflection.get("time"),
            "score": None, "feedback": "本章心得已记录。", "awardedXp": reflection.get("awardedXp", 0)}


def merged_link_seconds(state, link_times=None):
    merged = {}
    if isinstance(state, dict) and isinstance(state.get("linkSeconds"), dict):
        for mid, val in state["linkSeconds"].items():
            if isinstance(val, (int, float)):
                merged[mid] = max(0, int(val))
    if isinstance(link_times, dict):
        for mid, entry in link_times.items():
            sec = entry[0] if isinstance(entry, tuple) else entry
            if isinstance(sec, (int, float)):
                merged[mid] = max(merged.get(mid, 0), max(0, int(sec)))
    return merged


def chapter_elapsed_seconds(chapter, watches, link_seconds=None):
    total = 0
    times = link_seconds or {}
    for section in chapter.get("sections", ()):
        for mid in section.get("materialIds", ()):
            if mid in watches:
                total += max(0, int(watches[mid].get("studySeconds", watches[mid].get("watchedSeconds")) or 0))
            else:
                total += max(0, int(times.get(mid) or 0))
    return total


def completed_chapter_ids(c, state=None, *, link_times=None, settled=False):
    data = effective_study(c, state or new_state())
    watches = {
        m["id"]: {
            "durationSeconds": m["durationSeconds"],
            "watchedSeconds": 0,
            "completed": False,
        }
        for m in c["materials"]
        if m["kind"] == "video"
    }
    for key, value in data.get("watches", {}).items():
        if key in watches:
            watches[key].update({k: v for k, v in value.items() if k != "session"})
    link_seconds = merged_link_seconds(data, link_times)
    finished = {i for i, w in watches.items() if w["completed"]}
    opened = {m["id"] for m in c["materials"] if m["kind"] != "video" and m["id"] in data.get("opened", ())}
    learned = opened | finished
    course_grandfathered = duration_exempt(data, settled)
    done_ids = set()
    for chapter in c["chapters"]:
        cs = deepcopy((data.get("chapters") or {}).get(chapter["id"], {}))
        tasks = chapter_assessments(chapter)
        passed = sum(chapter_work_passed(cs, task["id"]) for task in tasks)
        work_done = passed == len(tasks)
        chapter_mids = [mid for section in chapter["sections"] for mid in section["materialIds"]]
        all_materials_learned = all(mid in learned for mid in chapter_mids)
        chapter_grandfathered = bool(
            course_grandfathered
            or cs.get("durationSatisfied")
            or (len(tasks) > 0 and work_done and all_materials_learned)
        )
        req_sec = max(0, int(chapter.get("requiredSeconds") or 0))
        chap_sec = chapter_elapsed_seconds(chapter, watches, link_seconds)
        duration_met = chapter_grandfathered or req_sec <= 0 or chap_sec >= req_sec
        if all_materials_learned and duration_met and work_done:
            done_ids.add(chapter["id"])
    return done_ids


def progress(c, state=None, *, scope=None, link_times=None, settled=False):
    village = (scope or c.get("scope")) == "village"
    data = effective_study(c, state or new_state())
    watches = {
        m["id"]: {
            "durationSeconds": m["durationSeconds"],
            "watchedSeconds": 0,
            "positionSeconds": 0,
            "completed": False,
            "updatedAt": None,
        }
        for m in c["materials"]
        if m["kind"] == "video"
    }
    for key, value in data["watches"].items():
        if key in watches:
            watches[key].update({k: v for k, v in value.items() if k != "session"})
    link_seconds = merged_link_seconds(data, link_times)
    finished = [i for i, w in watches.items() if w["completed"]]
    opened = {m["id"] for m in c["materials"] if m["kind"] != "video" and m["id"] in data["opened"]}
    learned = opened.union(finished)
    states = {ch["id"]: deepcopy(data["chapters"].get(ch["id"], {})) for ch in c["chapters"]}
    total = len(c["materials"])
    earned = len(opened) + sum(
        1 if w["completed"] else 0 if w.get("manualStatus") == "not_started"
        else min(1, w["watchedSeconds"] / w["durationSeconds"]) for w in watches.values())
    done = 0
    missing_work = False
    all_durations_met = True
    course_grandfathered = duration_exempt(data, settled)
    for chapter in c["chapters"]:
        cs = states[chapter["id"]]
        cs.pop("assessmentReviewHistory", None)
        tasks = chapter_assessments(chapter)
        cs["assessments"] = {task["id"]: answer for task in tasks
                             if (answer := assessment_answer(cs, task["id"]))}
        passed = sum(chapter_work_passed(cs, task["id"]) for task in tasks)
        work_done = passed == len(tasks)
        missing_work |= not work_done
        chapter_mids = [mid for section in chapter["sections"] for mid in section["materialIds"]]
        all_materials_learned = all(mid in learned for mid in chapter_mids)
        req_sec = max(0, int(chapter.get("requiredSeconds") or 0))
        chapter_grandfathered = bool(
            course_grandfathered
            or cs.get("durationSatisfied")
            or (len(tasks) > 0 and work_done and all_materials_learned)
        )
        if req_sec > 0 and chapter_grandfathered:
            cs["durationSatisfied"] = True
        chap_sec = chapter_elapsed_seconds(chapter, watches, link_seconds)
        duration_met = chapter_grandfathered or req_sec <= 0 or chap_sec >= req_sec
        all_durations_met &= duration_met
        if req_sec > 0 and not duration_met:
            opened_in_chapter = sum(1 for mid in chapter_mids if mid in opened)
            if opened_in_chapter > 0:
                earned = (earned - opened_in_chapter) + opened_in_chapter * min(1.0, chap_sec / req_sec)
        materials_done = all_materials_learned and duration_met
        if village:
            cs["reflection"] = recorded_reflection(cs.get("reflection"))
        else:
            cs.pop("reflection", None)
        done += int(materials_done and work_done)
        earned += passed
        total += len(tasks)
    complete = done == len(c["chapters"])
    ready = len(learned) == len(c["materials"]) and all_durations_met
    if complete:
        status = "passed"
    elif ready:
        status = "assessment" if missing_work else "ready"
    else:
        status = "learning" if data["updatedAt"] else "not_started"
    return dict(
        percent=100 if complete else min(99, math.floor(100 * earned / max(1, total))),
        status=status,
        watchedSeconds=sum(w.get("studySeconds", w["watchedSeconds"]) for w in watches.values()),
        updatedAt=data["updatedAt"],
        chapterProgress=states,
        chapterCount=len(c["chapters"]),
        completedChapters=done,
        completedVideoIds=finished,
        openedMaterialIds=data["opened"],
        videoProgressById=watches,
        reflection=next(iter(states.values())).get("reflection") if len(states) == 1 else None,
    )


def reviewed_progress(course, state, scope, independent=(), *, link_times=None, settled=False):
    from journey_api.course_completion_reviews import completion_status

    result = progress(course, state, scope=scope, link_times=link_times, settled=settled)
    if scope == "academy":
        choices = manual_statuses(state)
        manual = choices.get("course")
        status = completion_status(result, state, work_counts(independent, state))
        result["completionStatus"] = status
        if state and state.get("manualUpdatedAt"):
            result["manualUpdatedAt"] = state["manualUpdatedAt"]
        if choices:
            result["manualCourseStatus"] = manual
            result["materialStatuses"] = {
                m["id"]: choice for m in course["materials"] if (choice := choices.get("material:" + m["id"]))
            }
        if status == "approved":
            if result["status"] != "passed":
                result["requirementsPreserved"] = True
            result.update(status="passed", percent=100)
        elif manual in ("learning", "not_started"):
            result.update(status=manual, percent=0 if manual == "not_started" else min(99, result["percent"]))
        elif status in ("pending", "assignments"):
            result.update(status=status, percent=99)
        elif result["status"] == "not_started" and any(v not in ("todo", "not_started") for v in choices.values()):
            result["status"] = "learning"
        # Preserve an earlier edition's display floor unless the operator explicitly
        # reopens a step. This percentage never satisfies an actual requirement.
        if manual != "not_started" and not any(k != "course" and v not in ("completed", "passed")
                                               for k, v in choices.items()):
            result["percent"] = max(result["percent"], min(99, (state or {}).get("progressFloor", 0)))
        result["studyStatus"] = ("completed" if result["status"] == "passed" else
                                 "not_started" if manual == "not_started" else
                                 "learning" if result["status"] != "not_started" or link_times else "not_started")
    return result


def learner_assignments(session, actor, rows, scope):
    if scope != "academy":
        return {}
    principal = actor.learner_principal_id or actor.id
    steps = independent_steps(session, actor.organization_id, [row.id for row in rows], {principal:actor.id})
    return {course_id: items for (course_id, _), items in steps.items()}


def learner_homework_chapters(session, actor, rows, scope):
    from journey_api.academy_homework_models import AcademyHomework, AcademyHomeworkRecipient

    if scope != "academy" or not rows:
        return {}
    chapter_id = AcademyHomework.content["chapterId"].as_string()
    delivered = session.execute(select(AcademyHomework.course_id, chapter_id)
        .join(AcademyHomeworkRecipient, AcademyHomeworkRecipient.work_id == AcademyHomework.id)
        .where(AcademyHomework.organization_id == actor.organization_id,
               AcademyHomework.course_id.in_([r.id for r in rows]), AcademyHomework.status == "published",
               AcademyHomeworkRecipient.user_id == (actor.learner_principal_id or actor.id),
               chapter_id.is_not(None)).distinct())
    result = {}
    for course_id, chapter in delivered:
        result.setdefault(course_id, set()).add(chapter)
    return result


def course_view(row, state=None, *, favorite=False, settled=False, link_times=None, independent=(),
                homework_chapters=()):
    from journey_api.course_link_time import study_metrics
    c = presented(row.live, staff=False)
    if row.scope == "academy":
        c["chapterHomeworkIds"] = [ch["id"] for ch in c["chapters"] if ch["id"] in homework_chapters]
    r = reviewed_progress(c, state, row.scope, independent, link_times=link_times, settled=settled)
    # Keep the edition date independent of this learner's activity in catalog and study responses.
    r["progressUpdatedAt"] = r.pop("updatedAt")
    return {
        **c,
        **study_metrics(link_times or {}, watched=r["watchedSeconds"], completed=r["status"] == "passed",
                        started=bool(r["progressUpdatedAt"]), updated=r["progressUpdatedAt"]),
        **r,
        "progress": r["percent"],
        "completed": r["status"] == "passed",
        "revision": c["learningRevision"],
        "enhanced": True,
        "type": "video" if any(m["kind"] == "video" for m in c["materials"]) else "link",
        "visibility": "published",
        "status": "published",
        "url": c["materials"][0]["url"],
        "seconds": r["watchedSeconds"],
        "duration": sum(m.get("durationSeconds", 0) for m in c["materials"]),
        "favorite": favorite,
        "seriesRewardSettled": settled,
    }


def live_list(session, actor, scope):
    return session.scalars(
        select(WorkspaceCourse)
        .where(
            WorkspaceCourse.organization_id == actor.organization_id,
            WorkspaceCourse.scope == scope,
            WorkspaceCourse.live.is_not(None),
        )
        .order_by(WorkspaceCourse.id)
    ).all()


def remaining_courses(session, actor):
    from journey_api.course_link_time import link_totals

    rows = [row for row in live_list(session, actor, "village") if row.live.get("required")]
    if not rows:
        return 0
    records = records_for(session, actor, rows)
    row_ids = [r.id for r in rows]
    times = link_totals(session, actor.organization_id, "village", row_ids, [actor.id])
    settled = set(
        session.scalars(
            select(CourseStudyAward.course_id).where(
                CourseStudyAward.organization_id == actor.organization_id,
                CourseStudyAward.user_id == actor.id,
                CourseStudyAward.course_id.in_(row_ids),
                CourseStudyAward.award_key == "series-completion",
            )
        )
    )
    return sum(
        progress(
            r.live,
            records.get((r.id, r.live["learningRevision"])),
            scope=r.scope,
            link_times=times.get((r.id, actor.id, r.live["learningRevision"])),
            settled=r.id in settled,
        )["status"] != "passed"
        for r in rows
    )


def assert_village_unlocked(session, actor):
    if remaining_courses(session, actor):
        fail("请先完成新手村的全部必修课程，再开始普通任务。", 403)


def access(session, actor, row):
    if row.scope == "village" and not row.live["required"]:
        from journey_api.course_link_time import link_totals

        rev = row.live["learningRevision"]
        active_state = session.get(CourseStudyRecord, (row.id, actor.id, rev))
        times = link_totals(session, actor.organization_id, "village", [row.id], [actor.id]).get((row.id, actor.id, rev))
        settled = bool(
            session.scalar(
                select(CourseStudyAward.id).where(
                    CourseStudyAward.course_id == row.id,
                    CourseStudyAward.user_id == actor.id,
                    CourseStudyAward.award_key == "series-completion",
                )
            )
        )
        if progress(row.live, active_state.state if active_state else None, scope=row.scope,
                    link_times=times, settled=settled)["status"] != "passed":
            assert_village_unlocked(session, actor)


def award(session, actor, row, award_key, title, amount, *, issuer_name=None):
    from journey_api.academy_homework_models import AcademyHomeworkNotification

    award_id = uuid.uuid4()
    result = session.execute(
        insert(CourseStudyAward)
        .values(
            id=award_id,
            organization_id=actor.organization_id,
            user_id=actor.id,
            course_id=row.id,
            scope=row.scope,
            title=title,
            award_key=award_key,
            xp=amount,
        )
        .on_conflict_do_nothing(constraint="uq_course_study_credit")
        .returning(CourseStudyAward.id)
    )
    inserted_id = result.scalar_one_or_none()
    if inserted_id and amount > 0:
        batch_label = "AI 学院完课奖励" if row.scope == "academy" else "新手村完课奖励"
        details = {
            "kind": "COURSE_XP",
            "scope": row.scope,
            "courseId": str(row.id),
            "courseTitle": (row.live or {}).get("title") or title,
            "awardKey": award_key,
            "awardedXp": amount,
            "batch": batch_label,
        }
        if issuer_name:
            details["issuerName"] = issuer_name
        session.execute(
            insert(AcademyHomeworkNotification)
            .values(
                id=inserted_id,
                organization_id=actor.organization_id,
                learner_id=actor.id,
                title=title[:240],
                event_type="COURSE_XP",
                details=details,
            )
            .on_conflict_do_nothing(index_elements=["id"])
        )
    return amount if inserted_id else 0


def award_assessment(session, actor, row, chapter, task, amount):
    award_key = chapter["id"] + "/" + task["id"]
    if len(award_key) > 120:
        award_key = "assessment:" + sha256(award_key.encode()).hexdigest()
    title = " · ".join([row.live["title"], chapter["title"], "课后作业"])
    return award(session, actor, row, award_key, title, amount)


def settle(session, actor, row, state):
    if row.scope == "academy":
        return  # The series award is issued only when the super administrator approves completion.
    from journey_api.course_link_time import link_totals

    rev = row.live["learningRevision"]
    times = link_totals(session, actor.organization_id, row.scope, [row.id], [actor.id]).get((row.id, actor.id, rev))
    if progress(row.live, state, scope=row.scope, link_times=times)["status"] == "passed":
        award(session, actor, row, "series-completion", row.live["title"], row.live["rewardXp"])


def learner_view(session, actor, row):
    rec = session.get(CourseStudyRecord, (row.id, actor.id, row.live["learningRevision"]))
    fav = session.get(CourseStudyPreference, (row.id, actor.id))
    settled = session.scalar(
        select(CourseStudyAward.id).where(
            CourseStudyAward.course_id == row.id,
            CourseStudyAward.user_id == actor.id,
            CourseStudyAward.award_key == "series-completion",
        )
    )
    from journey_api.course_link_time import link_totals
    times = link_totals(session, actor.organization_id, row.scope, [row.id], [actor.id])
    return course_view(row, rec.state if rec else None, favorite=bool(fav and fav.saved), settled=bool(settled),
                       independent=learner_assignments(session, actor, [row], row.scope).get(row.id, ()),
                       homework_chapters=learner_homework_chapters(session, actor, [row], row.scope).get(row.id, ()),
                       link_times=times.get((row.id, actor.id, row.live["learningRevision"])))


def _open_assignment(session, actor, row, body):
    """Track the most recent link opened, without creating an answer, grade, or time credit."""
    course = row.live
    work_id = body.get("workId")
    record = study_record(session, actor, row)
    if work_id is not None:
        items = learner_assignments(session, actor, [row], "academy").get(row.id, ())
        work = next((w for w in items if w["key"] == f"homework:{work_id}"), None)
        if not work:
            fail("未找到布置给你的作业。", 404)
        if work["workRevision"] != body.get("workRevision"):
            fail("作业已更新，请重新打开。", 409)
        if work["actual"] not in ("todo", "returned"):
            return {"recorded": False}
        event = dict(key=work["key"], revision=work["revision"], workRevision=work["workRevision"])
    else:
        if course["learningRevision"] != body.get("revision"):
            fail("课程内容已更新，请重新打开。", 409)
        chapter = next((ch for ch in course["chapters"] if ch["id"] == body.get("chapterId")), None)
        task = next((t for t in chapter_assessments(chapter) if t["id"] == body.get("assessmentId")), None) if chapter else None
        if not task:
            fail("本章未配置这项作业。")
        cs = record.state["chapters"].get(chapter["id"], {})
        answer = assessment_answer(cs, task["id"])
        if work_status(answer) not in ("todo", "returned"):
            return {"recorded": False}
        event = dict(key=f"assessment:{chapter['id']}:{task['id']}", revision=(answer or {}).get("revision", 0))
    timestamp = now().isoformat()
    record.state = {**record.state, "assignmentActivity": dict(event, openedAt=timestamp), "updatedAt": timestamp}
    session.commit()
    return {"recorded": True}


def edit_command(session, actor, row, b):
    c = row.live
    if row.scope == "academy" and b["command"] == "openAssignment":
        return _open_assignment(session, actor, row, b)
    if b["command"] == "favorite":
        if type(b.get("saved")) is not bool:
            fail("收藏字段无效。")
        pref = session.get(CourseStudyPreference, (row.id, actor.id)) or CourseStudyPreference(
            course_id=row.id, user_id=actor.id
        )
        pref.saved = b["saved"]
        session.add(pref)
        session.commit()
        return {"id": str(row.id), "saved": pref.saved}
    if c["learningRevision"] != b.get("revision"):
        fail("课程内容已更新，请重新打开。", 409)
    record = study_record(session, actor, row)
    state = deepcopy(record.state)
    time = now().isoformat()
    if b["command"] == "readMaterial":
        state.pop("assignmentActivity", None)
        mid = b.get("materialId")
        if not any(m["id"] == mid and m["kind"] != "video" for m in c["materials"]):
            fail("请选择有效的图文学习材料。")
        if mid not in state["opened"]:
            state["opened"].append(mid)
    elif b["command"] in ("assessment", "reflection"):
        chapter = next((ch for ch in c["chapters"] if ch["id"] == b.get("chapterId")), None)
        if not chapter:
            fail("请选择有效章节。")
        ids = [mid for sec in chapter["sections"] for mid in sec["materialIds"]]
        effective = effective_study(c, state)
        if not all(mid in effective["opened"] or effective["watches"].get(mid, {}).get("completed") for mid in ids):
            fail("请先学完本章全部材料。", 409)
        req_sec = max(0, int(chapter.get("requiredSeconds") or 0))
        if req_sec > 0:
            chapter_state = (effective.get("chapters") or {}).get(chapter["id"], {})
            settled_award = session.scalar(
                select(CourseStudyAward.id).where(
                    CourseStudyAward.course_id == row.id,
                    CourseStudyAward.user_id == actor.id,
                    CourseStudyAward.award_key == "series-completion",
                )
            )
            if not (
                duration_exempt(state, settled_award)
                or chapter_state.get("durationSatisfied")
            ):
                from journey_api.course_link_time import link_totals
                times = link_totals(session, actor.organization_id, row.scope, [row.id], [actor.id]).get(
                    (row.id, actor.id, c["learningRevision"])
                )
                chap_sec = chapter_elapsed_seconds(chapter, state.get("watches", {}), merged_link_seconds(state, times))
                if chap_sec < req_sec:
                    fail("请先达到本章要求的学习时长，再完成课后任务。", 409)
        cs = state["chapters"].setdefault(chapter["id"], {"reflection": None})
        tasks = chapter_assessments(chapter)
        if b["command"] == "assessment":
            task_id = b.get("assessmentId", b.get("kind"))
            task = next((item for item in tasks if item["id"] == task_id), None)
            if not task:
                fail("本章未配置这项作业。")
            previous = assessment_answer(cs, task_id)
            if not previous or previous.get("status") == "returned":
                if row.scope == "academy" and b.get("submissionRevision", 0) != (previous or {}).get("revision", 0):
                    fail("作业记录已更新，请重新打开后提交。", 409)
                evidence = submission_body(session, actor, row, b, previous=previous)
                submitted = {**evidence, "time": time, "awardedXp": 0}
                if row.scope == "academy":
                    if previous:
                        cs.setdefault("assessmentReviewHistory", {}).setdefault(task_id, []).append(previous)
                    submitted.update(id=str(uuid.uuid4()), status="submitted", revision=(previous or {}).get("revision", 0) + 1,
                                     expectedXp=0, feedback="")
                    notify_chapter(session, row, actor.id, chapter, task, submitted, "SUBMITTED")
                else:
                    submitted["awardedXp"] = award_assessment(session, actor, row, chapter, task, task["xp"])
                put_answer(cs, task_id, submitted)
        else:
            if row.scope != "village":
                fail("学院心得请在老师布置的课后作业中提交。", 409)
            if any(not assessment_answer(cs, task["id"]) for task in tasks):
                fail("请先提交本章全部课后作业，再填写心得。", 409)
            if recorded_reflection(cs.get("reflection")):
                return learner_view(session, actor, row)
            answer = text(b.get("text"), 8000, True)
            cs["reflection"] = recorded_reflection({"text": answer, "time": time})
    else:
        fail("不支持的课程操作。")
    state["updatedAt"] = now().isoformat()
    record.state = state
    settle(session, actor, row, state)
    session.commit()
    return learner_view(session, actor, row)

