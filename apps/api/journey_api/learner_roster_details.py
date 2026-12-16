"""Detailed learner roster records with directory identity, study metrics, quiz content, scores, and pass/fail status."""

from collections import defaultdict

from sqlalchemy import select

from journey_api.academy_homework_models import AcademyHomework, AcademyHomeworkRecipient, AcademyHomeworkSubmission
from journey_api.academy_material_names import material_names
from journey_api.course_answers import assessment_answer
from journey_api.academy_progress import independent_steps, manual_statuses
from journey_api.course_learning import reviewed_progress
from journey_api.course_link_time import link_totals, study_metrics
from journey_api.course_workspace_content import chapter_assessments
from journey_api.course_workspace_models import CourseStudyAward
from journey_api.homework_reviewers import can_review
from journey_api.models import ExternalIdentity
from journey_api.review_admin_routes import cached_directory_profiles


def _resolve_work_title(task_or_work: dict, feishu: dict | None, fallback: str) -> str:
    if feishu and isinstance(feishu.get("quizSet"), str) and feishu["quizSet"].strip():
        return feishu["quizSet"].strip()
    names = material_names(task_or_work)
    if names:
        return "、".join(names)
    link_titles = task_or_work.get("linkTitles") or {}
    for url in task_or_work.get("links") or []:
        named = (link_titles.get(url) or "").strip()
        if named:
            return named
    title_or_prompt = (task_or_work.get("title") or task_or_work.get("prompt") or "").strip()
    if title_or_prompt:
        return title_or_prompt
    return fallback


def _normalize_attempt(raw_answer: dict | None, raw_status: str | None, allowed_answer: bool) -> dict:
    if not raw_answer:
        return {
            "gradeStatus": "unsubmitted",
            "resultLabel": "未作答",
            "score": None,
            "correctCount": None,
            "attemptCount": 0,
            "answerText": "",
            "answerLinks": [],
            "answerFiles": [],
            "feedback": "",
            "submittedAt": None,
            "isFeishu": False,
        }
    feishu = raw_answer.get("feishuResult") if isinstance(raw_answer.get("feishuResult"), dict) else None
    if raw_status == "returned":
        grade_status = "failed"
    elif raw_status in ("submitted", "sync_pending"):
        grade_status = "pending"
    else:
        grade_status = "passed"

    feishu_text = (feishu.get("result") or "").strip() if feishu else ""
    if feishu_text:
        result_label = feishu_text
    elif raw_status == "sync_pending":
        result_label = "等待飞书结果"
    elif grade_status == "passed":
        result_label = "及格"
    elif grade_status == "failed":
        result_label = "不及格"
    else:
        result_label = "待审核"

    raw_score = feishu.get("score") if feishu else None
    score = float(raw_score) if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool) else None
    if score is not None and score.is_integer():
        score = int(score)

    raw_correct = feishu.get("correctCount") if feishu else None
    correct_count = (
        int(raw_correct)
        if isinstance(raw_correct, (int, float)) and not isinstance(raw_correct, bool) and float(raw_correct).is_integer()
        else raw_correct if isinstance(raw_correct, float) else None
    )

    return {
        "gradeStatus": grade_status,
        "resultLabel": result_label,
        "score": score,
        "correctCount": correct_count,
        "answerText": (raw_answer.get("text") or "").strip() if allowed_answer else "",
        "answerLinks": list(raw_answer.get("links") or []) if allowed_answer else [],
        "answerFiles": [
            f.get("name", "") for f in (raw_answer.get("files") or []) if isinstance(f, dict) and f.get("name")
        ] if allowed_answer else [],
        "feedback": (raw_answer.get("feedback") or "").strip() if allowed_answer else "",
        "submittedAt": raw_answer.get("submittedAt") or raw_answer.get("time"),
        "isFeishu": bool(feishu),
    }


def _apply_work_decision(normalized, choice):
    if choice:
        status, label = {"passed": ("passed", "已及格"), "returned": ("failed", "未及格"),
                         "todo": ("unsubmitted", "待完成")}[choice]
        normalized.update(gradeStatus=status, resultLabel=label + "（管理员设置）",
                          originalResultLabel=normalized["resultLabel"], manualStatus=choice)


def build_learner_roster_details(
    session,
    actor,
    rights: dict,
    report_courses: list,
    records: dict,
    people: list,
    inherited: dict,
    assignments=None,
) -> list[dict]:
    if not rights.get("canPublish"):
        return []
    if not people:
        from journey_api.course_workspace_routes import learner_directory
        people = list(session.scalars(learner_directory(actor)).all())
        if not people:
            return []
        from journey_api.auth import inherited_learner_ids
        inherited = inherited_learner_ids(session, actor.organization_id, [p.id for p in people])

    person_ids = [p.id for p in people]
    owners = [inherited.get(pid, pid) for pid in person_ids]
    profiles = cached_directory_profiles(session, actor, person_ids)
    feishu_bound = set(
        session.scalars(
            select(ExternalIdentity.user_id).where(
                ExternalIdentity.organization_id == actor.organization_id,
                ExternalIdentity.user_id.in_(person_ids),
                ExternalIdentity.provider == "FEISHU",
                ExternalIdentity.revoked_at.is_(None),
            )
        )
    )

    course_ids = [c.id for c in report_courses]
    link_times = link_totals(session, actor.organization_id, "academy", course_ids, owners) if course_ids else {}
    if assignments is None:
        assignments = independent_steps(
            session, actor.organization_id, course_ids, {p.id: inherited.get(p.id, p.id) for p in people})

    awards_by_owner_course: dict[tuple, int] = defaultdict(int)
    settled_pairs: set[tuple] = set()
    if course_ids and owners:
        for uid, cid, xp, award_key in session.execute(
            select(
                CourseStudyAward.user_id,
                CourseStudyAward.course_id,
                CourseStudyAward.xp,
                CourseStudyAward.award_key,
            ).where(
                CourseStudyAward.organization_id == actor.organization_id,
                CourseStudyAward.scope == "academy",
                CourseStudyAward.course_id.in_(course_ids),
                CourseStudyAward.user_id.in_(owners),
            )
        ):
            awards_by_owner_course[(uid, cid)] += int(xp or 0)
            if award_key == "series-completion":
                settled_pairs.add((uid, cid))

    published_works_by_course: dict = defaultdict(list)
    recipients_by_work: dict = defaultdict(set)
    ind_submissions: dict = {}
    if course_ids:
        works = session.scalars(
            select(AcademyHomework)
            .where(
                AcademyHomework.organization_id == actor.organization_id,
                AcademyHomework.course_id.in_(course_ids),
                AcademyHomework.status == "published",
            )
            .order_by(AcademyHomework.updated_at.desc(), AcademyHomework.id)
        ).all()
        work_ids = [w.id for w in works]
        for w in works:
            published_works_by_course[w.course_id].append(w)
        if work_ids:
            for wid, uid in session.execute(
                select(AcademyHomeworkRecipient.work_id, AcademyHomeworkRecipient.user_id).where(
                    AcademyHomeworkRecipient.work_id.in_(work_ids),
                    AcademyHomeworkRecipient.user_id.in_(person_ids),
                )
            ):
                recipients_by_work[wid].add(uid)
            for sub in session.scalars(
                select(AcademyHomeworkSubmission).where(
                    AcademyHomeworkSubmission.work_id.in_(work_ids),
                    AcademyHomeworkSubmission.user_id.in_(owners),
                )
            ):
                ind_submissions[(sub.work_id, sub.user_id)] = sub

    result = []
    for person in people:
        record_owner = inherited.get(person.id, person.id)
        profile = profiles.get(person.id) or {}
        departments = list(profile.get("departments") or [])
        department_paths = list(profile.get("department_paths") or [])
        learner_info = {
            "id": str(person.id),
            "name": profile.get("name") or person.display_name,
            "accountName": person.display_name,
            "employeeNo": profile.get("employee_no") or "",
            "feishuId": profile.get("user_id") or profile.get("feishu_id") or profile.get("open_id") or "",
            "jobTitle": profile.get("job_title") or "",
            "departments": departments,
            "departmentPaths": department_paths,
            "avatar": profile.get("avatar") or "",
            "accountType": "feishu" if person.id in feishu_bound else "trial",
        }

        items = []
        total_study_seconds = 0
        total_earned_xp = 0
        completed_courses = 0
        started_courses = 0

        for course in report_courses:
            live = course.live
            rev = live["learningRevision"]
            state = records.get((course.id, record_owner, rev))
            course_times = link_times.get((course.id, record_owner, rev), {})
            learning = reviewed_progress(
                live,
                state,
                course.scope,
                assignments.get((course.id, person.id), ()),
                link_times=course_times,
                settled=(record_owner, course.id) in settled_pairs,
            )
            timing = study_metrics(
                course_times,
                watched=learning["watchedSeconds"],
                completed=learning["status"] == "passed",
                started=bool(learning["updatedAt"]),
                updated=learning["updatedAt"],
            )
            completion_stage = learning.get("completionStatus")
            if learning["status"] == "passed":
                study_stage = "completed"
                completed_courses += 1
                started_courses += 1
            elif completion_stage == "pending":
                study_stage = "pending_review"
                started_courses += 1
            elif learning["studyStatus"] == "learning":
                study_stage = "learning"
                started_courses += 1
            else:
                study_stage = "not_started"

            course_seconds = int(timing.get("studySeconds") or learning["watchedSeconds"] or 0)
            course_xp = awards_by_owner_course.get((record_owner, course.id), 0)
            total_study_seconds += course_seconds
            total_earned_xp += course_xp

            course_base = {
                "courseId": str(course.id),
                "courseTitle": live["title"],
                "percent": learning["percent"],
                "studyStage": study_stage,
                "studySeconds": course_seconds,
                "watchedSeconds": int(learning["watchedSeconds"] or 0),
                "linkStudySeconds": int(timing.get("linkStudySeconds") or 0),
                "completedChapters": learning["completedChapters"],
                "chapterCount": learning["chapterCount"],
                "courseEarnedXp": course_xp,
                "studyUpdatedAt": timing.get("studyUpdatedAt") or learning["updatedAt"],
            }

            course_tasks_added = 0
            chapter_states = (state or {}).get("chapters", {})
            for ch in live.get("chapters", []):
                ch_state = chapter_states.get(ch["id"], {})
                for task in chapter_assessments(ch):
                    course_tasks_added += 1
                    allowed = can_review(actor, rights, task.get("reviewerId"), course.author_id)
                    ans = assessment_answer(ch_state, task["id"])
                    feishu = ans.get("feishuResult") if isinstance(ans, dict) and isinstance(ans.get("feishuResult"), dict) else None
                    normalized = _normalize_attempt(ans, ans.get("status") if isinstance(ans, dict) else None, allowed)
                    _apply_work_decision(normalized, manual_statuses(state).get(f"assessment:{ch['id']}:{task['id']}"))
                    history = ch_state.get("assessmentReviewHistory", {}).get(task["id"], [])
                    normalized["attemptCount"] = (1 + len(history)) if ans else 0
                    work_title = _resolve_work_title(task, feishu, f"{ch['title']} · 课后作业")
                    items.append({
                        **course_base,
                        "workKey": f"ch:{course.id}:{ch['id']}:{task['id']}",
                        "workKind": "chapter",
                        "chapterTitle": ch["title"],
                        "workTitle": work_title,
                        "prompt": (task.get("prompt") or "").strip(),
                        "links": list(task.get("links") or []),
                        **normalized,
                    })

            for work in published_works_by_course.get(course.id, ()):
                if person.id not in recipients_by_work.get(work.id, set()):
                    continue
                course_tasks_added += 1
                allowed = can_review(actor, rights, work.content.get("reviewerId"), course.author_id)
                sub = ind_submissions.get((work.id, record_owner))
                raw_sub = dict(sub.content, status=sub.status) if sub else None
                feishu = raw_sub.get("feishuResult") if isinstance(raw_sub, dict) and isinstance(raw_sub.get("feishuResult"), dict) else None
                normalized = _normalize_attempt(raw_sub, sub.status if sub else None, allowed)
                _apply_work_decision(normalized, manual_statuses(state).get(f"homework:{work.id}"))
                normalized["attemptCount"] = (1 + len((sub.content or {}).get("history", []))) if sub else 0
                work_title = _resolve_work_title(work.content, feishu, work.content.get("title") or "独立课后作业")
                items.append({
                    **course_base,
                    "workKey": f"hw:{work.id}",
                    "workKind": "independent",
                    "chapterTitle": work.content.get("chapterTitle") or "整门课程",
                    "workTitle": work_title,
                    "prompt": (work.content.get("text") or "").strip(),
                    "links": list(work.content.get("links") or []),
                    **normalized,
                })

            if course_tasks_added == 0:
                items.append({
                    **course_base,
                    "workKey": f"course:{course.id}",
                    "workKind": "no_exam",
                    "chapterTitle": "",
                    "workTitle": "无课后作业",
                    "prompt": "",
                    "links": [],
                    "gradeStatus": "no_exam",
                    "resultLabel": "免测验",
                    "score": None,
                    "correctCount": None,
                    "attemptCount": 0,
                    "answerText": "",
                    "answerLinks": [],
                    "answerFiles": [],
                    "feedback": "",
                    "submittedAt": None,
                    "isFeishu": False,
                })

        result.append({
            **learner_info,
            "totalCourses": len(report_courses),
            "completedCourses": completed_courses,
            "startedCourses": started_courses,
            "totalStudySeconds": total_study_seconds,
            "totalEarnedXp": total_earned_xp,
            "items": items,
        })
    return result
