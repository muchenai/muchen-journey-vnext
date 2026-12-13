"""Read-only Feishu grade ingestion; provider results never approve homework or XP."""
import json
import logging
import math
import re
from collections import defaultdict
from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
from threading import Event, Lock, Thread
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select, text as sql_text
from sqlalchemy.orm import Session

from journey_api.academy_routes import fail, now, require_staff_entry
from journey_api.account_learning_owner import course_reset_cutoff, lock_learning_round
from journey_api.auth import Actor, get_actor, inherited_learner_ids, require_company_learner, require_role
from journey_api.config import get_settings
from journey_api.course_answers import assessment_answer, put_answer
from journey_api.course_workspace_content import chapter_assessments, text
from journey_api.course_workspace_models import CourseStudyRecord, WorkspaceCourse
from journey_api.db import SessionLocal, get_db
from journey_api.errors import ApiError
from journey_api.feishu_directory import FeishuDirectory
from journey_api.models import ExternalIdentity, Role, User, UserStatus
from journey_api.review_admin_routes import directory_subject, envelope

logger = logging.getLogger(__name__)
router = APIRouter()
_guard = Lock()
_status = {"lastSuccessAt": None, "error": "", "quizSets": []}
FIELD_TYPES = {"套题": 3, "提交人": 11, "结果": 3, "提交时间": 5}


def binding(raw):
    """Empty means the existing in-platform submission workflow."""
    return text(raw.get("feishuQuizSet"), 240)


def ensure_unique_bindings(session, organization_id, course_id, course, work_id=None, quiz=None):
    from journey_api.academy_homework_models import AcademyHomework
    if session.get_bind().dialect.name == "postgresql":
        session.execute(sql_text("SELECT pg_advisory_xact_lock(74107101)"))
    occupied = set()
    for row in session.scalars(select(WorkspaceCourse).where(WorkspaceCourse.organization_id == organization_id,
            WorkspaceCourse.scope.in_(("academy", "village")), WorkspaceCourse.live.is_not(None))):
        if row.id == course_id and work_id is None:
            continue
        occupied.update(t.get("feishuQuizSet") for ch in row.live["chapters"] for t in chapter_assessments(ch) if t.get("feishuQuizSet"))
    for work in session.scalars(select(AcademyHomework).where(AcademyHomework.organization_id == organization_id,
            AcademyHomework.status == "published")):
        if work.id != work_id and work.content.get("feishuQuizSet"):
            occupied.add(work.content["feishuQuizSet"])
    requested = [quiz] if work_id else [t.get("feishuQuizSet") for ch in course["chapters"] for t in chapter_assessments(ch)]
    for name in filter(None, requested):
        if name in occupied:
            fail("套题「" + name + "」已关联其他作业，请为每份作业选择不同的套题。", 409)
        occupied.add(name)


def pages(client, path, params, body=None):
    seen = set()
    for _ in range(200):
        result = client.app_data(path, params, body=body)
        if not isinstance(result.get("items"), list) or type(result.get("has_more")) is not bool:
            fail("飞书成绩数据不完整，本次未同步。", 503)
        yield from result["items"]
        if not result["has_more"]:
            return
        token = result.get("page_token")
        if not token or token in seen:
            break
        seen.add(token)
        params = {**params, "page_token": token}
    fail("飞书成绩分页未完整读取，本次未同步。", 503)


def share_tokens(*values):
    found = []
    for val in values:
        if isinstance(val, str):
            found.extend(re.findall(r"shrcn[A-Za-z0-9]+", val))
        elif isinstance(val, (list, tuple)):
            for item in val:
                if isinstance(item, str):
                    found.extend(re.findall(r"shrcn[A-Za-z0-9]+", item))
    return tuple(dict.fromkeys(found))


def read_quiz_form_catalog(settings, client):
    """Map Feishu form share tokens (shrcn...) to quiz-set names from the 题库合集 table when present."""
    base = f"/bitable/v1/apps/{settings.academy_results_base_token}"
    tables = list(pages(client, base + "/tables", {"page_size": 100}))
    catalog = next((t for t in tables if isinstance(t, dict) and t.get("name") == "题库合集" and t.get("table_id")), None)
    if not catalog:
        return {}
    mapping = {}
    ambiguous_tokens = set()
    for row in pages(client, f"{base}/tables/{catalog['table_id']}/records", {"page_size": 200}):
        fields = row.get("fields") if isinstance(row, dict) else None
        if not isinstance(fields, dict):
            continue
        quiz_name = fields.get("套题名称")
        if not isinstance(quiz_name, str) or not quiz_name.strip():
            continue
        quiz_name = quiz_name.strip()
        raw_link = fields.get("表单链接")
        link_str = raw_link.get("link", "") if isinstance(raw_link, dict) else raw_link if isinstance(raw_link, str) else ""
        for tok in share_tokens(link_str):
            if tok in mapping and mapping[tok] != quiz_name:
                ambiguous_tokens.add(tok)
            else:
                mapping[tok] = quiz_name
    for tok in ambiguous_tokens:
        mapping.pop(tok, None)
    return mapping


def read_results(settings, client):
    path = f"/bitable/v1/apps/{settings.academy_results_base_token}/tables/{settings.academy_results_table_id}"
    fields = {f["field_name"]: f for f in pages(client, path + "/fields", {"page_size": 100})}
    if any(fields.get(name, {}).get("type") != kind for name, kind in FIELD_TYPES.items()):
        fail("成绩记录表缺少套题、提交人、结果、提交时间，或字段类型已变化。", 503)
    if fields["提交人"].get("property", {}).get("multiple") is True:
        fail("成绩记录的提交人必须为单个飞书人员。", 503)
    names = [*FIELD_TYPES, *[name for name in ("答对题数", "总分") if name in fields]]
    records = list(pages(client, path + "/records/search", {"user_id_type": "open_id", "page_size": 500},
                         {"field_names": names, "automatic_fields": True}))
    return records


def results_gateway(settings):
    """Read grades as the login application so provider Open IDs match account bindings."""
    if not settings.feishu_app_id or not settings.feishu_app_secret:
        raise ApiError(503, "ACADEMY_RESULTS_LOGIN_NOT_CONFIGURED", "本地尚未配置 Journey 飞书登录应用。")
    return FeishuDirectory(settings)


def normalize_result(record):
    if not isinstance(record, dict) or not isinstance(record.get("fields"), dict):
        return None
    f = record.get("fields", {})
    people = f.get("提交人")
    quiz, result, timestamp = f.get("套题"), f.get("结果", ""), f.get("提交时间")
    if (not isinstance(quiz, str) or not quiz.strip() or len(quiz) > 240
            or not isinstance(result, str) or len(result) > 8000
            or not isinstance(people, list) or len(people) != 1 or not isinstance(people[0], dict)
            or not re.fullmatch(r"ou_[A-Za-z0-9]+", str(people[0].get("id", "")))
            or type(timestamp) not in (int, float) or not 0 < timestamp < 32_503_680_000_000
            or not re.fullmatch(r"rec[A-Za-z0-9]+", str(record.get("record_id", "")))):
        return None
    source = dict(recordId=record["record_id"], quizSet=quiz.strip(), result=result.strip(), submittedMs=int(timestamp))
    for name, key in (("总分", "score"), ("答对题数", "correctCount")):
        if type(f.get(name)) in (int, float) and math.isfinite(f[name]):
            source[key] = f[name]
    source["fingerprint"] = sha256(json.dumps(source, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return people[0]["id"], source


PASSING_RESULTS = {"及格", "合格", "通过", "优秀", "良好", "满分", "pass", "passed"}
FAILING_RESULTS = {"不及格", "不合格", "未通过", "未及格", "fail", "failed"}


def feishu_grade_status(result_text: str) -> str:
    cleaned = result_text.strip()
    if not cleaned:
        return "sync_pending"
    lowered = cleaned.lower()
    if lowered in FAILING_RESULTS or any(word in cleaned for word in ("不及格", "不合格", "未通过", "未及格")):
        return "returned"
    if lowered in PASSING_RESULTS or any(word in cleaned for word in ("及格", "合格", "通过")):
        return "passed"
    return "submitted"


def replacement(previous, source):
    target_status = feishu_grade_status(source["result"])
    old = (previous or {}).get("feishuResult") or {}
    if old.get("fingerprint") == source["fingerprint"]:
        if not previous or previous.get("reviewedAt") or previous.get("status") != "submitted" or target_status == "submitted":
            return None
    # Read order and page order must not decide which attempt is current.
    if (old.get("submittedMs", 0), old.get("recordId", "")) > (source["submittedMs"], source["recordId"]):
        return None
    timestamp = datetime.fromtimestamp(source["submittedMs"] / 1000, UTC).isoformat()
    return dict(id=str(uuid4()), text=source["result"], links=[], files=[], time=timestamp, submittedAt=timestamp,
                status=target_status, revision=(previous or {}).get("revision", 0) + 1,
                expectedXp=0, awardedXp=0, feedback="", feishuResult=source, syncedAt=now().isoformat())


def ingest(session, settings, records, form_quiz_sets=None):
    from journey_api.academy_homework_models import AcademyHomework, AcademyHomeworkRecipient, AcademyHomeworkSubmission
    from journey_api.course_learning import new_state
    from journey_api.models import (Assignment, AssignmentStatus, Enrollment, EnrollmentStatus,
        Submission, SubmissionVersion, TaskDefinition, TaskDefinitionStatus, TaskVersion)
    from journey_api.review_admin_models import PublishedTaskContent, ReviewAdminTask
    form_map = form_quiz_sets or {}
    org = settings.feishu_learner_organization_id
    if not org:
        fail("尚未配置公司组织，无法匹配飞书学员。", 503)
    latest = {}
    invalid = 0
    for raw in records:
        parsed = normalize_result(raw)
        if not parsed:
            invalid += 1
            continue
        open_id, source = parsed
        k = open_id, source["quizSet"]
        old = latest.get(k)
        if old is None or (source["submittedMs"], source["recordId"]) > (old["submittedMs"], old["recordId"]):
            latest[k] = source
    targets = defaultdict(list)
    form_targets = defaultdict(list)
    unbound = []
    courses = session.scalars(select(WorkspaceCourse).where(WorkspaceCourse.organization_id == org,
        WorkspaceCourse.scope.in_(("academy", "village")), WorkspaceCourse.live.is_not(None))).all()
    published_works = session.scalars(select(AcademyHomework).where(
        AcademyHomework.organization_id == org, AcademyHomework.status == "published")).all()
    course_ids = {c.id for c in courses}

    def register_form_tokens(entry, links, explicit_quiz):
        for tok in share_tokens(links, explicit_quiz):
            mapped_quiz = form_map.get(tok)
            if mapped_quiz and entry not in form_targets[mapped_quiz]:
                form_targets[mapped_quiz].append(entry)

    for c in courses:
        c_unbound = []
        for ch in c.live["chapters"]:
            for task in chapter_assessments(ch):
                entry = (c.id, ch["id"], task["id"], None)
                register_form_tokens(entry, task.get("links", []), task.get("feishuQuizSet", ""))
                if task.get("feishuQuizSet"):
                    targets[task["feishuQuizSet"]].append(entry)
                else:
                    link_names = tuple(v.strip() for v in (task.get("linkTitles") or {}).values() if isinstance(v, str) and v.strip())
                    c_unbound.append((entry, (c.live.get("title") or "").strip(), (ch.get("title") or "").strip(), (task.get("prompt") or "").strip(), link_names))
        for w in published_works:
            if w.course_id == c.id and not w.content.get("feishuQuizSet"):
                link_names = tuple(v.strip() for v in (w.content.get("linkTitles") or {}).values() if isinstance(v, str) and v.strip())
                c_unbound.append(((w.course_id, None, None, w.id), (c.live.get("title") or "").strip(),
                                  (w.content.get("chapterTitle") or "").strip(), (w.content.get("title") or "").strip(), link_names))
        for entry, c_title, ch_title, item_title, link_names in c_unbound:
            unbound.append((entry, c_title, ch_title, item_title, link_names, len(c_unbound)))
    for w in published_works:
        if w.course_id in course_ids:
            entry = (w.course_id, None, None, w.id)
            register_form_tokens(entry, w.content.get("links", []), w.content.get("feishuQuizSet", ""))
            if w.content.get("feishuQuizSet"):
                targets[w.content["feishuQuizSet"]].append(entry)

    novice_rows = session.execute(
        select(TaskVersion.id, TaskVersion.task_definition_id, TaskVersion.version, PublishedTaskContent.content,
               ReviewAdminTask.status, TaskDefinition.status)
        .join(PublishedTaskContent, PublishedTaskContent.task_version_id == TaskVersion.id)
        .join(TaskDefinition, TaskDefinition.id == TaskVersion.task_definition_id)
        .outerjoin(ReviewAdminTask, ReviewAdminTask.task_definition_id == TaskVersion.task_definition_id)
        .where(
            TaskVersion.organization_id == org,
            PublishedTaskContent.organization_id == org,
            PublishedTaskContent.content["camp"].as_string() == "novice",
            PublishedTaskContent.content["completionMode"].as_string() == "form",
        )
        .order_by(TaskVersion.task_definition_id, TaskVersion.version.desc())
    ).all()
    claimed_novice_versions = set(session.scalars(
        select(Assignment.task_version_id).join(Enrollment, Enrollment.id == Assignment.enrollment_id).where(
            Assignment.organization_id == org,
            Enrollment.organization_id == org,
            Enrollment.novice_task_id.is_not(None),
            Assignment.status.in_([AssignmentStatus.IN_PROGRESS, AssignmentStatus.NEEDS_REVISION]),
        )
    ))
    novice_by_def = {}
    for ver_id, def_id, ver_no, snap_content, admin_status, def_status in novice_rows:
        is_live = admin_status == "published" and def_status == TaskDefinitionStatus.PUBLISHED
        is_claimed = ver_id in claimed_novice_versions
        if not is_live and not is_claimed:
            continue
        if def_id not in novice_by_def:
            novice_by_def[def_id] = {"content": snap_content, "urls": []}
        url = (snap_content.get("assessmentUrl") or "").strip()
        if url and url not in novice_by_def[def_id]["urls"]:
            novice_by_def[def_id]["urls"].append(url)
    for def_id, info in novice_by_def.items():
        snap_content = info["content"]
        entry = (def_id, "__novice_task__", None, None)
        register_form_tokens(entry, info["urls"], snap_content.get("feishuQuizSet", ""))
        if snap_content.get("feishuQuizSet"):
            targets[snap_content["feishuQuizSet"]].append(entry)
        else:
            form_title = (snap_content.get("assessmentTitle") or "").strip()
            link_names = (form_title,) if form_title else ()
            unbound.append((entry, (snap_content.get("title") or "").strip(), "", form_title, link_names, 1))
    def fallback_matches(quiz):
        exact = [entry for entry, c_title, ch_title, item_title, link_names, _ in unbound
                 if quiz in ({c_title, f"{c_title}课后作业", ch_title, f"{ch_title}课后作业", item_title, f"{item_title}课后作业", *link_names} - {"", "课后作业"})]
        if exact:
            return exact
        return [entry for entry, c_title, _, _, _, count in unbound if count == 1 and len(c_title) >= 2 and c_title in quiz]

    def task_matches_quiz(explicit_quiz, links, quiz):
        if explicit_quiz == quiz:
            return True
        if any(form_map.get(tok) == quiz for tok in share_tokens(links, explicit_quiz)):
            return True
        return not explicit_quiz

    changed = unmatched = ambiguous = 0
    for (open_id, quiz), source in sorted(latest.items()):
        explicit = targets.get(quiz)
        by_form = form_targets.get(quiz) if not explicit else None
        matches = explicit or by_form or fallback_matches(quiz)
        if not matches or (not by_form and len(matches) != 1):
            ambiguous += int(len(matches) > 1 and not by_form)
            unmatched += int(not matches)
            continue
        identity = session.scalar(select(ExternalIdentity).join(User, User.id == ExternalIdentity.user_id).where(
            ExternalIdentity.organization_id == org, ExternalIdentity.provider == "FEISHU", ExternalIdentity.revoked_at.is_(None),
            ExternalIdentity.subject == directory_subject(open_id), User.status == UserStatus.ACTIVE))
        if identity is None:
            unmatched += 1
            continue
        principal = identity.user_id
        lock_learning_round(session, principal)
        owner = inherited_learner_ids(session, org, [principal]).get(principal, principal)
        course_cutoff = course_reset_cutoff(session, org, principal)
        novice_cutoff = None
        novice_cutoff_checked = False
        for cid, chid, tid, wid in matches:
            if chid == "__novice_task__":
                if not novice_cutoff_checked:
                    novice_cutoff = course_reset_cutoff(session, org, principal, section="novice")
                    novice_cutoff_checked = True
                if novice_cutoff and source["submittedMs"] <= novice_cutoff.timestamp() * 1000:
                    continue
                enrollment = session.scalar(select(Enrollment).where(
                    Enrollment.organization_id == org,
                    Enrollment.novice_task_id == cid,
                    Enrollment.learner_id.in_((owner, principal)),
                ).order_by(Enrollment.learner_id != owner).with_for_update())
                if enrollment is None:
                    continue
                assignment = session.scalar(select(Assignment).where(
                    Assignment.enrollment_id == enrollment.id,
                    Assignment.task_definition_id == cid,
                    Assignment.organization_id == org,
                ).with_for_update())
                if not assignment or assignment.status in (AssignmentStatus.COMPLETED, AssignmentStatus.CANCELLED):
                    continue
                snap = session.get(PublishedTaskContent, assignment.task_version_id)
                if not snap or snap.content.get("completionMode") != "form":
                    continue
                if not task_matches_quiz(snap.content.get("feishuQuizSet", ""), [snap.content.get("assessmentUrl", "")], quiz):
                    continue
                submission = session.scalar(select(Submission).where(
                    Submission.assignment_id == assignment.id,
                    Submission.organization_id == org,
                ).with_for_update())
                latest_sv = (session.scalar(select(SubmissionVersion).where(
                    SubmissionVersion.submission_id == submission.id,
                    SubmissionVersion.version_no == submission.current_version_no,
                )) if submission and submission.current_version_no > 0 else None)
                old_feishu = {}
                if latest_sv and latest_sv.body:
                    try:
                        parsed_body = json.loads(latest_sv.body)
                        if isinstance(parsed_body, dict) and isinstance(parsed_body.get("feishuResult"), dict):
                            old_feishu = parsed_body["feishuResult"]
                    except ValueError:
                        old_feishu = {}
                if (old_feishu.get("submittedMs", 0), old_feishu.get("recordId", "")) > (source["submittedMs"], source["recordId"]):
                    continue
                grade_status = feishu_grade_status(source["result"])
                target_status = (AssignmentStatus.COMPLETED if grade_status == "passed"
                                 else AssignmentStatus.NEEDS_REVISION if grade_status == "returned"
                                 else AssignmentStatus.IN_PROGRESS)
                if old_feishu.get("fingerprint") == source["fingerprint"] and assignment.status == target_status:
                    continue
                if submission is None:
                    submission = Submission(id=uuid4(), organization_id=org, assignment_id=assignment.id, current_version_no=0)
                    session.add(submission)
                    session.flush()
                version_no = submission.current_version_no + 1
                session.add(SubmissionVersion(
                    id=uuid4(),
                    submission_id=submission.id,
                    version_no=version_no,
                    body=json.dumps({"kind": "NOVICE_FEISHU_FORM", "feishuResult": source,
                                     "syncedAt": now().isoformat()}, ensure_ascii=False),
                    created_by=enrollment.learner_id,
                    created_at=datetime.fromtimestamp(source["submittedMs"] / 1000, UTC),
                ))
                submission.current_version_no = version_no
                assignment.status = target_status
                assignment.revision += 1
                if target_status == AssignmentStatus.COMPLETED:
                    enrollment.status = EnrollmentStatus.COMPLETED
                    enrollment.revision += 1
                changed += 1
                continue
            if course_cutoff and source["submittedMs"] <= course_cutoff.timestamp() * 1000:
                continue  # Never resurrect a reset learner's pre-reset answers.
            c = session.scalar(select(WorkspaceCourse).where(WorkspaceCourse.id == cid).with_for_update())
            session.refresh(c)
            if not c.live:
                continue
            if wid:
                w = session.get(AcademyHomework, wid, with_for_update=True)
                if w.status != "published" or not task_matches_quiz(w.content.get("feishuQuizSet", ""), w.content.get("links", []), quiz) or not session.get(AcademyHomeworkRecipient, (wid, principal)):
                    continue
            else:
                ch = next((ch for ch in c.live["chapters"] if ch["id"] == chid), None)
                if not ch or not any(t["id"] == tid and task_matches_quiz(t.get("feishuQuizSet", ""), t.get("links", []), quiz) for t in chapter_assessments(ch)):
                    continue
            record = session.get(CourseStudyRecord, (cid, owner, c.live["learningRevision"]), with_for_update=True)
            if record and record.state.get("completionReview"):
                continue  # A finalized course and its award remain immutable on repeated sync.
            if wid:
                sub = session.get(AcademyHomeworkSubmission, (wid, owner), with_for_update=True)
                prev = dict(sub.content, status=sub.status, revision=sub.revision) if sub else None
                answer = replacement(prev, source)
                if not answer:
                    continue
                same_attempt = (prev or {}).get("feishuResult", {}).get("fingerprint") == source["fingerprint"]
                history = [*(prev or {}).get("history", []), *([{k:v for k,v in prev.items() if k != "history"}] if prev and not same_attempt else [])]
                sub = sub or AcademyHomeworkSubmission(work_id=wid, user_id=owner)
                sub.status, sub.revision = answer["status"], answer["revision"]
                sub.content = {**answer, "history": history}
                session.add(sub)
            else:
                record = record or CourseStudyRecord(course_id=cid, user_id=owner, revision=c.live["learningRevision"], state=new_state())
                state = deepcopy(record.state)
                cs = state["chapters"].setdefault(chid, {"reflection": None})
                prev = assessment_answer(cs, tid)
                answer = replacement(prev, source)
                if not answer:
                    continue
                if prev and (prev.get("feishuResult") or {}).get("fingerprint") != source["fingerprint"]:
                    cs.setdefault("assessmentReviewHistory", {}).setdefault(tid, []).append(prev)
                put_answer(cs, tid, answer)
                state["updatedAt"] = now().isoformat()
                record.state = state
                session.add(record)
                if c.scope == "village":
                    from types import SimpleNamespace
                    from journey_api.course_learning import settle
                    settle(session, SimpleNamespace(id=owner, organization_id=org), c, state)
            changed += 1
    session.commit()
    return dict(updated=changed, unmatched=unmatched, ambiguous=ambiguous, invalid=invalid,
                quizSets=sorted({quiz for _, quiz in latest}))


def sync_results(settings=None):
    settings = settings or get_settings()
    if not settings.academy_results_enabled:
        return sync_status(settings)
    if not _guard.acquire(blocking=False):
        return sync_status(settings)
    try:
        gateway = results_gateway(settings)
        records = read_results(settings, gateway)
        try:
            form_map = read_quiz_form_catalog(settings, gateway)
        except Exception:
            form_map = {}
        with SessionLocal() as session:
            if session.get_bind().dialect.name == "postgresql":
                if not session.scalar(sql_text("SELECT pg_try_advisory_xact_lock(74107102)")):
                    return sync_status(settings)
            result = ingest(session, settings, records, form_quiz_sets=form_map)
        _status.update(result, lastSuccessAt=now().isoformat(), error="")
    except ApiError as exc:
        code = (exc.details or {}).get("provider_code")
        if exc.code == "ACADEMY_RESULTS_LOGIN_NOT_CONFIGURED":
            message = "本地尚未配置 Journey 飞书登录应用，请检查登录应用凭据。"
        elif code in (99991672, 99991676, 91403, 1254302):
            message = "Journey 登录应用的成绩读取权限不足，请确认多维表格只读权限已生效，并授予该应用成绩表的阅读权限。"
        else:
            message = "飞书成绩同步失败，请检查 Journey 登录应用配置、成绩表权限和字段设置后重试。"
        _status.update(error=message)
        logger.warning("academy.results.failed code=%s", exc.code)
    except Exception as exc:
        _status.update(error="成绩同步暂时失败，请稍后重试。")
        logger.warning("academy.results.failed type=%s", type(exc).__name__)
    finally:
        _guard.release()
    return sync_status(settings)


def sync_status(settings=None):
    settings = settings or get_settings()
    return dict(_status, enabled=settings.academy_results_enabled)


def start_results_worker(settings):
    if not settings.academy_results_enabled or settings.app_env == "test":
        return lambda: None
    stop = Event()
    def run():
        while not stop.is_set():
            sync_results(settings)
            stop.wait(60)
    thread = Thread(target=run, name="academy-results", daemon=True)
    thread.start()
    def close():
        stop.set()
        thread.join(timeout=5)
    return close


@router.get("/api/v1/ops/academy-results", dependencies=[Depends(require_staff_entry)])
def staff_status(request: Request, actor: Actor = Depends(get_actor)):
    if actor.organization_id != get_settings().feishu_learner_organization_id:
        fail("当前组织未配置成绩同步。", 403)
    return envelope(request, sync_status())


@router.post("/api/v1/ops/academy-results", dependencies=[Depends(require_staff_entry)])
def staff_sync(request: Request, actor: Actor = Depends(get_actor)):
    # Only company staff can cause a source read. The same org boundary as the source worker applies.
    if actor.organization_id != get_settings().feishu_learner_organization_id:
        fail("当前组织未配置成绩同步。", 403)
    return envelope(request, sync_results())


@router.get("/api/v1/me/academy-results/{course_id}")
def feedback(course_id: str, request: Request, sync: bool = False, actor: Actor = Depends(get_actor), session: Session = Depends(get_db)):
    from journey_api.academy_homework_routes import inbox
    from journey_api.course_learning import access
    from journey_api.course_workspace_content import identifier
    require_role(actor, Role.LEARNER)
    require_company_learner(actor)
    if actor.entry_role != Role.LEARNER:
        fail("请从学员端查看作业反馈。", 403)
    settings = get_settings()
    if sync and settings.academy_results_enabled and actor.organization_id == settings.feishu_learner_organization_id:
        sync_results(settings)
        session.expire_all()
    c = session.scalar(select(WorkspaceCourse).where(
        WorkspaceCourse.id == identifier(course_id),
        WorkspaceCourse.draft["status"].as_string().is_distinct_from("deleted"),
        WorkspaceCourse.organization_id == actor.organization_id,
        WorkspaceCourse.scope.in_(("academy", "village")),
        WorkspaceCourse.live.is_not(None),
    ))
    if not c:
        fail("课程不存在或已下架。", 404)
    access(session, actor, c)
    record = session.get(CourseStudyRecord, (c.id, actor.learner_record_id, c.live["learningRevision"]))
    rows = []
    for ch in c.live["chapters"]:
        state = (record.state if record else {}).get("chapters", {}).get(ch["id"], {})
        for task in chapter_assessments(ch):
            answer = assessment_answer(state, task["id"])
            rows.append(dict(id=ch["id"] + "/" + task["id"], title=task["prompt"] or "课后作业", chapterTitle=ch["title"],
                quizSet=task.get("feishuQuizSet", ""), submission=answer,
                history=state.get("assessmentReviewHistory", {}).get(task["id"], [])))
    if c.scope == "academy":
        for work in inbox(session, actor)["works"]:
            if work["courseId"] == str(c.id):
                sub = work.get("submission")
                rows.append(dict(id=work["id"], title=work["title"], chapterTitle=work.get("chapterTitle", ""),
                    quizSet=work.get("feishuQuizSet", ""), submission=sub, history=(sub or {}).get("history", [])))
    status = sync_status()
    return envelope(request, dict(rows=rows, sync={k:status[k] for k in ("enabled", "lastSuccessAt", "error")}))
