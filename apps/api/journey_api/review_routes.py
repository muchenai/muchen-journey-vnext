from __future__ import annotations

import base64
import binascii
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, Query, Request
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from journey_api.auth import Actor, get_actor, require_role
from journey_api.reviewer_access import review_visibility
from journey_api.review_ai_self_checks import review_document_ai_checks
from journey_api.db import get_db
from journey_api.errors import ApiError
from journey_api.formal_assignment_workflow import (
    FormalAssignmentEvent,
    FormalAssignmentTransitionError,
    WorkflowActorKind,
    public_assignment_status,
    transition_formal_assignment,
)
from journey_api.idempotency import find_replay, store_result
from journey_api.journey_service import (
    formal_evaluation_evidence,
    enrollment_has_outcome,
    formal_journey_is_complete,
)
from journey_api.models import (
    Assignment,
    AssignmentStatus,
    Attachment,
    AttachmentScanStatus,
    AttachmentStatus,
    AiAdvisoryRecord,
    AuditEntry,
    CoachingFeedback,
    Decision,
    Enrollment,
    EnrollmentStatus,
    Evaluation,
    JourneyStageVersion,
    JourneyVersion,
    OutboxEvent,
    OutboxStatus,
    Review,
    ReviewDelegation,
    ReviewKind,
    ReviewStatus,
    Role,
    Submission,
    SubmissionVersion,
    SubmissionVersionAttachment,
    TaskDefinition,
    TaskVersion,
    User,
)
from journey_api.outcome_service import create_pass_outcome_bundle
from journey_api.submission_service import submission_out
from journey_api.schemas import (
    EvaluationOut,
    AiAdvisoryRecordOut,
    CoachingFeedbackOut,
    FinalizeReviewCommand,
    ReviewAttachmentOut,
    ReviewDetailOut,
    ReviewDetailResponse,
    ReviewHistoryItemOut,
    ReviewHistoryOut,
    ReviewHistoryResponse,
    ReviewMaterialOut,
    ReviewMutationOut,
    ReviewMutationResponse,
    ReviewQueueItemOut,
    ReviewQueueOut,
    ReviewQueueResponse,
    RevisionCommand,
    RubricEvaluationOut,
)


router = APIRouter(prefix="/api/v1")


UNIFIED_FEEDBACK_STAGE_KEYS = {
    "DAY-0",
    "TRE-001-COMPANY-VALUES",
    "TRE-002-AI-DATA-BASICS",
    "TRE-003-PROJECT-AWARENESS",
    "TRE-004-DELIVERY-FIT",
    "ASM-001-RULE-BREAKDOWN",
    "ASM-002-MODEL-JUDGEMENT",
    "ASM-003-DATA-CONSTRUCTION",
}


def effective_review_rubric(
    stable_key: str,
    rubric: dict[str, object],
    completion_criteria: list[str],
) -> dict[str, object]:
    """Use one detailed field plus one overall field across the local journey.

    Published task versions remain immutable.  Projecting one required review
    dimension here gives every journey task the same two-part reviewer flow,
    while keeping the detailed feedback validated and persisted separately.
    """
    if stable_key not in UNIFIED_FEEDBACK_STAGE_KEYS:
        return rubric
    criteria = "；".join(completion_criteria) or "任务目标与提交要求"
    return {
        "version": rubric.get("version", 1),
        "dimensions": [
            {
                "dimension_key": "task_completion",
                "title": "本任务具体反馈",
                "purpose": "对照任务要求记录具体、可执行的人工审核意见。",
                "evidence_expected": f"请对照完成标准给出具体反馈：{criteria}",
                "levels": {
                    "MEETS": "当前提交达到任务要求",
                    "NEEDS_WORK": "当前提交仍需补充或修改",
                },
                "required": True,
                "feedback_prompt": "指出一处具体表现，以及需要保持或修改的内容。",
                "blocking_rule": "REQUIRE_FEEDBACK",
            }
        ],
    }


@dataclass(frozen=True)
class ReviewContext:
    review: Review
    assignment: Assignment
    submission: Submission
    version: SubmissionVersion
    enrollment: Enrollment
    learner: User
    definition: TaskDefinition
    task: TaskVersion
    journey: JourneyVersion | None
    evaluation: Evaluation | None
    coaching_feedback: CoachingFeedback | None
    ai_advisory: AiAdvisoryRecord | None


def envelope(request: Request, data: object) -> dict[str, object]:
    return {"data": data, "request_id": request.state.request_id}


def ensure_revision(actual: int, expected: int) -> None:
    if actual != expected:
        raise ApiError(
            409,
            "VERSION_CONFLICT",
            "评审状态已更新，请确认最新内容后重试。",
            details={"current_revision": actual},
        )


def allowed_commands(status: ReviewStatus) -> list[str]:
    if status == ReviewStatus.ASSIGNED:
        return ["start"]
    if status == ReviewStatus.IN_REVIEW:
        return ["approve", "request_revision"]
    return []


def priority_reason(review: Review, version: SubmissionVersion) -> str:
    if review.status == ReviewStatus.IN_REVIEW:
        return "已开始评审，请优先完成"
    if version.version_no > 1:
        return "修订提交，优先复评"
    return "按等待时间排序"


def scoped_review_lineage(actor: Actor):
    """Bind a review read to its durable person, task, and module lineage."""

    return (
        Assignment.organization_id == actor.organization_id,
        Submission.organization_id == actor.organization_id,
        Enrollment.organization_id == actor.organization_id,
        User.organization_id == actor.organization_id,
        TaskDefinition.organization_id == actor.organization_id,
        TaskVersion.organization_id == actor.organization_id,
        or_(
            Enrollment.reviewer_id == Review.reviewer_id,
            Enrollment.reviewer_id == ReviewDelegation.reviewer_id,
        ),
        TaskVersion.task_definition_id == Assignment.task_definition_id,
        or_(
            Assignment.journey_stage_version_id.is_(None),
            and_(
                JourneyStageVersion.organization_id == actor.organization_id,
                JourneyStageVersion.journey_version_id
                == Enrollment.journey_version_id,
                JourneyStageVersion.task_version_id == Assignment.task_version_id,
            ),
        ),
    )


def scoped_context_query(actor: Actor, review_id: uuid.UUID | None):
    from journey_api.account_learning_owner import archived_owner
    return (
        select(
            Review,
            Assignment,
            Submission,
            SubmissionVersion,
            Enrollment,
            User,
            TaskDefinition,
            TaskVersion,
            JourneyVersion,
            Evaluation,
            CoachingFeedback,
            AiAdvisoryRecord,
        )
        .join(Assignment, Assignment.id == Review.assignment_id)
        .join(Submission, Submission.id == Review.submission_id)
        .join(SubmissionVersion, SubmissionVersion.id == Review.submission_version_id)
        .join(Enrollment, Enrollment.id == Assignment.enrollment_id)
        .join(User, User.id == Enrollment.learner_id)
        .join(TaskDefinition, TaskDefinition.id == Assignment.task_definition_id)
        .join(TaskVersion, TaskVersion.id == Assignment.task_version_id)
        .outerjoin(
            JourneyVersion,
            and_(
                JourneyVersion.id == Enrollment.journey_version_id,
                JourneyVersion.organization_id == Enrollment.organization_id,
            ),
        )
        .outerjoin(
            JourneyStageVersion,
            and_(
                JourneyStageVersion.id == Assignment.journey_stage_version_id,
                JourneyStageVersion.organization_id == Assignment.organization_id,
            ),
        )
        .outerjoin(Evaluation, Evaluation.review_id == Review.id)
        .outerjoin(CoachingFeedback, CoachingFeedback.review_id == Review.id)
        .outerjoin(
            AiAdvisoryRecord,
            AiAdvisoryRecord.submission_version_id == Review.submission_version_id,
        )
        .outerjoin(ReviewDelegation, ReviewDelegation.review_id == Review.id)
        .where(
            Review.id == review_id if review_id is not None else True,
            Review.organization_id == actor.organization_id,
            ~archived_owner(Review.organization_id, Enrollment.learner_id),
            review_visibility(actor),
            *scoped_review_lineage(actor),
        )
    )


def get_scoped_context(
    session: Session, actor: Actor, review_id: uuid.UUID
) -> ReviewContext:
    row = session.execute(scoped_context_query(actor, review_id)).first()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "没有找到可访问的评审。")
    return ReviewContext(*row)


def locked_scoped_context_query(actor: Actor, review_id: uuid.UUID):
    # Review and Assignment are the only rows mutated by both transitions.
    # Lock them in the same scoped join used to load the immutable context so
    # one database round trip replaces the former lock-review, lock-assignment,
    # then load-context sequence.
    return scoped_context_query(actor, review_id).where(
        or_(
            Enrollment.status == EnrollmentStatus.ACTIVE,
            and_(
                Review.review_kind == ReviewKind.LEARNING_COACHING,
                Enrollment.status == EnrollmentStatus.COMPLETED,
            ),
            Review.status.in_([ReviewStatus.FINALIZED, ReviewStatus.SUPERSEDED]),
        )
    ).with_for_update(of=(Review, Assignment))


def lock_scoped_context(
    session: Session, actor: Actor, review_id: uuid.UUID
) -> ReviewContext:
    # Several stages may now be reviewed simultaneously. Serialize completion
    # on Enrollment first, using the same lock order as learner submissions.
    # This prevents concurrent last approvals from both missing final graduation.
    locked = session.execute(
        scoped_context_query(actor, review_id).with_only_columns(Enrollment.id)
        .with_for_update(of=Enrollment)
    ).first()
    if locked is None:
        raise ApiError(404, "NOT_FOUND", "没有找到可访问的评审。")
    row = session.execute(locked_scoped_context_query(actor, review_id)).first()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "没有找到可访问的评审。")
    return ReviewContext(*row)


def review_materials(session: Session, context: ReviewContext) -> ReviewMaterialOut:
    rows = session.execute(
        select(SubmissionVersionAttachment, Attachment)
        .join(Attachment, Attachment.id == SubmissionVersionAttachment.attachment_id)
        .where(
            SubmissionVersionAttachment.submission_version_id == context.version.id,
            SubmissionVersionAttachment.submission_id == context.submission.id,
            SubmissionVersionAttachment.organization_id == context.review.organization_id,
            SubmissionVersionAttachment.assignment_id == context.assignment.id,
        )
        .order_by(SubmissionVersionAttachment.position)
    ).all()
    missing_items: list[str] = []
    from journey_api.review_admin_models import PublishedTaskContent
    published = session.get(PublishedTaskContent, context.task.id)
    dynamic_assessment = published and published.content.get("camp") == "exploration" and published.content.get("completionMode") == "assessment"
    if len(context.version.body.strip()) < (1 if dynamic_assessment else 40):
        missing_items.append("固定提交正文不可用或不符合最小长度合同")
    attachments: list[ReviewAttachmentOut] = []
    for _link, attachment in rows:
        available = (
            attachment.status == AttachmentStatus.READY
            and attachment.scan_status == AttachmentScanStatus.CLEAN
        )
        if not available:
            missing_items.append(f"附件 {attachment.original_filename} 当前不可用")
        attachments.append(
            ReviewAttachmentOut(
                id=attachment.id,
                original_filename=attachment.original_filename,
                content_type=attachment.content_type,
                size_bytes=attachment.size_bytes,
                status=attachment.status.value,
                scan_status=attachment.scan_status.value,
                download_path=f"/api/v1/attachments/{attachment.id}/download",
            )
        )
    return ReviewMaterialOut(
        status="INCOMPLETE" if missing_items else "COMPLETE",
        missing_items=missing_items,
        required_deliverables=list(context.task.required_deliverables),
        attachments=attachments,
    )


def evaluation_out(evaluation: Evaluation) -> EvaluationOut:
    structured = evaluation.structured_feedback
    rubric_evaluations: list[RubricEvaluationOut]
    if evaluation.feedback_structure_version == 1 and isinstance(structured, list):
        rubric_evaluations = [RubricEvaluationOut(**item) for item in structured]
    else:
        rubric_evaluations = [
            RubricEvaluationOut(
                dimension_key=dimension_key,
                rating=rating,
                feedback=None,
            )
            for dimension_key, rating in evaluation.rubric_scores.items()
        ]
    return EvaluationOut(
        id=evaluation.id,
        decision=evaluation.decision.value,
        overall_decision=(
            "APPROVE" if evaluation.decision == Decision.PASS else "REQUEST_REVISION"
        ),
        overall_feedback=evaluation.feedback,
        rubric_evaluations=rubric_evaluations,
        feedback_structure_version=evaluation.feedback_structure_version,
        reviewer_id=evaluation.reviewer_id,
        review_revision=evaluation.review_revision,
        ai_use=evaluation.ai_use,
        created_at=evaluation.created_at,
    )


def coaching_feedback_out(feedback: CoachingFeedback) -> CoachingFeedbackOut:
    return CoachingFeedbackOut(
        id=feedback.id,
        decision=feedback.decision.value,
        overall_decision=(
            "APPROVE" if feedback.decision == Decision.PASS else "REQUEST_REVISION"
        ),
        overall_feedback=feedback.feedback,
        rubric_evaluations=[
            RubricEvaluationOut(**item) for item in feedback.structured_feedback
        ],
        reviewer_id=feedback.reviewer_id,
        review_revision=feedback.review_revision,
        ai_use=feedback.ai_use,
        created_at=feedback.created_at,
    )


def ai_advisory_out(record: AiAdvisoryRecord) -> AiAdvisoryRecordOut:
    return AiAdvisoryRecordOut(
        id=record.id,
        model_version=record.model_version,
        prompt_version=record.prompt_version,
        policy_version=record.policy_version,
        input_sha256=record.input_sha256,
        result=record.result,
        generated_at=record.generated_at,
    )


def queue_item(
    session: Session, context: ReviewContext, *, materials: ReviewMaterialOut | None = None
) -> ReviewQueueItemOut:
    material_state = materials or review_materials(session, context)
    return ReviewQueueItemOut(
        id=context.review.id,
        assignment_id=context.assignment.id,
        submission_id=context.submission.id,
        submission_version_id=context.version.id,
        status=context.review.status.value,
        revision=context.review.revision,
        allowed_commands=(
            allowed_commands(context.review.status)
            if context.enrollment.status == EnrollmentStatus.ACTIVE
            or (
                context.review.review_kind == ReviewKind.LEARNING_COACHING
                and context.enrollment.status == EnrollmentStatus.COMPLETED
            )
            else []
        ),
        learner_name=context.learner.display_name,
        journey_title=context.journey.title if context.journey is not None else None,
        task_title=context.task.title,
        task_version=context.task.version,
        submission_version_no=context.version.version_no,
        submitted_at=context.version.created_at,
        assigned_at=context.review.assigned_at,
        started_at=context.review.started_at,
        priority_reason=priority_reason(context.review, context.version),
        material_status=material_state.status,
        feedback_sla_business_days=context.task.feedback_sla_business_days,
        revision_count=max(context.version.version_no - 1, 0),
        sensitivity=context.task.sensitivity,
        audience=context.task.audience,
        conflict_status="NOT_EVALUATED",
        review_kind=context.review.review_kind.value,
        effect=(
            "COACHING_ONLY"
            if context.review.review_kind == ReviewKind.LEARNING_COACHING
            else "FORMAL_GATE"
        ),
    )


def add_event(
    session: Session, event_type: str, aggregate_type: str, aggregate_id: uuid.UUID
) -> None:
    session.add(
        OutboxEvent(
            id=uuid.uuid4(),
            event_type=event_type,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            payload={"aggregate_id": str(aggregate_id)},
            status=OutboxStatus.PENDING,
        )
    )


def add_audit(
    session: Session,
    *,
    request: Request,
    actor: Actor,
    action: str,
    review: Review,
    details: dict[str, object],
) -> None:
    session.add(
        AuditEntry(
            id=uuid.uuid4(),
            organization_id=actor.organization_id,
            actor_id=actor.id,
            action=action,
            resource_type="review",
            resource_id=review.id,
            result="SUCCESS",
            request_id=request.state.request_id,
            details=details,
        )
    )


def encode_history_cursor(finalized_at: datetime, review_id: uuid.UUID) -> str:
    payload = json.dumps(
        {"finalized_at": finalized_at.isoformat(), "review_id": str(review_id)},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_history_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        finalized_at = datetime.fromisoformat(payload["finalized_at"])
        review_id = uuid.UUID(payload["review_id"])
        if finalized_at.tzinfo is None:
            raise ValueError("cursor timestamp must include a timezone")
        return finalized_at, review_id
    except (
        binascii.Error,
        UnicodeDecodeError,
        json.JSONDecodeError,
        KeyError,
        TypeError,
        ValueError,
    ):
        raise ApiError(400, "INVALID_CURSOR", "评审历史分页标识无效，请重新打开评审页。") from None


@router.get("/reviews", response_model=ReviewQueueResponse)
def review_queue(
    request: Request,
    kind: ReviewKind = Query(default=ReviewKind.FORMAL_EVALUATION),
    actor: Actor = Depends(get_actor),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    require_role(actor, Role.REVIEWER)
    rows = session.execute(
        select(
            Review,
            Assignment,
            Submission,
            SubmissionVersion,
            Enrollment,
            User,
            TaskDefinition,
            TaskVersion,
            JourneyVersion,
        )
        .join(Assignment, Assignment.id == Review.assignment_id)
        .join(Submission, Submission.id == Review.submission_id)
        .join(SubmissionVersion, SubmissionVersion.id == Review.submission_version_id)
        .join(Enrollment, Enrollment.id == Assignment.enrollment_id)
        .join(User, User.id == Enrollment.learner_id)
        .join(TaskDefinition, TaskDefinition.id == Assignment.task_definition_id)
        .join(TaskVersion, TaskVersion.id == Assignment.task_version_id)
        .outerjoin(
            JourneyVersion,
            and_(
                JourneyVersion.id == Enrollment.journey_version_id,
                JourneyVersion.organization_id == Enrollment.organization_id,
            ),
        )
        .outerjoin(
            JourneyStageVersion,
            and_(
                JourneyStageVersion.id == Assignment.journey_stage_version_id,
                JourneyStageVersion.organization_id == Assignment.organization_id,
            ),
        )
        .outerjoin(ReviewDelegation, ReviewDelegation.review_id == Review.id)
        .where(
            Review.organization_id == actor.organization_id,
            review_visibility(actor),
            Review.status.in_([ReviewStatus.ASSIGNED, ReviewStatus.IN_REVIEW]),
            Review.review_kind == kind,
            (
                Enrollment.status == EnrollmentStatus.ACTIVE
                if kind == ReviewKind.FORMAL_EVALUATION
                else Enrollment.status.in_(
                    [EnrollmentStatus.ACTIVE, EnrollmentStatus.COMPLETED]
                )
            ),
            *scoped_review_lineage(actor),
        )
        .order_by(
            case(
                (Review.status == ReviewStatus.IN_REVIEW, 0),
                (SubmissionVersion.version_no > 1, 1),
                else_=2,
            ),
            Review.assigned_at,
            Review.id,
        )
    ).all()
    items: list[ReviewQueueItemOut] = []
    for row in rows:
        context = ReviewContext(*row, None, None, None)
        items.append(queue_item(session, context))
    return envelope(request, ReviewQueueOut(items=items))


@router.get("/reviews/history", response_model=ReviewHistoryResponse)
def review_history(
    request: Request,
    kind: ReviewKind = Query(default=ReviewKind.FORMAL_EVALUATION),
    cursor: str | None = Query(default=None, max_length=512),
    limit: int = Query(default=20, ge=1, le=50),
    actor: Actor = Depends(get_actor),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    require_role(actor, Role.REVIEWER)
    history_time = func.coalesce(Review.finalized_at, Review.superseded_at)
    history_status = (
        Review.status == ReviewStatus.FINALIZED
        if kind == ReviewKind.FORMAL_EVALUATION
        else Review.status.in_([ReviewStatus.FINALIZED, ReviewStatus.SUPERSEDED])
    )
    statement = (
        select(
            Review,
            Evaluation,
            CoachingFeedback,
            SubmissionVersion,
            Enrollment,
            User,
            TaskVersion,
            JourneyVersion,
        )
        .outerjoin(Evaluation, Evaluation.review_id == Review.id)
        .outerjoin(CoachingFeedback, CoachingFeedback.review_id == Review.id)
        .join(Assignment, Assignment.id == Review.assignment_id)
        .join(Submission, Submission.id == Review.submission_id)
        .join(SubmissionVersion, SubmissionVersion.id == Review.submission_version_id)
        .join(Enrollment, Enrollment.id == Assignment.enrollment_id)
        .join(User, User.id == Enrollment.learner_id)
        .join(TaskDefinition, TaskDefinition.id == Assignment.task_definition_id)
        .join(TaskVersion, TaskVersion.id == Assignment.task_version_id)
        .outerjoin(
            JourneyStageVersion,
            and_(
                JourneyStageVersion.id == Assignment.journey_stage_version_id,
                JourneyStageVersion.organization_id == Assignment.organization_id,
            ),
        )
        .outerjoin(
            JourneyVersion,
            and_(
                JourneyVersion.id == Enrollment.journey_version_id,
                JourneyVersion.organization_id == actor.organization_id,
            ),
        )
        .outerjoin(ReviewDelegation, ReviewDelegation.review_id == Review.id)
        .where(
            Review.organization_id == actor.organization_id,
            review_visibility(actor),
            history_status,
            history_time.is_not(None),
            Review.review_kind == kind,
            *scoped_review_lineage(actor),
        )
    )
    if cursor is not None:
        cursor_time, cursor_id = decode_history_cursor(cursor)
        statement = statement.where(
            or_(
                history_time < cursor_time,
                and_(history_time == cursor_time, Review.id < cursor_id),
            )
        )
    rows = session.execute(
        statement.order_by(history_time.desc(), Review.id.desc()).limit(limit + 1)
    ).all()
    has_more = len(rows) > limit
    visible_rows = rows[:limit]
    items = [
        ReviewHistoryItemOut(
            id=review.id,
            assignment_id=review.assignment_id,
            learner_name=learner.display_name,
            journey_title=journey.title if journey is not None else None,
            task_title=task.title,
            submission_version_id=version.id,
            submission_version_no=version.version_no,
            decision=(evaluation or coaching).decision.value
            if evaluation is not None or coaching is not None
            else "NOT_REVIEWED",
            finalized_at=review.finalized_at or review.superseded_at,
            review_kind=review.review_kind.value,
            effect=(
                "COACHING_ONLY"
                if review.review_kind == ReviewKind.LEARNING_COACHING
                else "FORMAL_GATE"
            ),
        )
        for review, evaluation, coaching, version, _enrollment, learner, task, journey in visible_rows
    ]
    next_cursor = None
    if has_more and visible_rows:
        last_review = visible_rows[-1][0]
        next_cursor = encode_history_cursor(
            last_review.finalized_at or last_review.superseded_at, last_review.id
        )
    return envelope(request, ReviewHistoryOut(items=items, next_cursor=next_cursor))


@router.get("/reviews/{review_id}", response_model=ReviewDetailResponse)
def review_detail(
    review_id: uuid.UUID,
    request: Request,
    actor: Actor = Depends(get_actor),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    require_role(actor, Role.REVIEWER)
    context = get_scoped_context(session, actor, review_id)
    from journey_api.review_claims import check_read
    check_read(session, context.review, actor)
    materials = review_materials(session, context)
    base = queue_item(session, context, materials=materials).model_dump()
    return envelope(
        request,
        ReviewDetailOut(
            **base,
            submission_body=context.version.body,
            submission_ai_use=context.version.ai_use,
            task_purpose=context.task.purpose,
            completion_criteria=list(context.task.completion_criteria),
            required_deliverables=list(context.task.required_deliverables),
            rubric=effective_review_rubric(
                context.definition.stable_key,
                context.task.rubric,
                list(context.task.completion_criteria),
            ),
            materials=materials,
            finalized_at=context.review.finalized_at,
            evaluation=(
                evaluation_out(context.evaluation)
                if context.evaluation is not None
                else None
            ),
            coaching_feedback=(
                coaching_feedback_out(context.coaching_feedback)
                if context.coaching_feedback is not None
                else None
            ),
            ai_advisory=(
                ai_advisory_out(context.ai_advisory)
                if context.ai_advisory is not None
                else None
            ),
            submission_history=submission_out(session, context.submission).versions,
            document_ai_checks=review_document_ai_checks(session, context),
        ),
    )


@router.post("/reviews/{review_id}/start", response_model=ReviewMutationResponse)
def start_review(
    review_id: uuid.UUID,
    command: RevisionCommand,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    actor: Actor = Depends(get_actor),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    require_role(actor, Role.REVIEWER)
    context = lock_scoped_context(session, actor, review_id)
    payload = {
        **command.model_dump(mode="json"),
        "review_id": str(review_id),
    }
    replay = find_replay(
        session,
        actor_id=actor.id,
        command="review.start",
        key=idempotency_key,
        payload=payload,
    )
    if replay is not None:
        return envelope(request, ReviewMutationOut(**replay))
    from journey_api.review_claims import check_write
    check_write(session, context.review, actor, token=getattr(request.state, 'review_claim_token', None) or request.headers.get('X-Review-Claim-Token'))
    ensure_revision(context.review.revision, command.expected_revision)
    if context.review.status != ReviewStatus.ASSIGNED:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "当前评审不能开始。")
    if context.review.review_kind == ReviewKind.LEARNING_COACHING:
        target_status = context.assignment.status
    else:
        try:
            target_status = transition_formal_assignment(
                current=context.assignment.status,
                event=FormalAssignmentEvent.START_REVIEW,
                actor_kind=WorkflowActorKind.ASSIGNED_REVIEWER,
                actor_id=actor.id,
                learner_id=context.learner.id,
                assigned_reviewer_id=actor.id,
                fixed_submission_version=True,
            )
        except FormalAssignmentTransitionError as exc:
            raise ApiError(
                409, "INVALID_STATE_TRANSITION", "对应任务不在待评审状态。"
            ) from exc
    context.review.status = ReviewStatus.IN_REVIEW
    context.review.started_at = datetime.now(UTC)
    context.review.revision += 1
    if context.review.review_kind == ReviewKind.FORMAL_EVALUATION:
        context.assignment.status = target_status
        context.assignment.revision += 1
    result = ReviewMutationOut(
        review_id=context.review.id,
        review_status=context.review.status.value,
        review_revision=context.review.revision,
        assignment_id=context.assignment.id,
        assignment_status=public_assignment_status(context.assignment.status),
        assignment_revision=context.assignment.revision,
        effect=(
            "COACHING_ONLY"
            if context.review.review_kind == ReviewKind.LEARNING_COACHING
            else "FORMAL_GATE"
        ),
    )
    store_result(
        session,
        actor_id=actor.id,
        command="review.start",
        key=idempotency_key,
        payload=payload,
        response=result.model_dump(mode="json"),
    )
    add_event(session, "review.started.v1", "review", context.review.id)
    add_audit(
        session,
        request=request,
        actor=actor,
        action="review.started",
        review=context.review,
        details={
            "assignment_id": str(context.assignment.id),
            "submission_version_id": str(context.version.id),
        },
    )
    session.commit()
    return envelope(request, result)


@router.post("/reviews/{review_id}/finalize", response_model=ReviewMutationResponse)
def finalize_review(
    review_id: uuid.UUID,
    command: FinalizeReviewCommand,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    actor: Actor = Depends(get_actor),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    require_role(actor, Role.REVIEWER)
    context = lock_scoped_context(session, actor, review_id)
    payload = {
        **command.model_dump(mode="json"),
        "review_id": str(review_id),
    }
    replay = find_replay(
        session,
        actor_id=actor.id,
        command="review.finalize",
        key=idempotency_key,
        payload=payload,
    )
    if replay is not None:
        return envelope(request, ReviewMutationOut(**replay))
    from journey_api.review_claims import check_write
    check_write(session, context.review, actor, token=getattr(request.state, 'review_claim_token', None) or request.headers.get('X-Review-Claim-Token'))
    ensure_revision(context.review.revision, command.expected_revision)
    if context.review.status != ReviewStatus.IN_REVIEW:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "当前评审不能提交最终结论。")
    if (
        context.review.review_kind == ReviewKind.FORMAL_EVALUATION
        and context.assignment.status != AssignmentStatus.IN_REVIEW
    ):
        raise ApiError(409, "INVALID_STATE_TRANSITION", "对应任务不在评审中。")

    materials = review_materials(session, context)
    if materials.status != "COMPLETE":
        raise ApiError(
            422,
            "MATERIALS_INCOMPLETE",
            "评审材料不完整，不能提交最终结论。",
            details={"missing_items": materials.missing_items},
        )
    configured_rubric = effective_review_rubric(
        context.definition.stable_key,
        context.task.rubric,
        list(context.task.completion_criteria),
    )
    configured_dimensions = configured_rubric.get("dimensions", [])
    required_keys = {
        str(item.get("dimension_key"))
        for item in configured_dimensions
        if isinstance(item, dict) and item.get("required") is True
    }
    submitted_keys = {item.dimension_key for item in command.rubric_evaluations}
    if submitted_keys != required_keys:
        raise ApiError(422, "VALIDATION_FAILED", "固定 Rubric 的必填维度必须全部填写。")
    configured_by_key = {
        str(item.get("dimension_key")): item
        for item in configured_dimensions
        if isinstance(item, dict) and item.get("dimension_key")
    }
    for item in command.rubric_evaluations:
        configured = configured_by_key[item.dimension_key]
        max_points = configured.get("max_points")
        meets_threshold = configured.get("meets_threshold")
        if isinstance(max_points, int):
            if item.score is None or item.score > max_points:
                raise ApiError(
                    422,
                    "VALIDATION_FAILED",
                    f"{item.dimension_key} 必须填写 0–{max_points} 分。",
                )
            if not isinstance(meets_threshold, int):
                raise ApiError(409, "INVALID_STATE_TRANSITION", "固定 Rubric 缺少评分阈值。")
            if item.rating == "MEETS" and item.score < meets_threshold:
                raise ApiError(422, "VALIDATION_FAILED", "达标评分不得低于固定阈值。")
            if item.rating == "NEEDS_WORK" and item.score >= meets_threshold:
                raise ApiError(422, "VALIDATION_FAILED", "待改进评分必须低于固定阈值。")
        elif item.score is not None:
            raise ApiError(422, "VALIDATION_FAILED", "当前旧版 Rubric 不接受数值评分。")
    if command.rubric_evaluations:
        all_meet = all(
            item.rating == "MEETS" for item in command.rubric_evaluations
        )
        if command.overall_decision == "APPROVE" and not all_meet:
            raise ApiError(422, "VALIDATION_FAILED", "只有全部 Rubric 达标才能通过。")
        if command.overall_decision == "REQUEST_REVISION" and all_meet:
            raise ApiError(
                422,
                "VALIDATION_FAILED",
                "要求修订时至少一个 Rubric 维度应标记为待改进。",
            )

    decision = (
        Decision.PASS
        if command.overall_decision == "APPROVE"
        else Decision.REVISION_REQUIRED
    )
    if context.review.review_kind == ReviewKind.LEARNING_COACHING:
        feedback = CoachingFeedback(
            id=uuid.uuid4(),
            review_id=context.review.id,
            organization_id=context.review.organization_id,
            assignment_id=context.review.assignment_id,
            submission_id=context.review.submission_id,
            submission_version_id=context.review.submission_version_id,
            reviewer_id=context.review.reviewer_id,
            executor_id=actor.id,
            review_revision=command.expected_revision,
            decision=decision,
            structured_feedback=[
                item.model_dump(mode="json") for item in command.rubric_evaluations
            ],
            feedback=command.overall_feedback,
            ai_use=command.ai_use.model_dump(mode="json"),
            created_by=actor.id,
        )
        session.add(feedback)
        context.review.status = ReviewStatus.FINALIZED
        context.review.finalized_at = datetime.now(UTC)
        context.review.revision += 1
        result = ReviewMutationOut(
            review_id=context.review.id,
            review_status=context.review.status.value,
            review_revision=context.review.revision,
            assignment_id=context.assignment.id,
            assignment_status=public_assignment_status(
                context.assignment.status, formal=False
            ),
            assignment_revision=context.assignment.revision,
            decision=decision.value,
            effect="COACHING_ONLY",
        )
        store_result(
            session,
            actor_id=actor.id,
            command="review.finalize",
            key=idempotency_key,
            payload=payload,
            response=result.model_dump(mode="json"),
        )
        add_event(session, "coaching_review.finalized.v1", "review", context.review.id)
        add_audit(
            session,
            request=request,
            actor=actor,
            action="coaching_review.finalized",
            review=context.review,
            details={
                "assignment_id": str(context.assignment.id),
                "submission_version_id": str(context.version.id),
                "decision": decision.value,
                "effect": "COACHING_ONLY",
            },
        )
        session.commit()
        return envelope(request, result)
    try:
        target_status = transition_formal_assignment(
            current=context.assignment.status,
            event=(
                FormalAssignmentEvent.PASS
                if decision is Decision.PASS
                else FormalAssignmentEvent.REQUEST_REVISION
            ),
            actor_kind=WorkflowActorKind.ASSIGNED_REVIEWER,
            actor_id=actor.id,
            learner_id=context.learner.id,
            assigned_reviewer_id=actor.id,
            fixed_submission_version=True,
            rubric_complete=True,
            reason=command.overall_feedback,
        )
    except FormalAssignmentTransitionError as exc:
        raise ApiError(
            409, "INVALID_STATE_TRANSITION", "当前评审不能提交最终结论。"
        ) from exc
    evaluation = Evaluation(
        id=uuid.uuid4(),
        review_id=context.review.id,
        organization_id=context.review.organization_id,
        assignment_id=context.review.assignment_id,
        submission_id=context.review.submission_id,
        submission_version_id=context.review.submission_version_id,
        reviewer_id=context.review.reviewer_id,
        executor_id=actor.id,
        review_revision=command.expected_revision,
        decision=decision,
        rubric_scores={
            item.dimension_key: item.rating for item in command.rubric_evaluations
        },
        structured_feedback=[
            item.model_dump(mode="json") for item in command.rubric_evaluations
        ],
        feedback_structure_version=1,
        feedback=command.overall_feedback,
        ai_use=command.ai_use.model_dump(mode="json"),
        created_by=actor.id,
    )
    session.add(evaluation)
    context.review.status = ReviewStatus.FINALIZED
    context.review.finalized_at = datetime.now(UTC)
    context.review.revision += 1
    if decision == Decision.PASS:
        context.assignment.status = target_status
        if context.enrollment.status != EnrollmentStatus.ACTIVE:
            raise ApiError(409, "INVALID_STATE_TRANSITION", "任务缺少有效 Enrollment。")
        if context.enrollment.novice_task_id is not None:
            # A standalone practice result is not exploration graduation.
            context.enrollment.status = EnrollmentStatus.COMPLETED
            context.enrollment.revision += 1
            assignment_event = "assignment.completed.v1"
        elif context.enrollment.journey_version_id is None:
            context.enrollment.status = EnrollmentStatus.COMPLETED
            context.enrollment.revision += 1
            # The database formal-result Gate reads the immutable submission,
            # finalized Review/Evaluation and completed Assignment/Enrollment.
            # Flush those existing fact sources before inserting Outcome; do not
            # introduce a second Evidence or HumanGate table.
            session.flush(
                (
                    evaluation,
                    context.review,
                    context.assignment,
                    context.enrollment,
                )
            )
            create_pass_outcome_bundle(
                session,
                enrollment=context.enrollment,
                assignment=context.assignment,
                evaluation=evaluation,
                reviewer_id=actor.id,
                request_id=request.state.request_id,
            )
            assignment_event = "assignment.completed.v1"
        else:
            session.flush()
            if formal_journey_is_complete(session, context.enrollment):
                evidence = formal_evaluation_evidence(session, context.enrollment)
                context.enrollment.status = EnrollmentStatus.COMPLETED
                context.enrollment.revision += 1
                session.flush(
                    (
                        evaluation,
                        context.review,
                        context.assignment,
                        context.enrollment,
                    )
                )
                if not enrollment_has_outcome(session, context.enrollment):
                    create_pass_outcome_bundle(
                        session,
                        enrollment=context.enrollment,
                        assignment=context.assignment,
                        evaluation=evaluation,
                        reviewer_id=actor.id,
                        request_id=request.state.request_id,
                        formal_evidence=evidence,
                    )
                assignment_event = "formal_journey.completed.v1"
            else:
                assignment_event = "journey_stage.completed.v1"
    else:
        context.assignment.status = target_status
        assignment_event = "assignment.revision_requested.v1"
    if decision == Decision.PASS:
        from journey_api.community_routes import credit_guild_completion
        credit_guild_completion(session, context, evaluation)
    context.assignment.revision += 1
    result = ReviewMutationOut(
        review_id=context.review.id,
        review_status=context.review.status.value,
        review_revision=context.review.revision,
        assignment_id=context.assignment.id,
        assignment_status=public_assignment_status(context.assignment.status),
        assignment_revision=context.assignment.revision,
        evaluation_id=evaluation.id,
        decision=evaluation.decision.value,
    )
    store_result(
        session,
        actor_id=actor.id,
        command="review.finalize",
        key=idempotency_key,
        payload=payload,
        response=result.model_dump(mode="json"),
    )
    add_event(session, "review.finalized.v1", "review", context.review.id)
    add_event(session, assignment_event, "assignment", context.assignment.id)
    add_audit(
        session,
        request=request,
        actor=actor,
        action="review.finalized",
        review=context.review,
        details={
            "assignment_id": str(context.assignment.id),
            "submission_version_id": str(context.version.id),
            "decision": evaluation.decision.value,
            "rubric_dimensions": len(command.rubric_evaluations),
            "numeric_score": sum(
                item.score or 0 for item in command.rubric_evaluations
            ),
            "overall_feedback_characters": len(command.overall_feedback),
        },
    )
    # Settle exploration loot in the same transaction as its genuine PASS.
    from journey_api.exploration_models import ExplorationWork
    work = session.scalar(select(ExplorationWork).where(
        ExplorationWork.assignment_id == context.assignment.id,
        ExplorationWork.organization_id == actor.organization_id))
    if work and decision == Decision.PASS:
        from journey_api.exploration_service import treasure_view
        session.flush()
        learner = Actor(id=work.user_id, organization_id=work.organization_id,
            roles=frozenset({Role.LEARNER}), display_name=context.learner.display_name)
        treasure_view(session, learner)
    session.commit()
    return envelope(request, result)
