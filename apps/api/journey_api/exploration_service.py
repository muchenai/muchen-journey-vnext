"""Dynamic exploration uses pinned tasks and explicit human or AI provenance."""
import copy
import secrets
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pydantic import Field
from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError
from journey_api.config import get_settings
from journey_api.errors import ApiError
from journey_api.exploration_models import ExplorationCatalogTask, ExplorationMaterial, ExplorationProgress, ExplorationSelfCheck, ExplorationWork
from journey_api.identity import utc_now
from journey_api.models import (AISelfCheck, Assignment, AssignmentStatus, CompletionCode, Decision, Enrollment,
    EnrollmentStatus, Evaluation, Organization, Role, RoleAssignment, Submission, SubmissionDraft,
    SubmissionVersion, TaskDefinition, TaskVersion, User, UserStatus)
from journey_api.review_admin_models import PublishedTaskContent, ReviewAdminTask
from journey_api.schemas import LearningMaterialInput, PublishTaskVersionCommand

TREASURES = ("compass", "crystal", "starmap", "key")
BEIJING_TIME = timezone(timedelta(hours=8))
GRADUATION_TIME_NOTICE = "毕业码将于14:00开放领取。"
# This imported course is the sign-out boundary. Other check-in courses remain
# ordinary tasks, and editing this course's title does not change its identity.
TRAINING_CHECKOUT_TASK_KEY = "EXPLORATION-DYNAMIC-20261117-08"
MAX_MATERIAL_BYTES = 100 * 1024 * 1024
DEFAULT_REQUIREMENTS = {
    "learning": ["打开并学习全部有效学习材料。", "学完后点击进入下一板块，无需文字作业或人工审核。"],
    "checkin": ["完成培训签退，并成功进入项目培训群。", "确认已经进入项目培训群后完成本任务，无需文字作业。"],
    "assessment": ["打开测试文档，按文档要求完成测试。", "提交测试结果、结果链接或简短说明，等待审核。"],
}
SEED_REQUIREMENTS = {
    "learning": ["逐项打开并学习本任务的学习材料。", "学完后进入下一板块，无需提交文字作业或等待人工审核。"],
    "checkin": ["扫码签退，填写的手机号须与招聘时预留号码一致。",
        "签退后查看入项邀请、项目信息和负责人，并加入项目培训群；看不到项目请在培训群反馈。",
        "确认已经成功进入项目培训群后，完成培训签退。"],
    "assessment": ["阅读福利与实用信息学习材料。", "打开培训测试文档，按文档要求完成测试。",
        "提交测试结果、结果截图链接或简短说明，等待审核。"],
}
AI_ASSESSMENT_REQUIREMENTS = [
    "打开测试文档，按文档要求完成测试。",
    "按发布人员配置的评分标准进行 AI 评测，达到通过分数后自动完成任务。",
]
HANDOUT_REQUIREMENTS = ["阅读任务文件中的讲义，学完后点击「完成任务」。"]
SUBMISSION_COMPLETION_FEEDBACK = "已收到任务成果，本次任务已完成。"


def default_requirements(mode, *, seed=False):
    return list((SEED_REQUIREMENTS if seed else DEFAULT_REQUIREMENTS)[mode])


def completion_mode(content):
    mode = content.get("completionMode") or "assessment"
    return "learning" if mode == "assessment" and content.get("taskFiles") else mode


def assessment_requirements(content, supplied):
    """Update generated instructions without replacing publisher-authored ones."""
    if completion_mode(content) == "learning" and content.get("taskFiles") and supplied in (
            DEFAULT_REQUIREMENTS["assessment"], SEED_REQUIREMENTS["assessment"], AI_ASSESSMENT_REQUIREMENTS):
        return list(HANDOUT_REQUIREMENTS)
    if completion_mode(content) == "learning" and supplied in (
            DEFAULT_REQUIREMENTS["learning"], SEED_REQUIREMENTS["learning"], HANDOUT_REQUIREMENTS):
        if content.get("taskFiles"):
            return list(HANDOUT_REQUIREMENTS)
        if supplied == HANDOUT_REQUIREMENTS:
            return default_requirements("learning")
    if ((content.get("completionMode") or "assessment") == "assessment"
            and content.get("reviewMode") == "ai"
            and supplied in (DEFAULT_REQUIREMENTS["assessment"], SEED_REQUIREMENTS["assessment"],
                AI_ASSESSMENT_REQUIREMENTS)):
        return list(AI_ASSESSMENT_REQUIREMENTS)
    if ((content.get("completionMode") or "assessment") == "assessment"
            and content.get("reviewMode") != "ai" and supplied == AI_ASSESSMENT_REQUIREMENTS):
        return default_requirements("assessment")
    return list(supplied)


def requirements_for_save(content, previous, *, seed=False):
    mode = content.get("completionMode") or "assessment"
    previous = previous if previous.get("camp") == "exploration" else {}
    previous_mode = previous.get("completionMode") or "assessment"
    inherited = previous.get("requirements") or default_requirements(previous_mode, seed=seed)
    supplied = content.get("requirements") or []
    if previous and mode == previous_mode:
        return assessment_requirements(content, supplied or inherited)
    if supplied and supplied != inherited:
        return assessment_requirements(content, supplied)
    return assessment_requirements(content, default_requirements(mode))


class ExplorationPublicationCommand(PublishTaskVersionCommand):
    title: str = Field(min_length=1, max_length=60)
    purpose: str = Field(min_length=1, max_length=2000)
    learner_outcome: str = Field(min_length=1, max_length=2000)
    # Twenty learning materials, twenty task files, and one legacy test link.
    learning_materials: list[LearningMaterialInput] = Field(default_factory=list, max_length=41)


def publication_command(content, **values):
    schema = ExplorationPublicationCommand if content.get("camp") == "exploration" else PublishTaskVersionCommand
    return schema(**values)


def ensure_published_camp(session, definition, requested_camp):
    version = session.scalar(select(TaskVersion).where(TaskVersion.task_definition_id == definition.id,
        TaskVersion.organization_id == definition.organization_id).order_by(TaskVersion.version.desc()).limit(1))
    if not version:
        return
    published = session.get(PublishedTaskContent, version.id)
    from journey_api.review_camps import task_camp
    original = published.content.get("camp", "novice") if published else task_camp(definition, None)
    if requested_camp != original:
        raise ApiError(409, "CAMP_FIXED", "已发布的任务不能更换营地，请复制为新任务。")


def validate_material_references(session, organization_id, content):
    for material in [*content.get("materials", []), *content.get("taskFiles", [])]:
        url = material.get("url", "")
        if not url.startswith("exploration-material:"):
            continue
        stored = session.get(ExplorationMaterial, uuid.UUID(url.split(":", 1)[1]))
        if (not stored or not stored.complete or stored.organization_id != organization_id
                or stored.purpose != content.get("camp", "exploration")
                or stored.purpose == "novice" and not stored.mime.startswith("video/")):
            raise ApiError(422, "INVALID_MATERIAL", "学习材料或任务文件不存在，或无权使用。")
        material.update(name=material["name"].strip(), mime=stored.mime, size=stored.size)


def task_files(content):
    return [] if content.get("completionMode") == "checkin" else content.get("taskFiles", [])


def _catalog_rows(session, organization_id, *, user_id=None):
    """Return published rows, optionally including this learner's retained work."""
    visible = ReviewAdminTask.status == "published"
    if user_id is not None:
        owned = select(ExplorationWork.task_id).where(ExplorationWork.organization_id == organization_id,
            ExplorationWork.user_id == user_id)
        visible = or_(visible, and_(ReviewAdminTask.status != "deleted", ExplorationCatalogTask.task_id.in_(owned)))
    return list(session.scalars(select(ExplorationCatalogTask).join(ReviewAdminTask,
        ReviewAdminTask.task_definition_id == ExplorationCatalogTask.task_id).where(
        ExplorationCatalogTask.organization_id == organization_id,
        ReviewAdminTask.organization_id == organization_id,
        ReviewAdminTask.content["camp"].as_string() == "exploration",
        visible).order_by(ExplorationCatalogTask.position, ExplorationCatalogTask.task_id)
        .execution_options(populate_existing=True)))


def _checkout_last(session, organization_id, rows):
    checkout_id = session.scalar(select(TaskDefinition.id).where(
        TaskDefinition.organization_id == organization_id, TaskDefinition.stable_key == TRAINING_CHECKOUT_TASK_KEY))
    # A stable partition preserves the requested relative order of normal tasks.
    return sorted(rows, key=lambda row: row.task_id == checkout_id)


def normalize_catalog_order(session, organization_id, *, rows=None):
    """Persist only catalog positions; caller owns the transaction.

    Publications and an explicit local repair use this same boundary rule. Reads
    use the projection below so old catalogs are correct before any repair runs.
    """
    session.scalar(select(Organization.id).where(Organization.id == organization_id).with_for_update())
    rows = _checkout_last(session, organization_id, _catalog_rows(session, organization_id) if rows is None else rows)
    for position, row in enumerate(rows, 1):
        row.position = position
    return rows


def publish_catalog(session, definition, profile, *, move=True, requested_position=None):
    """The organization row serializes order changes by different publishers."""
    session.scalar(select(Organization.id).where(Organization.id == definition.organization_id).with_for_update())
    rows = _checkout_last(session, definition.organization_id, _catalog_rows(session, definition.organization_id))
    moving = session.get(ExplorationCatalogTask, definition.id)
    if moving is None and profile.status == "published":
        moving = ExplorationCatalogTask(task_id=definition.id, organization_id=definition.organization_id, position=len(rows) + 1)
        session.add(moving)
    if moving is not None and move and profile.status == "published":
        rows = [row for row in rows if row.task_id != definition.id]
        position = min(len(rows), max(0, int(requested_position or profile.content.get("order") or len(rows) + 1) - 1))
        rows.insert(position, moving)
    normalize_catalog_order(session, definition.organization_id, rows=rows)


@dataclass(frozen=True)
class CatalogEntry:
    task_id: uuid.UUID
    position: int


def effective_catalog_positions(session, organization_id, *, user_id=None):
    """Contiguous public order without modifying legacy rows or retained work.

    Owned archived courses remain available for review before the sign-out card.
    They do not become predecessors in the published-course unlock sequence.
    """
    rows = _checkout_last(session, organization_id, _catalog_rows(session, organization_id, user_id=user_id))
    return {row.task_id: position for position, row in enumerate(rows, 1)}


def catalog(session, actor):
    return [CatalogEntry(task_id, position)
        for task_id, position in effective_catalog_positions(session, actor.organization_id).items()]


def lock_catalog(session, actor):
    """Read gates share the organization lock used by catalog publications."""
    session.scalar(select(Organization.id).where(Organization.id == actor.organization_id).with_for_update(read=True))


def accepted_assessment_checks(actor):
    # A receipt is durable before model or document I/O. The old runner also
    # persisted validated inputs with a request hash before external work.
    return select(ExplorationSelfCheck).join(Assignment, and_(
        Assignment.id == ExplorationSelfCheck.assignment_id,
        Assignment.task_version_id == ExplorationSelfCheck.task_version_id,
        Assignment.organization_id == ExplorationSelfCheck.organization_id,
    )).where(ExplorationSelfCheck.organization_id == actor.organization_id,
        ExplorationSelfCheck.user_id == actor.id, ExplorationSelfCheck.answer != "",
        ExplorationSelfCheck.details["requestHash"].as_string().is_not(None))


def latest_submitted_version(session, assignment):
    return session.scalar(select(SubmissionVersion).join(Submission,
        Submission.id == SubmissionVersion.submission_id).where(
        Submission.assignment_id == assignment.id, Submission.organization_id == assignment.organization_id,
        SubmissionVersion.version_no == Submission.current_version_no))


def validated_ai_pass(submitted, assignment):
    if submitted is None:
        return False
    proof = (submitted.ai_use or {}).get("exploration_ai_evaluation") or {}
    return (proof.get("kind") == "EXPLORATION_AI" and proof.get("source") == "AI"
            and proof.get("passed") is True and proof.get("validated") is True
            and proof.get("assignmentId") == str(assignment.id)
            and proof.get("taskVersionId") == str(assignment.task_version_id))


def needs_legacy_ai_retest(session, actor, assignment, submitted):
    return (get_settings().exploration_manual_review_only and assignment is not None
            and assignment.status == AssignmentStatus.COMPLETED and submitted is not None
            and submitted.completion_source == "SUBMISSION"
            and not session.scalar(select(CompletionCode.id).where(CompletionCode.user_id == actor.id,
                CompletionCode.organization_id == actor.organization_id)))


def reopen_legacy_work(session, actor, assignment):
    """The caller holds the enrollment and assignment locks; retain the old submission."""
    enrollment = session.get(Enrollment, assignment.enrollment_id)
    work = work_for(session, actor, assignment.task_definition_id)
    assignment.status, assignment.revision = AssignmentStatus.IN_PROGRESS, assignment.revision + 1
    enrollment.status, enrollment.revision = EnrollmentStatus.ACTIVE, enrollment.revision + 1
    work.completed_at = None


def unlocked_task_ids(session, actor):
    """Keep submitted milestones and previously owned work accessible.

    This matches the original journey's durable submission rule. Returning a
    submission for revision does not remove its milestone. Learning/check-in
    courses require actual completion instead of a text submission.
    """
    rows = session.execute(select(ExplorationWork.task_id, Assignment.id, Assignment.status, PublishedTaskContent.content)
        .join(Assignment, Assignment.id == ExplorationWork.assignment_id)
        .join(PublishedTaskContent, PublishedTaskContent.task_version_id == Assignment.task_version_id)
        .where(ExplorationWork.organization_id == actor.organization_id, ExplorationWork.user_id == actor.id,
            Assignment.organization_id == actor.organization_id,
            PublishedTaskContent.organization_id == actor.organization_id)).all()
    submitted = set(session.scalars(select(Submission.assignment_id)
        .join(ExplorationWork, ExplorationWork.assignment_id == Submission.assignment_id)
        .where(ExplorationWork.organization_id == actor.organization_id, ExplorationWork.user_id == actor.id,
            Submission.organization_id == actor.organization_id, Submission.current_version_no > 0)))
    if get_settings().exploration_unlock_on_submission:
        submitted.update(session.scalars(accepted_assessment_checks(actor).with_only_columns(
            ExplorationSelfCheck.assignment_id).distinct()))
    milestones = {task_id for task_id, assignment_id, status, content in rows
        if status == AssignmentStatus.COMPLETED or
        ((content.get("completionMode") or "assessment") == "assessment" and assignment_id in submitted)}
    unlocked = {task_id for task_id, *_ in rows}
    for entry in catalog(session, actor):
        unlocked.add(entry.task_id)
        if entry.task_id not in milestones:
            break
    return unlocked


def ensure_task_unlocked(session, actor, task_id, *, unlocked_ids=None):
    if task_id not in (unlocked_ids if unlocked_ids is not None else unlocked_task_ids(session, actor)):
        raise ApiError(409, "JOURNEY_STAGE_LOCKED", "请先提交或完成前面的任务，后续任务尚未解锁。")


def ensure_assessment_submission(session, assignment):
    """Only exploration assessments take a formal text submission."""
    work = session.scalar(select(ExplorationWork).where(ExplorationWork.assignment_id == assignment.id,
        ExplorationWork.organization_id == assignment.organization_id))
    if work is None:
        published = session.get(PublishedTaskContent, assignment.task_version_id)
        if published and published.content.get("camp") == "novice" and published.content.get("completionMode") in ("learning", "form"):
            raise ApiError(409, "INVALID_STATE_TRANSITION", "本任务请填写飞书表单或完成材料阅读，无需在平台提交文字作业。")
        return
    published = session.get(PublishedTaskContent, assignment.task_version_id)
    if published and completion_mode(published.content) != "assessment":
        raise ApiError(409, "INVALID_STATE_TRANSITION", "本任务请完成材料学习或培训签退，无需提交文字作业。")


def work_for(session, actor, task_id):
    return session.get(ExplorationWork, (actor.organization_id, actor.id, task_id))


def _remap_material_reads(opened, previous, current):
    def resource(material):
        # Editor-generated IDs and display names alone do not identify the content.
        return material.get("type"), material.get("url") or "", material.get("text") or ""

    credits = Counter(resource(previous[i]) for i in set(opened)
                      if type(i) is int and 0 <= i < len(previous))
    remapped = []
    for index, material in enumerate(current):
        key = resource(material)
        if (key[1] or key[2]) and credits[key]:
            remapped.append(index)
            credits[key] -= 1
    return remapped


def sync_unsubmitted_exploration_work(session, organization_id, task_id):
    """Apply the latest published version to open work. The caller owns the transaction."""
    # Serialize with publication and first-time claims. Never select draft content.
    definition_id = session.scalar(select(TaskDefinition.id).where(
        TaskDefinition.id == task_id, TaskDefinition.organization_id == organization_id).with_for_update())
    if definition_id is None:
        return 0
    published = session.scalar(select(PublishedTaskContent)
        .join(TaskVersion, TaskVersion.id == PublishedTaskContent.task_version_id)
        .join(ReviewAdminTask, ReviewAdminTask.task_definition_id == TaskVersion.task_definition_id)
        .where(TaskVersion.task_definition_id == task_id, TaskVersion.organization_id == organization_id,
               PublishedTaskContent.organization_id == organization_id, ReviewAdminTask.status == "published")
        .order_by(TaskVersion.version.desc()).limit(1))
    if published is None or published.content.get("camp") != "exploration":
        return 0
    candidates = (select(Assignment)
        .join(ExplorationWork, ExplorationWork.assignment_id == Assignment.id)
        .where(ExplorationWork.organization_id == organization_id, ExplorationWork.task_id == task_id,
               Assignment.organization_id == organization_id, Assignment.task_definition_id == task_id,
               Assignment.status.in_([AssignmentStatus.IN_PROGRESS, AssignmentStatus.CANCELLED]),
               Assignment.task_version_id != published.task_version_id)
        .order_by(Assignment.id).with_for_update(of=Assignment, nowait=True).execution_options(populate_existing=True))
    if not get_settings().exploration_manual_review_only:
        # An active AI grader is bound to the rubric and pass threshold the learner claimed.
        candidates = candidates.join(PublishedTaskContent,
            PublishedTaskContent.task_version_id == Assignment.task_version_id).where(
            PublishedTaskContent.content["reviewMode"].as_string().is_distinct_from("ai"))
    # A submission can already hold the assignment while needing a reviewer or
    # organization FK lock held by this publication. Never wait in reverse order.
    try:
        assignments = list(session.scalars(candidates))
    except OperationalError as error:
        if getattr(error.orig, "sqlstate", None) != "55P03":
            raise
        raise ApiError(409, "TASK_WORK_BUSY", "学员正在操作此任务，请稍后重新发布。") from error
    if not assignments:
        return 0
    # These reads run after assignment locks are held. A concurrent submission or
    # material read wins in full or observes the increased revision on its write.
    ids = [assignment.id for assignment in assignments]
    fixed = set(session.scalars(select(Submission.assignment_id).where(
        Submission.assignment_id.in_(ids), Submission.current_version_no > 0)))
    fixed.update(session.scalars(select(ExplorationSelfCheck.assignment_id).where(
        ExplorationSelfCheck.assignment_id.in_(ids), ExplorationSelfCheck.answer != "",
        ExplorationSelfCheck.details["requestHash"].as_string().is_not(None))))
    fixed.update(session.scalars(select(AISelfCheck.assignment_id).where(AISelfCheck.assignment_id.in_(ids))))
    works = {work.assignment_id: work for work in session.scalars(select(ExplorationWork)
        .where(ExplorationWork.assignment_id.in_(ids)).execution_options(populate_existing=True))}
    old_materials = {snapshot.task_version_id: snapshot.content.get("materials", []) for snapshot in
                     session.scalars(select(PublishedTaskContent).where(PublishedTaskContent.task_version_id.in_(
                         {assignment.task_version_id for assignment in assignments})))}
    count = 0
    for assignment in assignments:
        work = works[assignment.id]
        if assignment.id in fixed or work.completed_at is not None:
            continue
        work.opened_materials = _remap_material_reads(work.opened_materials, old_materials[assignment.task_version_id],
                                                       published.content.get("materials", []))
        assignment.task_version_id = published.task_version_id
        assignment.revision += 1
        count += 1
    session.flush()
    return count


def context(session, actor, task_id, *, allow_locked=False, unlocked_ids=None):
    profile = session.get(ReviewAdminTask, task_id)
    entry = session.get(ExplorationCatalogTask, task_id)
    if not profile or profile.organization_id != actor.organization_id or profile.content.get("camp") != "exploration" or not entry or profile.status == "deleted":
        raise ApiError(404, "NOT_FOUND", "没有找到可访问的探索任务。")
    work = work_for(session, actor, task_id)
    assignment = session.get(Assignment, work.assignment_id) if work else None
    version = session.get(TaskVersion, assignment.task_version_id) if assignment else session.scalar(select(TaskVersion).where(
        TaskVersion.task_definition_id == task_id, TaskVersion.organization_id == actor.organization_id).order_by(TaskVersion.version.desc()).limit(1))
    snapshot = session.get(PublishedTaskContent, version.id) if version else None
    if not snapshot or (profile.status != "published" and not work):
        raise ApiError(404, "NOT_FOUND", "任务尚未发布或已归档。")
    if not allow_locked:
        ensure_task_unlocked(session, actor, task_id, unlocked_ids=unlocked_ids)
    return entry, profile, work, assignment, version, snapshot


def claim(session, actor, task_id, version_id):
    entry, profile, work, assignment, version, snapshot = context(session, actor, task_id)
    if assignment is None:
        definition = session.get(TaskDefinition, task_id)
        # Publishers lock their user before the task definition. Acquire this
        # reviewer FK key-share first to keep the same order while claiming.
        session.scalar(select(User.id).where(User.id == definition.created_by).with_for_update(read=True, key_share=True))
        session.scalar(select(TaskDefinition.id).where(TaskDefinition.id == task_id,
            TaskDefinition.organization_id == actor.organization_id).with_for_update(key_share=True))
        lock_catalog(session, actor)
        session.refresh(profile)
        entry, profile, work, assignment, version, snapshot = context(session, actor, task_id)
    if str(version.id) != str(version_id):
        raise ApiError(409, "VERSION_CONFLICT", "任务版本已更新，请刷新后重试。")
    if assignment:
        return work, assignment
    if profile.status != "published":
        raise ApiError(409, "INVALID_STATE_TRANSITION", "归档任务暂不可领取。")
    definition = session.get(TaskDefinition, task_id)
    reviewer = session.scalar(select(User.id).join(RoleAssignment, RoleAssignment.user_id == User.id).where(
        User.id == definition.created_by, User.organization_id == actor.organization_id,
        User.status == UserStatus.ACTIVE, RoleAssignment.organization_id == actor.organization_id,
        RoleAssignment.role == Role.REVIEWER))
    if reviewer is None:
        raise ApiError(409, "REVIEWER_UNAVAILABLE", "任务发布者暂不可审核，请联系管理员。")
    enrollment = Enrollment(id=uuid.uuid4(), organization_id=actor.organization_id, learner_id=actor.id,
        reviewer_id=reviewer, novice_task_id=task_id, status=EnrollmentStatus.ACTIVE, revision=1)
    session.add(enrollment)
    session.flush()
    assignment = Assignment(id=uuid.uuid4(), organization_id=actor.organization_id, enrollment_id=enrollment.id,
        task_definition_id=task_id, task_version_id=version.id, position=1,
        status=AssignmentStatus.IN_PROGRESS, revision=1)
    session.add(assignment)
    session.flush()
    work = ExplorationWork(organization_id=actor.organization_id, user_id=actor.id, task_id=task_id,
        assignment_id=assignment.id, opened_materials=[], checkin_confirmed=False)
    session.add(work)
    session.flush()
    return work, assignment


def learner_material(material):
    result = {key: value for key, value in material.items() if key != "url" or material.get("type") in {"link", "text"}}
    if material.get("url", "").startswith("exploration-material:"):
        result["url"] = material["url"]
    return result


def learner_assignment_status(session, actor, assignment, mode, submission):
    if assignment is None:
        return "active"
    if mode == "assessment" and needs_legacy_ai_retest(session, actor, assignment, submission):
        return "active"
    return {AssignmentStatus.COMPLETED: "completed", AssignmentStatus.SUBMITTED: "pending",
            AssignmentStatus.IN_REVIEW: "pending", AssignmentStatus.NEEDS_REVISION: "returned"}.get(assignment.status, "active")


def task_view(session, actor, task_id, *, allow_locked=False, unlocked_ids=None, catalog_positions=None):
    unlocked_ids = unlocked_ids if unlocked_ids is not None else unlocked_task_ids(session, actor)
    entry, profile, work, assignment, version, snapshot = context(session, actor, task_id,
        allow_locked=allow_locked, unlocked_ids=unlocked_ids)
    unlocked = task_id in unlocked_ids
    content = snapshot.content
    mode = completion_mode(content)
    submission = session.scalar(select(Submission).where(Submission.assignment_id == assignment.id)) if assignment else None
    versions = list(session.scalars(select(SubmissionVersion).where(SubmissionVersion.submission_id == submission.id)
        .order_by(SubmissionVersion.version_no))) if submission else []
    draft = session.scalar(select(SubmissionDraft).where(SubmissionDraft.assignment_id == assignment.id)) if assignment else None
    decisions = list(session.scalars(select(Evaluation).where(Evaluation.assignment_id == assignment.id)
        .order_by(Evaluation.created_at))) if assignment else []
    evaluation = decisions[-1] if decisions else None
    decisions_by_version = {decision.submission_version_id: decision for decision in decisions}
    old_submission = versions[-1] if versions else None
    status = learner_assignment_status(session, actor, assignment, mode, old_submission)
    if task_files(content) and status in {"pending", "returned"}:
        status = "active"
    if not unlocked:
        status = "locked"
    if assignment and assignment.status == AssignmentStatus.CANCELLED and profile.status != "published":
        status = "unavailable"
    receipt_policy = get_settings().exploration_unlock_on_submission and mode == "assessment"
    history = []
    automatic_feedback = []
    for row in versions:
        decision = decisions_by_version.get(row.id)
        proof = (row.ai_use or {}).get("exploration_ai_evaluation") or {}
        ai_completed = validated_ai_pass(row, assignment)
        history.append({"id": str(decision.review_id) if decision else str(row.id),
            "body": proof.get("originalInput", row.body) if ai_completed else row.body,
            "submittedAt": row.created_at.isoformat(),
            "status": "COMPLETED" if ai_completed or row.completion_source == "SUBMISSION" or decision and decision.decision == Decision.PASS
            else "NEEDS_REVISION" if decision else "SUBMITTED", "version": row.version_no,
            **({"source": "AI"} if ai_completed else {"source": "SUBMISSION"} if row.completion_source == "SUBMISSION" else {})})
        if row.completion_source == "SUBMISSION":
            automatic_feedback.append({"id": str(row.id), "text": SUBMISSION_COMPLETION_FEEDBACK,
                "source": "SUBMISSION", "decision": "PASS", "reviewedAt": row.created_at.isoformat()})
        if ai_completed:
            automatic_feedback.append({"id": str(row.id), "text": proof["feedback"], "source": "AI",
                "decision": "PASS", "reviewedAt": row.created_at.isoformat(),
                "score": proof["score"], "maxScore": proof["maxScore"],
                "dimensions": [{key: item[key] for key in ("id", "name", "score", "maxScore", "evidence", "feedback")}
                    for item in proof["dimensions"]]})
    feedback_records = [{"id": str(decision.review_id), "text": decision.feedback or "审核已通过，继续探索吧。",
        "decision": decision.decision.value, "reviewedAt": decision.created_at.isoformat()} for decision in decisions]
    feedback_records.extend(automatic_feedback)
    feedback_records.sort(key=lambda item: item["reviewedAt"])
    latest_feedback = feedback_records[-1] if feedback_records else None
    if latest_feedback and latest_feedback.get("source") == "SUBMISSION" and status != "completed":
        latest_feedback = None
    answer = draft.body if draft else history[-1]["body"] if versions else ""
    if work and work.completed_at and mode != "assessment":
        history.append({"id": str(assignment.id) + ":learning-completed", "body": "已完成培训签退并确认进入项目培训群。" if mode == "checkin" else "已完成学习。",
            "submittedAt": work.completed_at.isoformat(), "status": "CHECKIN_COMPLETED" if mode == "checkin" else "LEARNING_COMPLETED"})
    definition = session.get(TaskDefinition, task_id)
    owner = session.get(User, definition.created_by)
    publisher_name = owner.display_name if owner else ""
    scoring_content = {**content, "reviewMode": "manual"} if mode != "assessment" or get_settings().exploration_manual_review_only else content
    requirements = assessment_requirements(scoring_content, content.get("requirements") or default_requirements(mode,
        seed=definition.stable_key.startswith("EXPLORATION-DYNAMIC-20261117-")))
    rubric = content.get("rubric") or []
    if mode == "assessment" and scoring_content.get("reviewMode") == "ai" and not rubric:
        # The publisher can use a private answer document without manual rows.
        # Only its server-generated dimension labels/points enter this view.
        rubric = (content.get("aiRubricSnapshot") or {}).get("dimensions") or []
    criteria = requirements
    if mode == "assessment":
        criteria = ([row["name"] for row in rubric]
            or ["按本任务配置的标准完成 AI 评测，达标后自动完成。"]
            if scoring_content.get("reviewMode") == "ai" else ["完成测试并提交结果，由审核人确认。"])
    last_received = None
    if assignment is not None and mode == "assessment" and content.get("reviewMode") == "ai":
        last_received = session.scalar(accepted_assessment_checks(actor).where(
            ExplorationSelfCheck.assignment_id == assignment.id).order_by(
            ExplorationSelfCheck.created_at.desc(), ExplorationSelfCheck.id.desc()).limit(1))
        if (last_received and draft is None and status != "completed"
                and (not old_submission or last_received.created_at > old_submission.created_at)):
            answer = last_received.answer
    result = dict(id=str(task_id), title=content["title"], description=content["summary"], category="", level="", minutes=0,
        review="材料学习" if mode == "learning" else "培训签退" if mode == "checkin" else "AI 自测" if scoring_content.get("reviewMode") == "ai" else "人工审核",
        experience=0, points=0, mentor=publisher_name, badges=[], requirements=requirements,
        status=status, versionId=str(version.id), assignmentId=str(assignment.id) if assignment else None,
        revision=assignment.revision if assignment else None, claimed=bool(assignment and assignment.status != AssignmentStatus.CANCELLED),
        answer=answer, publishedAt=version.published_at.isoformat(),
        criteria=criteria, submitToComplete=False,
        assessmentProgressionOnSubmit=receipt_policy,
        progressionSubmitted=bool(receipt_policy and (versions or last_received)),
        reviewMode="NONE" if mode != "assessment" else "AI" if scoring_content.get("reviewMode") == "ai" else "HUMAN",
        passScore=content.get("passScore", 60), unlockTaskPoints=0, publishingDepartment="", rewardAllocations=[],
        materials=[learner_material(material) for material in content.get("materials", [])],
        taskFiles=[learner_material(material) for material in task_files(content)],
        rubric=[{key: item.get(key) for key in ("id", "name", "points")} | {"description": ""}
            for item in rubric] if scoring_content.get("reviewMode") == "ai" else [],
        feedback={**latest_feedback, "at": latest_feedback["reviewedAt"]} if latest_feedback else None,
        order=(catalog_positions if catalog_positions is not None else effective_catalog_positions(session, actor.organization_id, user_id=actor.id)).get(task_id, entry.position),
        pinnedLast=definition.stable_key == TRAINING_CHECKOUT_TASK_KEY,
        completionMode=mode, assessmentUrl=content.get("assessmentUrl") if mode == "assessment" or task_files(content) else None,
        openedMaterials=work.opened_materials if work else [], completedAt=work.completed_at.isoformat() if work and work.completed_at and status == "completed" else None,
        checkinConfirmed=bool(work and work.checkin_confirmed), minimumAnswerLength=1 if mode == "assessment" else 0,
        submittedAt=versions[-1].created_at.isoformat() if versions else None, feedbackRecords=feedback_records,
        activityRecords=history, submissionHistory=history, submissionCount=len(versions))
    if status == "locked":
        result.update(materials=[], taskFiles=[], assessmentUrl=None, requirements=[], criteria=[], rubric=[],
            answer="", feedback=None, feedbackRecords=[], activityRecords=[], submissionHistory=[],
            materialCount=len(content.get("materials", [])),
            taskFileCount=len(task_files(content)))
    return result


def progress_for(session, actor):
    row = session.scalar(select(ExplorationProgress).where(ExplorationProgress.organization_id == actor.organization_id,
        ExplorationProgress.user_id == actor.id).with_for_update())
    if row is None:
        session.execute(insert(ExplorationProgress).values(organization_id=actor.organization_id, user_id=actor.id,
            treasures={"attempts": [], "drops": [], "ruleVersion": 2}).on_conflict_do_nothing())
        row = session.scalar(select(ExplorationProgress).where(ExplorationProgress.organization_id == actor.organization_id,
            ExplorationProgress.user_id == actor.id).with_for_update())
    return row


def settle_treasures(game, entries, completed, *, exam_ids):
    """Draw four different treasures across eligible tasks, once per completed task."""
    eligible = {str(entry.task_id) for entry in entries if entry.task_id not in exam_ids}
    settled = {item["taskId"] for item in game["attempts"]}
    awarded = {drop["treasureId"] for drop in game["drops"]}
    remaining = [item for item in TREASURES if item not in awarded]
    completed_eligible = [row for row in completed if row[0] in eligible]
    for task_id, completed_at, title in completed_eligible:
        if task_id in settled:
            continue
        # Sample without replacement. As the remaining tasks run out, the
        # remaining treasures are guaranteed to be drawn.
        slots = len(eligible - settled)
        draw = remaining and secrets.randbelow(slots) < len(remaining)
        attempt = dict(taskId=task_id, completedAt=completed_at, guaranteed=False,
            outcome="empty" if remaining else "collection-full", dropId=None)
        if draw:
            item = secrets.choice(remaining)
            remaining.remove(item)
            drop = dict(id=str(uuid.uuid4()), treasureId=item, taskId=task_id,
                taskTitle=title, discoveredAt=completed_at, acknowledgedAt=None)
            game["drops"].append(drop)
            attempt.update(outcome="discovered", dropId=drop["id"])
        settled.add(task_id)
        game["attempts"].append(attempt)
    if completed_eligible and eligible.issubset({row[0] for row in completed_eligible}):
        # Also covers shortened catalogs and older draws that reserved a treasure
        # for the final exam. Keep existing drops and never award one on the exam.
        for item in remaining:
            task_id, completed_at, title = secrets.choice(completed_eligible)
            game["drops"].append(dict(id=str(uuid.uuid4()), treasureId=item, taskId=task_id,
                taskTitle=title, discoveredAt=completed_at, acknowledgedAt=None, catchUp=True))


def treasure_excluded_exam_ids(session, organization_id, entries):
    # A published final task keeps its identity after a rename or a change of mode.
    return set(session.scalars(select(TaskVersion.task_definition_id)
        .join(PublishedTaskContent, PublishedTaskContent.task_version_id == TaskVersion.id)
        .where(TaskVersion.organization_id == organization_id,
            TaskVersion.task_definition_id.in_([entry.task_id for entry in entries]),
            TaskVersion.title == "结业测试",
            PublishedTaskContent.content["camp"].as_string() == "exploration")))


def graduation_time_window():
    """Use one server timestamp for both access control and the client's next refresh."""
    now = utc_now()
    local = now.astimezone(BEIJING_TIME)
    opens = local.replace(hour=14, minute=0, second=0, microsecond=0)
    is_open = local >= opens
    change = opens.replace(hour=0) + timedelta(days=1) if is_open else opens
    return dict(timeOpen=is_open, serverNow=now.isoformat(), nextTimeChangeAt=change.astimezone(UTC).isoformat())


def treasure_view(session, actor, *, settle=True):
    progress = progress_for(session, actor)
    entries = []
    completed_ids = set()
    completed = []
    for entry in _catalog_rows(session, actor.organization_id, user_id=actor.id):
        work = work_for(session, actor, entry.task_id)
        assignment = session.get(Assignment, work.assignment_id) if work else None
        if assignment and assignment.status == AssignmentStatus.CANCELLED:
            if session.get(ReviewAdminTask, entry.task_id).status != "published":
                continue  # This archived card can no longer be played.
        entries.append(entry)
        if not assignment or assignment.status != AssignmentStatus.COMPLETED:
            continue
        pinned = session.get(PublishedTaskContent, assignment.task_version_id)
        if not pinned:
            continue
        mode = completion_mode(pinned.content)
        submitted = latest_submitted_version(session, assignment) if mode == "assessment" else None
        if learner_assignment_status(session, actor, assignment, mode, submitted) != "completed":
            continue
        completed_ids.add(entry.task_id)
        # The timestamp orders treasure drops. Graduation only needs the card status.
        stamp = work.completed_at or session.scalar(select(Evaluation.created_at).where(
            Evaluation.assignment_id == assignment.id, Evaluation.decision == Decision.PASS
        ).order_by(Evaluation.created_at.desc()).limit(1))
        if stamp:
            title = session.get(TaskVersion, assignment.task_version_id).title
            completed.append((str(entry.task_id), stamp.isoformat(), title))
    completed.sort(key=lambda item: (item[1], item[0]))
    game = copy.deepcopy(progress.treasures)
    if settle:
        exam_ids = treasure_excluded_exam_ids(session, actor.organization_id, entries)
        settle_treasures(game, entries, completed, exam_ids=exam_ids)
        progress.treasures = game
    # Archived cards can retain work and treasure history. Only today's published
    # tasks count towards a new code, using the same completed status as the cards.
    published_ids = {row.task_id for row in _catalog_rows(session, actor.organization_id)}
    total, done = len(published_ids), len(published_ids & completed_ids)
    missing = total - done
    if not total:
        block = "暂无已发布的探索任务。"
    else:
        block = f"还需完成 {missing} 项学习任务。" if missing else None
    window = graduation_time_window()
    graduation = dict(status="LOCKED" if block else "AVAILABLE", code=None, unlockedAt=None,
        completedTasks=done, totalTasks=total, remainingTasks=missing, blockReason=block, **window)
    code = session.scalar(select(CompletionCode).where(CompletionCode.user_id == actor.id,
        CompletionCode.organization_id == actor.organization_id))
    if code and code.used_at:
        graduation.update(status="MIGRATED",
            unlockedAt=progress.unlocked_at.isoformat() if progress.unlocked_at else None, blockReason=None)
    elif not block and not code:
        from journey_api.models import ExternalIdentity
        from journey_api.phone_auth_routes import TEMPORARY_IDENTITY_PROVIDERS
        from journey_api.account_learning_owner import current_principal
        principal_id = current_principal(session, actor.organization_id, actor.id) or actor.id
        temporary = session.scalar(select(ExternalIdentity.id).where(ExternalIdentity.user_id == principal_id,
            ExternalIdentity.organization_id == actor.organization_id,
            ExternalIdentity.provider.in_(TEMPORARY_IDENTITY_PROVIDERS), ExternalIdentity.revoked_at.is_(None)))
        if temporary is None:
            graduation.update(status="NOT_REQUIRED", code=None, blockReason=None)
    if graduation["status"] not in {"MIGRATED", "NOT_REQUIRED"}:
        if not window["timeOpen"]:
            graduation.update(status="LOCKED", blockReason=GRADUATION_TIME_NOTICE)
        elif code and not block:
            from journey_api.phone_auth_routes import decrypt_completion_code
            graduation.update(status="READY", code=decrypt_completion_code(code.code_ciphertext),
                unlockedAt=progress.unlocked_at.isoformat() if progress.unlocked_at else None)
    return dict(total=4, count=len(game["drops"]), items=game["drops"],
        pendingDrops=[drop for drop in game["drops"] if not drop.get("acknowledgedAt")], graduation=graduation)


def unlock_graduation(session, actor):
    lock_catalog(session, actor)
    view = treasure_view(session, actor)
    if view["graduation"]["status"] == "LOCKED":
        raise ApiError(409, "GRADUATION_LOCKED", view["graduation"]["blockReason"])
    progress = progress_for(session, actor)
    if view["graduation"]["status"] == "NOT_REQUIRED":
        progress.unlocked_at = progress.unlocked_at or datetime.now(UTC)
        return treasure_view(session, actor)
    row = session.scalar(select(CompletionCode).where(CompletionCode.user_id == actor.id).with_for_update())
    if row is None:
        from journey_api.config import get_settings
        from journey_api.identity import credential_hash
        from journey_api.phone_auth_routes import encrypt_completion_code
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        code = "MJ-" + "".join(secrets.choice(alphabet) for _ in range(8))
        row = CompletionCode(id=uuid.uuid4(), organization_id=actor.organization_id, user_id=actor.id,
            code_hash=credential_hash(get_settings().session_secret, "completion-code", code),
            code_ciphertext=encrypt_completion_code(code), code_hint=code[-4:], expires_at=datetime.now(UTC) + timedelta(days=60))
        session.add(row)
    progress.unlocked_at = progress.unlocked_at or datetime.now(UTC)
    session.flush()
    return treasure_view(session, actor)


def material_metadata(session, actor, task_id, index, group="learning"):
    *_, snapshot = context(session, actor, task_id)
    if group == "task":
        materials = task_files(snapshot.content)
    else:
        materials = snapshot.content.get("materials", [])
    if index < 0 or index >= len(materials):
        raise ApiError(404, "NOT_FOUND", "没有找到该任务文件。" if group == "task" else "没有找到该学习材料。")
    result = dict(materials[index])
    if result.get("url", "").startswith("data:"):
        result["data"] = result.pop("url").split(",", 1)[1]
        result.pop("id", None)
    elif result.get("url", "").startswith("exploration-material:"):
        result["id"] = result["url"].split(":", 1)[1]
    return result
