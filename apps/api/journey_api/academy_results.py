"""Read Feishu grades, match coursework and leave final course rewards to review."""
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

from journey_api.academy_material_names import form_titles, material_names
from journey_api.academy_progress import completion_receipt, manual_statuses
from journey_api.academy_routes import fail, now, require_staff_entry
from journey_api.account_learning_owner import course_reset_cutoff, lock_learning_round
from journey_api.auth import Actor, get_actor, inherited_learner_ids, require_company_learner, require_role
from journey_api.config import get_settings
from journey_api.course_answers import assessment_answer, assessment_passed, put_answer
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
    """Explicit quiz bindings are still supported for Village courses."""
    return text(raw.get("feishuQuizSet"), 240)


def _course_names(course):
    for chapter in course["chapters"]:
        for task in chapter_assessments(chapter):
            if course["scope"] == "academy":
                yield from form_titles(task)
            elif task.get("feishuQuizSet"):
                yield task["feishuQuizSet"]


def ensure_unique_bindings(session, organization_id, course_id, course, *, work_id=None, work=None):
    """Validate within this publication and against the organization's live assignments."""
    from journey_api.academy_homework_models import AcademyHomework

    requested = set()
    for name in form_titles(work) if work is not None else _course_names(course):
        if not name:
            fail("请填写飞书表单的材料名称，须与飞书成绩表中的「套题」完全一致。")
        if name in requested:
            fail(f"材料名称「{name}」重复，请使用不同的名称。", 409)
        requested.add(name)
    if not requested:
        return

    # Serialise the check and publication, including approval of previously submitted drafts.
    if session.get_bind().dialect.name == "postgresql":
        session.execute(sql_text("SELECT pg_advisory_xact_lock(74107101)"))
    occupied = set()
    for cid, live in session.execute(select(WorkspaceCourse.id, WorkspaceCourse.live).where(
            WorkspaceCourse.organization_id == organization_id, WorkspaceCourse.scope.in_(("academy", "village")),
            WorkspaceCourse.live.is_not(None))):
        if cid == course_id and work_id is None:
            continue
        occupied.update(_course_names(live))
    for wid, content in session.execute(select(AcademyHomework.id, AcademyHomework.content).where(
            AcademyHomework.organization_id == organization_id, AcademyHomework.status == "published")):
        if wid != work_id:
            occupied.update(material_names(content))
    duplicate = min(requested & occupied, default=None)
    if duplicate:
        fail(f"材料名称「{duplicate}」已被其他作业使用，请使用不同的名称。", 409)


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


def ingest(session, settings, records, form_quiz_sets=None, *, catalog_loader=None):
    from journey_api.academy_homework_models import AcademyHomework, AcademyHomeworkRecipient, AcademyHomeworkSubmission
    from journey_api.course_learning import new_state
    from journey_api.models import (Assignment, AssignmentStatus, Enrollment, EnrollmentStatus,
        Submission, SubmissionVersion, TaskDefinition, TaskDefinitionStatus, TaskVersion)
    from journey_api.review_admin_models import PublishedTaskContent, ReviewAdminTask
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
    academy_targets = defaultdict(list)
    village_targets = defaultdict(list)
    village_form_targets = defaultdict(list)
    village_unbound = []
    courses = session.scalars(select(WorkspaceCourse).where(WorkspaceCourse.organization_id == org,
        WorkspaceCourse.scope.in_(("academy", "village")), WorkspaceCourse.live.is_not(None),
        WorkspaceCourse.draft["status"].as_string().is_distinct_from("deleted"))).all()
    published_works = session.scalars(select(AcademyHomework).where(
        AcademyHomework.organization_id == org, AcademyHomework.status == "published")).all()
    academy_ids = {c.id for c in courses if c.scope == "academy"}

    def village_catalog():
        nonlocal form_quiz_sets
        if form_quiz_sets is None:
            form_quiz_sets = catalog_loader() if catalog_loader else {}
        return form_quiz_sets

    def register_village_form(entry, links, explicit_quiz):
        for tok in share_tokens(links, explicit_quiz):
            mapped_quiz = village_catalog().get(tok)
            if mapped_quiz and entry not in village_form_targets[mapped_quiz]:
                village_form_targets[mapped_quiz].append(entry)

    def register_academy(entry, task):
        # Keep duplicate names even within a task. A grade identifies a single form by name only.
        for name in material_names(task):
            academy_targets[name].append(entry)

    for c in courses:
        c_unbound = []
        for ch in c.live["chapters"]:
            for task in chapter_assessments(ch):
                entry = (c.id, ch["id"], task["id"], None)
                if c.scope == "academy":
                    register_academy(entry, task)
                    continue
                register_village_form(entry, task.get("links", []), task.get("feishuQuizSet", ""))
                if task.get("feishuQuizSet"):
                    village_targets[task["feishuQuizSet"]].append(entry)
                else:
                    link_names = tuple(v.strip() for v in (task.get("linkTitles") or {}).values() if isinstance(v, str) and v.strip())
                    c_unbound.append((entry, (c.live.get("title") or "").strip(), (ch.get("title") or "").strip(), (task.get("prompt") or "").strip(), link_names))
        for entry, c_title, ch_title, item_title, link_names in c_unbound:
            village_unbound.append((entry, c_title, ch_title, item_title, link_names, len(c_unbound)))
    for w in published_works:
        if w.course_id in academy_ids:
            register_academy((w.course_id, None, None, w.id), w.content)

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
        register_village_form(entry, info["urls"], snap_content.get("feishuQuizSet", ""))
        if snap_content.get("feishuQuizSet"):
            village_targets[snap_content["feishuQuizSet"]].append(entry)
        else:
            form_title = (snap_content.get("assessmentTitle") or "").strip()
            link_names = (form_title,) if form_title else ()
            village_unbound.append((entry, (snap_content.get("title") or "").strip(), "", form_title, link_names, 1))

    def village_fallback_matches(quiz):
        exact = [entry for entry, c_title, ch_title, item_title, link_names, _ in village_unbound
                 if quiz in ({c_title, f"{c_title}课后作业", ch_title, f"{ch_title}课后作业", item_title, f"{item_title}课后作业", *link_names} - {"", "课后作业"})]
        if exact:
            return exact
        return [entry for entry, c_title, _, _, _, count in village_unbound if count == 1 and len(c_title) >= 2 and c_title in quiz]

    def village_task_matches_quiz(explicit_quiz, links, quiz):
        if explicit_quiz == quiz:
            return True
        if any(village_catalog().get(tok) == quiz for tok in share_tokens(links, explicit_quiz)):
            return True
        return not explicit_quiz

    changed = unmatched = ambiguous = 0
    for (open_id, quiz), source in sorted(latest.items()):
        academy = academy_targets.get(quiz)
        explicit = village_targets.get(quiz)
        by_form = village_form_targets.get(quiz) if not explicit else None
        village = explicit or by_form or village_fallback_matches(quiz)
        matches = academy or village
        if not matches:
            unmatched += 1
            continue
        if (academy and village) or (not by_form and len(matches) != 1):
            ambiguous += 1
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
                if not village_task_matches_quiz(snap.content.get("feishuQuizSet", ""), [snap.content.get("assessmentUrl", "")], quiz):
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
            # Recheck the current published material after locking, in case it changed during sync.
            c = session.get(WorkspaceCourse, cid, with_for_update=True, populate_existing=True)
            if (not c or not c.live or c.organization_id != org or c.draft.get("status") == "deleted"
                    or c.scope != ("academy" if academy else "village")):
                continue
            if wid:
                w = session.get(AcademyHomework, wid, with_for_update=True, populate_existing=True)
                if (not w or w.organization_id != org or w.course_id != cid or w.status != "published"
                        or material_names(w.content).count(quiz) != 1
                        or not session.get(AcademyHomeworkRecipient, (wid, principal))):
                    continue
            else:
                ch = next((ch for ch in c.live["chapters"] if ch["id"] == chid), None)
                task = next((t for t in chapter_assessments(ch) if t["id"] == tid), None) if ch else None
                if not task:
                    continue
                if c.scope == "academy":
                    if material_names(task).count(quiz) != 1:
                        continue
                elif not village_task_matches_quiz(task.get("feishuQuizSet", ""), task.get("links", []), quiz):
                    continue
            record = session.get(CourseStudyRecord, (cid, owner, c.live["learningRevision"]), with_for_update=True)
            if record and (record.state.get("completionReview") or completion_receipt(record.state)):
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
                # Rebinding a passed task must not import an older attempt from the
                # replacement form over the learner's earned result. Empty tasks
                # still accept historical grades, and new attempts follow normal sync.
                if (c.scope == "academy" and assessment_passed(prev)
                        and (prev.get("feishuResult") or {}).get("quizSet") not in material_names(task)
                        and c.live.get("updatedAt")
                        and source["submittedMs"] <= datetime.fromisoformat(c.live["updatedAt"]).timestamp() * 1000):
                    continue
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

        def load_village_catalog():
            try:
                return read_quiz_form_catalog(settings, gateway)
            except Exception:
                return {}

        with SessionLocal() as session:
            if session.get_bind().dialect.name == "postgresql":
                if not session.scalar(sql_text("SELECT pg_try_advisory_xact_lock(74107102)")):
                    return sync_status(settings)
            result = ingest(session, settings, records, catalog_loader=load_village_catalog)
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


def academy_feedback_quiz(task, submission):
    names = material_names(task)
    if len(names) == 1:
        return names[0]
    matched = ((submission or {}).get("feishuResult") or {}).get("quizSet")
    return matched if matched and names.count(matched) == 1 else ""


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
    choices = manual_statuses(record.state if record else None)
    rows = []
    for ch in c.live["chapters"]:
        state = (record.state if record else {}).get("chapters", {}).get(ch["id"], {})
        for task in chapter_assessments(ch):
            answer = assessment_answer(state, task["id"])
            manual = choices.get(f"assessment:{ch['id']}:{task['id']}")
            rows.append(dict(id=ch["id"] + "/" + task["id"], title=task["prompt"] or "课后作业", chapterTitle=ch["title"],
                **({"manualStatus": manual} if manual else {}),
                quizSet=academy_feedback_quiz(task, answer) if c.scope == "academy" else task.get("feishuQuizSet", ""),
                submission=answer,
                history=state.get("assessmentReviewHistory", {}).get(task["id"], [])))
    if c.scope == "academy":
        for work in inbox(session, actor)["works"]:
            if work["courseId"] == str(c.id):
                sub = work.get("submission")
                rows.append(dict(id=work["id"], title=work["title"], chapterTitle=work.get("chapterTitle", ""),
                    **({"manualStatus": work["manualStatus"]} if work.get("manualStatus") else {}),
                    quizSet=academy_feedback_quiz(work, sub), submission=sub, history=(sub or {}).get("history", [])))
    status = sync_status()
    return envelope(request, dict(rows=rows, sync={k:status[k] for k in ("enabled", "lastSuccessAt", "error")}))
