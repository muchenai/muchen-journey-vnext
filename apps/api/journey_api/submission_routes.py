from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from journey_api.attachments import (
    MAX_ATTACHMENT_SIZE_BYTES,
    digest_bytes,
    download_disposition,
    get_attachment_scanner,
    get_attachment_storage,
    safe_original_filename,
    validate_content,
)
from journey_api.auth import Actor, get_actor, get_assignment_learner_actor, get_learner_actor, require_assignment_camp, require_role
from journey_api.config import get_settings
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
from journey_api.learner_write_limits import enforce_learner_write_limit
from journey_api.learning_materials import ensure_required_materials_completed
from journey_api.journey_service import (
    active_post_completion_evidence_retest,
    assignment_stage,
    enrollment_has_outcome,
    formal_journey_is_complete,
    lock_active_learner_assignment,
    restore_completed_enrollment_after_evidence_retest,
)
from journey_api.models import (
    Assignment,
    AssignmentStatus,
    Attachment,
    AttachmentScanStatus,
    AttachmentStatus,
    AuditEntry,
    Decision,
    Enrollment,
    EnrollmentStatus,
    Evaluation,
    JourneyCompletionPolicy,
    JourneyStageKind,
    OutboxEvent,
    OutboxStatus,
    Review,
    ReviewKind,
    ReviewStatus,
    Role,
    Submission,
    SubmissionDraft,
    SubmissionVersion,
    SubmissionVersionAttachment,
    TaskVersion,
    User,
)
from journey_api.schemas import (
    AttachmentResponse,
    CompleteAttachmentCommand,
    PresignAttachmentCommand,
    PresignedAttachmentOut,
    PresignedAttachmentResponse,
    SaveSubmissionDraftCommand,
    SubmissionDraftOut,
    SubmissionDraftResponse,
    SubmissionHistoryResponse,
    SubmissionMutationOut,
    SubmissionMutationResponse,
    SubmissionCommand,
    CommandOut,
    CommandResponse,
    RevisionCommand,
)
from journey_api.submission_service import (
    attachment_out,
    lock_ready_attachments,
    submission_out,
)


api = APIRouter(prefix="/api/v1")


def envelope(request: Request, data: object) -> dict[str, object]:
    return {"data": data, "request_id": request.state.request_id}


def require_attachments_enabled() -> None:
    if not get_settings().attachments_enabled:
        raise ApiError(
            503,
            "DEPENDENCY_UNAVAILABLE",
            "附件功能在当前环境尚未启用，请先提交结构化文本。",
        )


def ensure_revision(actual: int, expected: int) -> None:
    if actual != expected:
        raise ApiError(
            409,
            "VERSION_CONFLICT",
            "状态已更新，请确认最新内容后重试。",
            details={"current_revision": actual},
        )


def lock_learner_assignment(
    session: Session, actor: Actor, assignment_id: uuid.UUID
) -> Assignment:
    assignment, _enrollment = lock_active_learner_assignment(
        session, actor, assignment_id
    )
    return assignment


def lock_owned_assignment_for_evidence_revision(
    session: Session, actor: Actor, assignment_id: uuid.UUID
) -> tuple[Assignment, Enrollment]:
    """Lock a learner-owned assignment in an active or completed enrollment."""
    enrollment = session.scalar(
        select(Enrollment)
        .join(Assignment, Assignment.enrollment_id == Enrollment.id)
        .where(
            Assignment.id == assignment_id,
            Assignment.organization_id == actor.organization_id,
            Enrollment.organization_id == actor.organization_id,
            Enrollment.learner_id == actor.id,
            Enrollment.status.in_(
                (EnrollmentStatus.ACTIVE, EnrollmentStatus.COMPLETED)
            ),
        )
        .with_for_update(of=Enrollment)
    )
    if enrollment is None:
        raise ApiError(404, "NOT_FOUND", "没有找到可访问的任务。")
    assignment = session.scalar(
        select(Assignment)
        .where(
            Assignment.id == assignment_id,
            Assignment.organization_id == actor.organization_id,
            Assignment.enrollment_id == enrollment.id,
        )
        .with_for_update()
    )
    if assignment is None:
        raise ApiError(404, "NOT_FOUND", "没有找到可访问的任务。")
    return assignment, enrollment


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
    resource_type: str,
    resource_id: uuid.UUID,
    details: dict[str, object],
) -> None:
    session.add(
        AuditEntry(
            id=uuid.uuid4(),
            organization_id=actor.organization_id,
            actor_id=actor.id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            result="SUCCESS",
            request_id=request.state.request_id,
            details=details,
        )
    )


def lock_owned_attachment(
    session: Session, actor: Actor, attachment_id: uuid.UUID
) -> Attachment:
    attachment = session.scalar(
        select(Attachment)
        .where(
            Attachment.id == attachment_id,
            Attachment.organization_id == actor.organization_id,
            Attachment.owner_id == actor.id,
        )
        .with_for_update()
    )
    if attachment is None:
        raise ApiError(404, "NOT_FOUND", "没有找到可访问的附件。")
    require_assignment_camp(session, actor, attachment.assignment_id)
    return attachment


def attachment_upload_target(attachment: Attachment):
    storage = get_attachment_storage()
    return storage.presign_upload(
        storage_key=attachment.storage_key,
        local_upload_url=f"/api/v1/attachments/{attachment.id}/content",
        content_type=attachment.content_type,
        sha256=attachment.sha256,
        filename=attachment.original_filename,
    )


@api.post(
    "/attachments/presign",
    response_model=PresignedAttachmentResponse,
    responses={413: {"description": "ATTACHMENT_TOO_LARGE"}},
)
def presign_attachment(
    command: PresignAttachmentCommand,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    actor: Actor = Depends(get_learner_actor),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    require_attachments_enabled()
    require_role(actor, Role.LEARNER)
    require_assignment_camp(session, actor, command.assignment_id)
    payload = command.model_dump(mode="json")
    session.scalar(select(User.id).where(User.id == actor.id).with_for_update())
    replay = find_replay(
        session,
        actor_id=actor.id,
        command="attachment.presign",
        key=idempotency_key,
        payload=payload,
    )
    if replay is not None:
        attachment = session.get(Attachment, uuid.UUID(str(replay["id"])))
        if attachment is None or attachment.owner_id != actor.id:
            raise ApiError(409, "VERSION_CONFLICT", "幂等附件引用已不可用。")
        target = attachment_upload_target(attachment)
        attachment.upload_expires_at = target.expires_at
        session.commit()
        return envelope(
            request,
            PresignedAttachmentOut(
                **attachment_out(attachment).model_dump(),
                upload_method="PUT",
                upload_url=target.url,
                upload_headers=target.headers,
                upload_expires_at=target.expires_at,
                idempotency_replay=True,
            ),
        )
    assignment = lock_learner_assignment(session, actor, command.assignment_id)
    if assignment.status not in {
        AssignmentStatus.IN_PROGRESS,
        AssignmentStatus.NEEDS_REVISION,
    }:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "当前任务不能上传附件。")
    task = session.get(TaskVersion, assignment.task_version_id)
    if command.size_bytes > MAX_ATTACHMENT_SIZE_BYTES or (
        task is not None and command.size_bytes > task.max_attachment_size_bytes
    ):
        raise ApiError(413, "ATTACHMENT_TOO_LARGE", "附件超过允许大小。")
    if task is None or command.content_type not in task.allowed_attachment_types:
        raise ApiError(422, "VALIDATION_FAILED", "当前任务不允许这个附件类型或大小。")
    filename = safe_original_filename(command.original_filename, command.content_type)
    attachment_id = uuid.uuid4()
    attachment = Attachment(
        id=attachment_id,
        organization_id=actor.organization_id,
        owner_id=actor.id,
        assignment_id=assignment.id,
        purpose=command.purpose,
        original_filename=filename,
        storage_key=(
            f"attachments/{actor.organization_id.hex}/{actor.id.hex}/{attachment_id.hex}"
        ),
        content_type=command.content_type,
        size_bytes=command.size_bytes,
        sha256=command.sha256,
        status=AttachmentStatus.PENDING_UPLOAD,
        scan_status=AttachmentScanStatus.PENDING,
    )
    target = attachment_upload_target(attachment)
    attachment.upload_expires_at = target.expires_at
    session.add(attachment)
    store_result(
        session,
        actor_id=actor.id,
        command="attachment.presign",
        key=idempotency_key,
        payload=payload,
        response={"id": str(attachment.id)},
    )
    add_audit(
        session,
        request=request,
        actor=actor,
        action="attachment.upload_intent_created",
        resource_type="attachment",
        resource_id=attachment.id,
        details={
            "assignment_id": str(assignment.id),
            "purpose": attachment.purpose,
            "content_type": attachment.content_type,
            "size_bytes": attachment.size_bytes,
        },
    )
    session.commit()
    return envelope(
        request,
        PresignedAttachmentOut(
            **attachment_out(attachment).model_dump(),
            upload_method="PUT",
            upload_url=target.url,
            upload_headers=target.headers,
            upload_expires_at=target.expires_at,
        ),
    )


@api.put(
    "/attachments/{attachment_id}/content",
    response_model=AttachmentResponse,
    responses={413: {"description": "ATTACHMENT_TOO_LARGE"}},
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "text/plain": {"schema": {"type": "string", "format": "binary"}},
                "application/pdf": {
                    "schema": {"type": "string", "format": "binary"}
                },
                "image/png": {"schema": {"type": "string", "format": "binary"}},
                "image/jpeg": {"schema": {"type": "string", "format": "binary"}},
            },
        }
    },
)
async def upload_attachment_content(
    attachment_id: uuid.UUID,
    request: Request,
    actor: Actor = Depends(get_learner_actor),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    require_attachments_enabled()
    require_role(actor, Role.LEARNER)
    attachment = lock_owned_attachment(session, actor, attachment_id)
    storage = get_attachment_storage()
    if not storage.supports_api_upload:
        raise ApiError(404, "NOT_FOUND", "对象存储不接受经 API 转发的上传。")
    declared_length = request.headers.get("content-length")
    if declared_length:
        try:
            length = int(declared_length)
        except ValueError as exc:
            raise ApiError(400, "INVALID_REQUEST", "Content-Length 无效。") from exc
        if length > attachment.size_bytes or length > MAX_ATTACHMENT_SIZE_BYTES:
            raise ApiError(413, "ATTACHMENT_TOO_LARGE", "附件超过允许大小。")
    if request.headers.get("content-type", "").split(";", 1)[0] != attachment.content_type:
        raise ApiError(422, "VALIDATION_FAILED", "上传内容类型与上传意图不一致。")
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > attachment.size_bytes or total > MAX_ATTACHMENT_SIZE_BYTES:
            raise ApiError(413, "ATTACHMENT_TOO_LARGE", "附件超过允许大小。")
        chunks.append(chunk)
    content = b"".join(chunks)
    if total != attachment.size_bytes or digest_bytes(content) != attachment.sha256:
        raise ApiError(422, "VALIDATION_FAILED", "附件大小或 SHA-256 与上传意图不一致。")
    validate_content(content, attachment.content_type)
    if attachment.status in {AttachmentStatus.UPLOADED, AttachmentStatus.READY}:
        return envelope(request, attachment_out(attachment))
    if attachment.status != AttachmentStatus.PENDING_UPLOAD:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "当前附件不能接收上传内容。")
    storage.put_from_api(attachment.storage_key, content)
    attachment.status = AttachmentStatus.UPLOADED
    attachment.uploaded_at = func.now()
    session.commit()
    return envelope(request, attachment_out(attachment))


@api.post("/attachments/{attachment_id}/complete", response_model=AttachmentResponse)
def complete_attachment(
    attachment_id: uuid.UUID,
    command: CompleteAttachmentCommand,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    actor: Actor = Depends(get_learner_actor),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    require_attachments_enabled()
    require_role(actor, Role.LEARNER)
    payload = {**command.model_dump(mode="json"), "attachment_id": str(attachment_id)}
    replay = find_replay(
        session,
        actor_id=actor.id,
        command="attachment.complete",
        key=idempotency_key,
        payload=payload,
    )
    if replay is not None:
        attachment = session.get(Attachment, attachment_id)
        if attachment is None or attachment.owner_id != actor.id:
            raise ApiError(409, "VERSION_CONFLICT", "幂等附件引用已不可用。")
        require_assignment_camp(session, actor, attachment.assignment_id)
        return envelope(request, attachment_out(attachment))
    attachment = lock_owned_attachment(session, actor, attachment_id)
    if (
        command.size_bytes != attachment.size_bytes
        or command.content_type != attachment.content_type
        or command.sha256 != attachment.sha256
    ):
        raise ApiError(422, "VALIDATION_FAILED", "附件完成元数据与上传意图不一致。")
    if attachment.status == AttachmentStatus.READY:
        result = attachment_out(attachment)
        store_result(
            session,
            actor_id=actor.id,
            command="attachment.complete",
            key=idempotency_key,
            payload=payload,
            response={"id": str(attachment.id)},
        )
        session.commit()
        return envelope(request, result)
    if attachment.status not in {
        AttachmentStatus.PENDING_UPLOAD,
        AttachmentStatus.UPLOADED,
    }:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "附件尚未上传或已被拒绝。")
    if (
        attachment.status == AttachmentStatus.PENDING_UPLOAD
        and attachment.upload_expires_at is not None
        and attachment.upload_expires_at < datetime.now(UTC)
    ):
        raise ApiError(409, "INVALID_STATE_TRANSITION", "附件上传凭证已过期，请重新上传。")
    storage = get_attachment_storage()
    stored = storage.head(attachment.storage_key)
    if (
        stored.size_bytes != attachment.size_bytes
        or (stored.content_type is not None and stored.content_type != attachment.content_type)
        or stored.sha256 != attachment.sha256
    ):
        raise ApiError(422, "VALIDATION_FAILED", "存储中的附件元数据校验失败。")
    attachment.status = AttachmentStatus.UPLOADED
    attachment.uploaded_at = func.now()
    attachment.storage_etag = stored.etag
    attachment.storage_version_id = stored.version_id
    content = storage.get(attachment.storage_key)
    if len(content) != attachment.size_bytes or digest_bytes(content) != attachment.sha256:
        raise ApiError(422, "VALIDATION_FAILED", "存储中的附件校验失败。")
    validate_content(content, attachment.content_type)
    try:
        clean = get_attachment_scanner().scan(content)
    except ApiError:
        attachment.scan_status = AttachmentScanStatus.ERROR
        session.commit()
        raise
    attachment.status = AttachmentStatus.READY if clean else AttachmentStatus.REJECTED
    attachment.scan_status = (
        AttachmentScanStatus.CLEAN if clean else AttachmentScanStatus.INFECTED
    )
    attachment.scan_completed_at = func.now()
    attachment.completed_at = func.now()
    if clean:
        store_result(
            session,
            actor_id=actor.id,
            command="attachment.complete",
            key=idempotency_key,
            payload=payload,
            response={"id": str(attachment.id)},
        )
    add_audit(
        session,
        request=request,
        actor=actor,
        action="attachment.scan_completed",
        resource_type="attachment",
        resource_id=attachment.id,
        details={"scan_result": attachment.scan_status.value},
    )
    session.commit()
    if not clean:
        raise ApiError(422, "VALIDATION_FAILED", "附件未通过安全扫描，不能提交。")
    return envelope(request, attachment_out(attachment))


@api.delete("/attachments/{attachment_id}", response_model=AttachmentResponse)
def delete_attachment(
    attachment_id: uuid.UUID,
    request: Request,
    actor: Actor = Depends(get_learner_actor),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    require_attachments_enabled()
    require_role(actor, Role.LEARNER)
    attachment = lock_owned_attachment(session, actor, attachment_id)
    linked = session.scalar(
        select(SubmissionVersionAttachment.attachment_id).where(
            SubmissionVersionAttachment.attachment_id == attachment.id
        )
    )
    if linked is not None:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "已绑定历史版本的附件不能删除。")
    attachment.status = AttachmentStatus.DELETED
    storage = get_attachment_storage()
    storage.delete(attachment.storage_key)
    add_audit(
        session,
        request=request,
        actor=actor,
        action="attachment.deleted",
        resource_type="attachment",
        resource_id=attachment.id,
        details={"assignment_id": str(attachment.assignment_id)},
    )
    session.commit()
    return envelope(request, attachment_out(attachment))


@api.get(
    "/attachments/{attachment_id}/download",
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
def download_attachment(
    attachment_id: uuid.UUID,
    actor: Actor = Depends(get_actor),
    session: Session = Depends(get_db),
) -> Response:
    require_attachments_enabled()
    attachment = session.scalar(
        select(Attachment).where(
            Attachment.id == attachment_id,
            Attachment.organization_id == actor.organization_id,
            Attachment.status == AttachmentStatus.READY,
        )
    )
    if attachment is None:
        raise ApiError(404, "NOT_FOUND", "没有找到可访问的附件。")
    from journey_api.account_learning_owner import learning_owner_history

    allowed = (
        actor.has_role(Role.LEARNER)
        and attachment.owner_id in learning_owner_history(session, actor.organization_id, actor.learner_record_id)
    )
    if allowed:
        require_assignment_camp(session, actor, attachment.assignment_id)
    if not allowed and actor.has_role(Role.REVIEWER):
        from journey_api.review_routes import scoped_context_query

        allowed = session.scalar(
            scoped_context_query(actor, None)
            .with_only_columns(Review.id)
            .join(
                SubmissionVersionAttachment,
                SubmissionVersionAttachment.submission_version_id
                == Review.submission_version_id,
            )
            .where(
                SubmissionVersionAttachment.attachment_id == attachment.id,
                Review.organization_id == actor.organization_id,
            )
        ) is not None
    if not allowed:
        raise ApiError(404, "NOT_FOUND", "没有找到可访问的附件。")
    storage = get_attachment_storage()
    signed_url = storage.presign_download(attachment.storage_key)
    if signed_url is not None:
        return RedirectResponse(
            signed_url,
            status_code=303,
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
            },
        )
    content = storage.get(attachment.storage_key)
    return Response(
        content=content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": download_disposition(attachment.original_filename),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@api.put(
    "/me/assignments/{assignment_id}/draft", response_model=SubmissionDraftResponse,
    responses={429: {"description": "RATE_LIMITED: 20 requests/10s and 90/minute per organization/Learner; error.details.retry_after_seconds specifies the wait.",
                     "headers": {"Retry-After": {"schema": {"type": "integer"}, "description": "Seconds until all exceeded fixed windows reset."}}},
               503: {"description": "WRITE_LIMIT_UNAVAILABLE: retryable; no business write performed."}},
)
def save_submission_draft(
    assignment_id: uuid.UUID,
    command: SaveSubmissionDraftCommand,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    actor: Actor = Depends(get_assignment_learner_actor),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    require_role(actor, Role.LEARNER)
    enforce_learner_write_limit(actor, "draft")
    payload = {**command.model_dump(mode="json"), "assignment_id": str(assignment_id)}
    replay = find_replay(
        session,
        actor_id=actor.id,
        command="submission.draft.save",
        key=idempotency_key,
        payload=payload,
    )
    if replay is not None:
        return envelope(request, SubmissionDraftOut(**replay))
    assignment = lock_learner_assignment(session, actor, assignment_id)
    ensure_revision(assignment.revision, command.expected_revision)
    if assignment.status == AssignmentStatus.NEEDS_REVISION and assignment.journey_stage_version_id is not None:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "请先点击重新修改，再保存草稿。")
    if assignment.status not in {
        AssignmentStatus.IN_PROGRESS,
        AssignmentStatus.NEEDS_REVISION,
    }:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "当前任务不能保存草稿。")
    task = session.get(TaskVersion, assignment.task_version_id)
    if task is None:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "任务缺少固定内容版本。")
    from journey_api.exploration_service import ensure_assessment_submission
    ensure_assessment_submission(session, assignment)
    ensure_required_materials_completed(session, assignment, task)
    lock_ready_attachments(
        session,
        actor=actor,
        assignment_id=assignment.id,
        task=task,
        attachment_ids=command.attachment_ids,
    )
    draft = session.scalar(
        select(SubmissionDraft)
        .where(SubmissionDraft.assignment_id == assignment.id)
        .with_for_update()
    )
    if draft is None:
        draft = SubmissionDraft(
            id=uuid.uuid4(),
            organization_id=actor.organization_id,
            assignment_id=assignment.id,
            owner_id=actor.id,
            body=command.body,
            attachment_ids=[str(value) for value in command.attachment_ids],
            revision=1,
        )
        session.add(draft)
    else:
        if draft.owner_id != actor.id or draft.organization_id != actor.organization_id:
            raise ApiError(404, "NOT_FOUND", "没有找到可访问的草稿。")
        draft.body = command.body
        draft.attachment_ids = [str(value) for value in command.attachment_ids]
        draft.revision += 1
        draft.updated_at = func.now()
    session.flush()
    result = SubmissionDraftOut(
        body=draft.body,
        attachment_ids=[uuid.UUID(value) for value in draft.attachment_ids],
        revision=draft.revision,
        updated_at=draft.updated_at,
    )
    store_result(
        session,
        actor_id=actor.id,
        command="submission.draft.save",
        key=idempotency_key,
        payload=payload,
        response=result.model_dump(mode="json"),
    )
    if not getattr(request.state, "defer_exploration_commit", False):
        session.commit()
    return envelope(request, result)


@api.post(
    "/me/assignments/{assignment_id}/evidence-revision/start",
    response_model=CommandResponse,
)
def start_evidence_revision(
    assignment_id: uuid.UUID,
    command: RevisionCommand,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    actor: Actor = Depends(get_assignment_learner_actor),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    require_role(actor, Role.LEARNER)
    payload = {**command.model_dump(mode="json"), "assignment_id": str(assignment_id)}
    replay = find_replay(
        session,
        actor_id=actor.id,
        command="journey_stage.evidence_revision.start",
        key=idempotency_key,
        payload=payload,
    )
    if replay is not None:
        return envelope(request, CommandOut(**replay))
    assignment, enrollment = lock_owned_assignment_for_evidence_revision(
        session, actor, assignment_id
    )
    replay = find_replay(
        session,
        actor_id=actor.id,
        command="journey_stage.evidence_revision.start",
        key=idempotency_key,
        payload=payload,
    )
    if replay is not None:
        return envelope(request, CommandOut(**replay))
    ensure_revision(assignment.revision, command.expected_revision)
    stage = assignment_stage(session, assignment)
    if (
        assignment.status not in {AssignmentStatus.COMPLETED, AssignmentStatus.NEEDS_REVISION}
        or stage is None
    ):
        raise ApiError(409, "INVALID_STATE_TRANSITION", "只有已有审核结果的关卡可以重新修改。")
    submission = session.scalar(
        select(Submission)
        .where(Submission.assignment_id == assignment.id)
        .with_for_update()
    )
    if submission is None or submission.current_version_no < 1:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "当前站点缺少可修订的历史提交。")
    latest = session.scalar(
        select(SubmissionVersion).where(
            SubmissionVersion.submission_id == submission.id,
            SubmissionVersion.version_no == submission.current_version_no,
        )
    )
    if latest is None:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "当前站点缺少可修订的固定版本。")
    existing_draft = session.scalar(
        select(SubmissionDraft)
        .where(SubmissionDraft.assignment_id == assignment.id)
        .with_for_update()
    )
    if existing_draft is not None and assignment.status != AssignmentStatus.NEEDS_REVISION:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "当前站点已有未完成草稿。")
    if enrollment.status == EnrollmentStatus.COMPLETED:
        if not enrollment_has_outcome(session, enrollment) or not formal_journey_is_complete(
            session, enrollment
        ):
            raise ApiError(
                409,
                "INVALID_STATE_TRANSITION",
                "只有已生成固定结果的完整旅程可以在结营后重新测试。",
            )
        enrollment.status = EnrollmentStatus.ACTIVE
        enrollment.revision += 1
    elif enrollment_has_outcome(session, enrollment):
        active_retest = active_post_completion_evidence_retest(session, enrollment)
        if active_retest is not None and active_retest.assignment_id != assignment.id:
            raise ApiError(
                409,
                "INVALID_STATE_TRANSITION",
                "结营后一次只能重新修改一个关卡。",
            )
    if existing_draft is None:
        session.add(
            SubmissionDraft(
                id=uuid.uuid4(),
                organization_id=actor.organization_id,
                assignment_id=assignment.id,
                owner_id=actor.id,
                body=latest.body,
                attachment_ids=[str(value) for value in session.scalars(
                    select(SubmissionVersionAttachment.attachment_id).where(
                        SubmissionVersionAttachment.submission_version_id == latest.id))],
                revision=1,
            )
        )
    assignment.status = AssignmentStatus.IN_PROGRESS
    assignment.revision += 1
    result = {
        "resource_id": str(assignment.id),
        "status": assignment.status.value,
        "revision": assignment.revision,
    }
    store_result(
        session,
        actor_id=actor.id,
        command="journey_stage.evidence_revision.start",
        key=idempotency_key,
        payload=payload,
        response=result,
    )
    add_event(
        session,
        "journey_stage.evidence_revision_started.v1",
        "assignment",
        assignment.id,
    )
    add_audit(
        session,
        request=request,
        actor=actor,
        action="journey_stage.evidence_revision_started",
        resource_type="assignment",
        resource_id=assignment.id,
        details={
            "source_version_no": submission.current_version_no,
            "post_completion_retest": enrollment_has_outcome(session, enrollment),
        },
    )
    session.commit()
    return envelope(request, CommandOut(**result))


@api.post(
    "/me/assignments/{assignment_id}/evidence-revision/cancel",
    response_model=CommandResponse,
)
def cancel_evidence_revision(
    assignment_id: uuid.UUID,
    command: RevisionCommand,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    actor: Actor = Depends(get_assignment_learner_actor),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    require_role(actor, Role.LEARNER)
    payload = {**command.model_dump(mode="json"), "assignment_id": str(assignment_id)}
    replay = find_replay(
        session,
        actor_id=actor.id,
        command="journey_stage.evidence_revision.cancel",
        key=idempotency_key,
        payload=payload,
    )
    if replay is not None:
        return envelope(request, CommandOut(**replay))
    assignment = lock_learner_assignment(session, actor, assignment_id)
    replay = find_replay(
        session,
        actor_id=actor.id,
        command="journey_stage.evidence_revision.cancel",
        key=idempotency_key,
        payload=payload,
    )
    if replay is not None:
        return envelope(request, CommandOut(**replay))
    ensure_revision(assignment.revision, command.expected_revision)
    stage = assignment_stage(session, assignment)
    submission = session.scalar(
        select(Submission).where(Submission.assignment_id == assignment.id)
    )
    if (
        assignment.status != AssignmentStatus.IN_PROGRESS
        or stage is None
        or submission is None
        or submission.current_version_no < 1
    ):
        raise ApiError(409, "INVALID_STATE_TRANSITION", "当前站点没有可取消的重新测试。")
    enrollment = session.get(Enrollment, assignment.enrollment_id)
    if enrollment is None:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "任务缺少有效 Enrollment。")
    post_completion_retest = active_post_completion_evidence_retest(
        session, enrollment
    )
    if (
        post_completion_retest is not None
        and post_completion_retest.assignment_id != assignment.id
    ):
        raise ApiError(409, "INVALID_STATE_TRANSITION", "当前站点不是正在进行的结营后重测。")
    session.execute(
        delete(SubmissionDraft).where(SubmissionDraft.assignment_id == assignment.id)
    )
    # Cancel restores the latest immutable human result, including a rejection.
    latest_decision = session.scalar(
        select(Evaluation.decision)
        .join(SubmissionVersion, SubmissionVersion.id == Evaluation.submission_version_id)
        .where(SubmissionVersion.submission_id == submission.id,
               SubmissionVersion.version_no == submission.current_version_no,
               Evaluation.assignment_id == assignment.id)
    )
    assignment.status = (AssignmentStatus.NEEDS_REVISION
                         if latest_decision == Decision.REVISION_REQUIRED
                         else AssignmentStatus.COMPLETED)
    assignment.revision += 1
    if post_completion_retest is not None and assignment.status == AssignmentStatus.COMPLETED:
        restore_completed_enrollment_after_evidence_retest(session, enrollment)
    result = {
        "resource_id": str(assignment.id),
        "status": assignment.status.value,
        "revision": assignment.revision,
    }
    store_result(
        session,
        actor_id=actor.id,
        command="journey_stage.evidence_revision.cancel",
        key=idempotency_key,
        payload=payload,
        response=result,
    )
    add_event(
        session,
        "journey_stage.evidence_revision_cancelled.v1",
        "assignment",
        assignment.id,
    )
    add_audit(
        session,
        request=request,
        actor=actor,
        action="journey_stage.evidence_revision_cancelled",
        resource_type="assignment",
        resource_id=assignment.id,
        details={"preserved_version_no": submission.current_version_no},
    )
    session.commit()
    return envelope(request, CommandOut(**result))


@api.post(
    "/me/assignments/{assignment_id}/submissions",
    response_model=SubmissionMutationResponse,
    responses={429: {"description": "RATE_LIMITED: 5 requests/10s and 20/minute per organization/Learner; includes idempotent replays; error.details.retry_after_seconds specifies the wait.",
                     "headers": {"Retry-After": {"schema": {"type": "integer"}, "description": "Seconds until all exceeded fixed windows reset."}}},
               503: {"description": "WRITE_LIMIT_UNAVAILABLE: retryable; no business write performed."}},
)
def submit_assignment(
    assignment_id: uuid.UUID,
    command: SubmissionCommand,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    actor: Actor = Depends(get_assignment_learner_actor),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    require_role(actor, Role.LEARNER)
    enforce_learner_write_limit(actor, "submit")
    payload = {**command.model_dump(mode="json"), "assignment_id": str(assignment_id)}
    replay = find_replay(
        session,
        actor_id=actor.id,
        command="assignment.submit",
        key=idempotency_key,
        payload=payload,
    )
    if replay is not None:
        return envelope(request, SubmissionMutationOut(**replay))
    assignment = lock_learner_assignment(session, actor, assignment_id)
    replay = find_replay(
        session,
        actor_id=actor.id,
        command="assignment.submit",
        key=idempotency_key,
        payload=payload,
    )
    if replay is not None:
        return envelope(request, SubmissionMutationOut(**replay))
    ensure_revision(assignment.revision, command.expected_revision)
    source_status = assignment.status
    if source_status == AssignmentStatus.NEEDS_REVISION and assignment.journey_stage_version_id is not None:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "请先点击重新修改，再提交任务。")
    if source_status not in {
        AssignmentStatus.IN_PROGRESS,
        AssignmentStatus.NEEDS_REVISION,
    }:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "当前任务不能提交。")
    task = session.get(TaskVersion, assignment.task_version_id)
    if task is None:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "任务缺少固定内容版本。")
    from journey_api.exploration_service import ensure_assessment_submission
    ensure_assessment_submission(session, assignment)
    # Dynamic exploration AI scores complete their own immutable submission.
    # The generic endpoint must not create an alternate human review for them.
    from journey_api.exploration_models import ExplorationWork
    from journey_api.review_admin_models import PublishedTaskContent
    exploration_work = session.scalar(select(ExplorationWork.assignment_id).where(
        ExplorationWork.assignment_id == assignment.id,
        ExplorationWork.organization_id == actor.organization_id,
        ExplorationWork.user_id == actor.id))
    pinned = session.get(PublishedTaskContent, assignment.task_version_id) if exploration_work else None
    if (pinned and pinned.content.get("camp") == "exploration" and pinned.content.get("reviewMode") == "ai"
            and not get_settings().exploration_manual_review_only):
        raise ApiError(409, "AI_ASSESSMENT_REQUIRED",
            "本任务按 AI 评分标准自动评测，请完成 AI 自测，达到通过分数后直接完成任务。")
    attachments = lock_ready_attachments(
        session,
        actor=actor,
        assignment_id=assignment.id,
        task=task,
        attachment_ids=command.attachment_ids,
    )
    submission = session.scalar(
        select(Submission)
        .where(Submission.assignment_id == assignment.id)
        .with_for_update()
    )
    if submission is None:
        submission = Submission(
            id=uuid.uuid4(),
            organization_id=actor.organization_id,
            assignment_id=assignment.id,
            current_version_no=0,
        )
        session.add(submission)
    version_no = submission.current_version_no + 1
    version = SubmissionVersion(
        id=uuid.uuid4(),
        submission_id=submission.id,
        version_no=version_no,
        body=command.body.strip(),
        ai_use=command.ai_use.model_dump(mode="json"),
        created_by=actor.id,
    )
    session.add(version)
    # IDs are allocated in-process and the assignment row is already locked.
    # Let the unit of work order all dependent INSERTs at commit so a remote
    # database does not pay two avoidable flush round trips per submission.
    for position, attachment in enumerate(attachments, start=1):
        session.add(
            SubmissionVersionAttachment(
                submission_id=submission.id,
                submission_version_id=version.id,
                attachment_id=attachment.id,
                organization_id=assignment.organization_id,
                assignment_id=assignment.id,
                position=position,
            )
        )
    enrollment = session.get(Enrollment, assignment.enrollment_id)
    if enrollment is None:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "任务缺少有效 Enrollment。")
    stage = assignment_stage(session, assignment)
    # Published legacy stages retain their original metadata, but every new
    # submission now requires a formal human review (including Day 1/treasures).
    try:
        target_status = transition_formal_assignment(
            current=source_status,
            event=(FormalAssignmentEvent.RESUBMIT
                   if source_status is AssignmentStatus.NEEDS_REVISION
                   else FormalAssignmentEvent.SUBMIT),
            actor_kind=WorkflowActorKind.LEARNER,
            actor_id=actor.id,
            learner_id=enrollment.learner_id,
            assigned_reviewer_id=enrollment.reviewer_id,
            new_submission_version=True,
        )
    except FormalAssignmentTransitionError as exc:
        raise ApiError(409, "INVALID_STATE_TRANSITION", "当前任务不能提交。") from exc
    # Legacy coaching reviews refer to older versions and cannot review this one.
    for previous in session.scalars(select(Review).where(
        Review.assignment_id == assignment.id,
        Review.review_kind == ReviewKind.LEARNING_COACHING,
        Review.status.in_([ReviewStatus.ASSIGNED, ReviewStatus.IN_REVIEW]),
    ).with_for_update()).all():
        previous.status = ReviewStatus.SUPERSEDED
        previous.superseded_at = datetime.now(UTC)
        previous.revision += 1
    review = Review(
        id=uuid.uuid4(), organization_id=assignment.organization_id,
        assignment_id=assignment.id, submission_id=submission.id,
        submission_version_id=version.id, reviewer_id=enrollment.reviewer_id,
        review_kind=ReviewKind.FORMAL_EVALUATION,
        status=ReviewStatus.ASSIGNED, revision=1,
    )
    session.add(review)
    submission.current_version_no = version_no
    assignment.status = target_status
    assignment.revision += 1
    session.execute(
        delete(SubmissionDraft).where(SubmissionDraft.assignment_id == assignment.id)
    )
    result = SubmissionMutationOut(
        assignment_id=assignment.id,
        assignment_status=public_assignment_status(
            assignment.status
        ),
        assignment_revision=assignment.revision,
        submission_id=submission.id,
        submission_version_id=version.id,
        version_no=version.version_no,
        attachment_ids=[item.id for item in attachments],
    )
    store_result(
        session,
        actor_id=actor.id,
        command="assignment.submit",
        key=idempotency_key,
        payload=payload,
        response=result.model_dump(mode="json"),
    )
    add_event(session, "submission.created.v1", "submission", submission.id)
    add_audit(
        session,
        request=request,
        actor=actor,
        action="submission.version_created",
        resource_type="submission_version",
        resource_id=version.id,
        details={
            "assignment_id": str(assignment.id),
            "submission_id": str(submission.id),
            "version_no": version.version_no,
            "attachment_count": len(attachments),
            "completion_policy": (
                JourneyCompletionPolicy.REVIEW_REQUIRED.value
            ),
        },
    )
    if not getattr(request.state, "defer_exploration_commit", False):
        session.commit()
    return envelope(request, result)


@api.get("/me/submissions/{submission_id}", response_model=SubmissionHistoryResponse)
def submission_history(
    submission_id: uuid.UUID,
    request: Request,
    actor: Actor = Depends(get_learner_actor),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    require_role(actor, Role.LEARNER)
    submission = session.scalar(
        select(Submission)
        .join(Assignment, Assignment.id == Submission.assignment_id)
        .join(Enrollment, Enrollment.id == Assignment.enrollment_id)
        .where(
            Submission.id == submission_id,
            Submission.organization_id == actor.organization_id,
            Enrollment.learner_id == actor.id,
        )
    )
    if submission is None:
        raise ApiError(404, "NOT_FOUND", "没有找到可访问的提交历史。")
    require_assignment_camp(session, actor, submission.assignment_id)
    return envelope(request, submission_out(session, submission))


router = APIRouter()
router.include_router(api)
