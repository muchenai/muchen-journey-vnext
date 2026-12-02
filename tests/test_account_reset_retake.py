"""A reset must let the same signed-in learner do the same published task again."""
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from journey_api.db import SessionLocal
from journey_api.models import Assignment, Enrollment, LocalNotificationReceipt, NotificationStatus, Review
from journey_worker.main import (RecipientDeliveryError, WorkerSettings, claim_next, notification_account,
                                 process_claimed, require_current_delivery)
from test_dynamic_exploration import command, exploration, post, publish, read
from test_outcome_notifications_timeline import approve, notification_state
from test_wp09_feishu_identity import assert_ok


@pytest.mark.parametrize("exploration", ["NICKNAME_PHONE", "FEISHU"], indirect=True)
def test_reset_reopens_tasks_without_changing_the_login_or_old_evidence(exploration):
    staff, learner, _author = exploration
    principal = assert_ok(learner[0].get("/api/v1/session"))["user_id"]
    reading_id, _, _ = publish(exploration)
    assessment_id, _, _ = publish(exploration, "assessment")
    reading = assert_ok(command(learner, read(learner, reading_id), "readMaterial", index=0))
    reading = assert_ok(command(learner, reading, "completeLearning"))
    assert reading["status"] == "completed"
    assessment = assert_ok(command(learner, read(learner, assessment_id), "claim"))
    assessment = assert_ok(command(learner, assessment, "submit", answer="已阅读学习材料，附上测试过程与结果。"))
    old_assignment = uuid.UUID(assessment["assignmentId"])
    with SessionLocal() as session:
        old_review = session.scalars(select(Review).where(Review.assignment_id == old_assignment)).one()
        old_review_id = old_review.id
        org = old_review.organization_id
    review_path = f"/api/v1/review-admin/reviews/{old_review_id}"
    assert_ok(staff[0].get(review_path))

    path = f"review-admin/account-reset/accounts/{principal}"
    preview = assert_ok(staff[0].get(f"/api/v1/{path}/preview"))
    reset = assert_ok(post(staff, f"{path}/reset", {
        "previewToken": preview["previewToken"], "confirmedAccountId": principal,
    }))
    assert reset["reset"] is True
    assert assert_ok(learner[0].get("/api/v1/session"))["user_id"] == principal
    assert staff[0].get(review_path).status_code in (404, 409)
    assert learner[0].get(f"/api/v1/me/assignments/{old_assignment}").status_code == 404
    fresh = read(learner, reading_id)
    assert not fresh["claimed"] and fresh["openedMaterials"] == []
    fresh = assert_ok(command(learner, fresh, "readMaterial", index=0))
    fresh = assert_ok(command(learner, fresh, "completeLearning"))
    assert fresh["status"] == "completed" and fresh["assignmentId"] != reading["assignmentId"]
    assessment = assert_ok(command(learner, read(learner, assessment_id), "claim"))
    assert assessment["submissionCount"] == 0
    assessment = assert_ok(command(learner, assessment, "submit", answer="第二轮重新作答并提交，等待导师审核。"))
    assert assessment["status"] == "pending" and uuid.UUID(assessment["assignmentId"]) != old_assignment
    with SessionLocal() as session:
        new_owner = session.scalar(select(Enrollment.learner_id).join(Assignment).where(
            Assignment.id == uuid.UUID(assessment["assignmentId"])))
        assert session.get(Review, old_review_id) is not None
        assert session.scalar(select(notification_account(org, new_owner))) == uuid.UUID(principal)
        with pytest.raises(RecipientDeliveryError, match="LEARNING_ROUND_ARCHIVED"):
            require_current_delivery(session, SimpleNamespace(organization_id=org, recipient_user_id=uuid.UUID(principal)))


def test_reset_between_claim_and_delivery_suppresses_the_old_notification(system_task_reviewer):
    from journey_api.account_reset_progress import apply_progress_reset, progress_plan

    flow = approve(f"reset-delivery-{uuid.uuid4().hex}")
    outcome, _, delivery, event = notification_state(flow["evaluation_id"])
    settings = WorkerSettings.from_env()
    claim = claim_next(settings, event_id=event.id)
    assert claim is not None
    with SessionLocal.begin() as session:
        plan = progress_plan(session, outcome.organization_id, outcome.learner_id, lock=True)
        apply_progress_reset(session, outcome.organization_id, outcome.learner_id, plan)
    assert process_claimed(claim, settings)
    _, _, after, _ = notification_state(flow["evaluation_id"])
    assert after.status == NotificationStatus.DEAD and after.last_error_code == "LEARNING_ROUND_ARCHIVED"
    with SessionLocal() as session:
        assert session.scalar(select(LocalNotificationReceipt.id).where(
            LocalNotificationReceipt.delivery_id == delivery.id)) is None
