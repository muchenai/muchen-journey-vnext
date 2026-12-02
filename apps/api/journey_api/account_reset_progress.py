"""Reset a learner by starting a new record set in the caller's transaction."""
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
import json
from uuid import UUID, uuid4

from sqlalchemy import insert, literal, select

from journey_api.account_learning_owner import current_round, lock_learning_round
from journey_api.academy_models import AcademyLearningRecord
from journey_api.academy_homework_models import AcademyHomework, AcademyHomeworkSubmission
from journey_api.auth import inherited_learner_ids
from journey_api.community_models import KnowledgeFavorite
from journey_api.course_workspace_models import CourseLinkTimer, CourseStudyRecord, CourseStudyAward, CourseStudyPreference, WorkspaceCourse
from journey_api.errors import ApiError
from journey_api.exploration_models import ExplorationProgress, ExplorationWork
from journey_api.guild_models import GuildCertificationRequest, GuildMembership, GuildTaskSubmission
from journey_api.journey_service import FORMAL_JOURNEY_KEY, create_journey_assignments
from journey_api.management_access_models import MallPointExchange, OfflineExperienceGrant
from journey_api.models import (AccountLearningRound, Assignment, AssignmentStatus, Enrollment, EnrollmentStatus,
    JourneyDefinition, JourneyVersion, Role, RoleAssignment, User, UserStatus)
from journey_api.review_admin_models import MedalRedemption, NoviceUnlockDebit


@dataclass
class ProgressPlan:
    owner_id: UUID
    sections: list[dict]
    fingerprint: str


def progress_plan(session, organization_id, principal_id, *, lock=False):
    if lock:
        lock_learning_round(session, principal_id, exclusive=True)
        session.execute(select(User.id).where(User.organization_id == organization_id,
            User.id == principal_id).with_for_update()).one()
    owner = inherited_learner_ids(session, organization_id, [principal_id]).get(principal_id, principal_id)
    if lock:
        session.execute(select(User.id).where(User.organization_id == organization_id,
            User.id == owner).with_for_update()).one()
    # Before the first reset, migrated accounts can have wallet records on both principals.
    wallet_owners = {owner} if current_round(session, organization_id, principal_id) else {principal_id, owner}
    assignments = select(Assignment.id, Assignment.status, Assignment.revision).join(
        Enrollment, Enrollment.id == Assignment.enrollment_id).where(
        Enrollment.organization_id == organization_id, Enrollment.learner_id == owner)
    work = select(ExplorationWork.assignment_id).where(ExplorationWork.organization_id == organization_id,
        ExplorationWork.user_id == owner)
    def owned(model, *columns):
        return select(*columns).where(model.organization_id == organization_id, model.user_id == owner)
    def receipts(model):
        column = model.enrollment_id if model is NoviceUnlockDebit else model.id
        return select(column).where(model.organization_id == organization_id, model.user_id.in_(wallet_owners))
    sections = []
    digest = sha256(f"{organization_id}:{principal_id}:{owner}".encode())
    def section(key, label, *queries):
        count = 0
        for query in queries:
            # Use stable ordering on the projected facts; never include login credentials
            # or copy learner answers to the response/audit trail.
            rows = sorted(json.dumps(list(row), sort_keys=True, default=str) for row in session.execute(query))
            digest.update(json.dumps([key, rows]).encode())
            count += len(rows)
        sections.append(dict(key=key, label=label, count=count))
    section("exploration", "探索营已领取任务", assignments.where(Assignment.id.in_(work)))
    section("novice", "新手村已领取任务", assignments.where(Enrollment.novice_task_id.is_not(None),
        Assignment.id.not_in(work)))
    section("journey", "正式旅程已开始任务", assignments.where(Enrollment.novice_task_id.is_(None),
        Assignment.status != AssignmentStatus.AVAILABLE))
    section("courses", "课程学习与收藏记录", owned(AcademyLearningRecord, AcademyLearningRecord.course_id,
        AcademyLearningRecord.updated_at), select(CourseStudyRecord.course_id, CourseStudyRecord.revision,
        CourseStudyRecord.state).join(WorkspaceCourse).where(WorkspaceCourse.organization_id == organization_id,
        CourseStudyRecord.user_id == owner), select(CourseStudyPreference.course_id).join(WorkspaceCourse).where(
        WorkspaceCourse.organization_id == organization_id, CourseStudyPreference.user_id == owner,
        CourseStudyPreference.saved.is_(True)), select(AcademyHomeworkSubmission.work_id, AcademyHomeworkSubmission.revision)
        .join(AcademyHomework).where(AcademyHomework.organization_id == organization_id,
        AcademyHomeworkSubmission.user_id == owner))
    section("link_time", "外链学习计时记录", owned(CourseLinkTimer, CourseLinkTimer.id, CourseLinkTimer.elapsed_ms,
                                               CourseLinkTimer.last_seen_at, CourseLinkTimer.active))
    section("guild", "公会加入、作业与认证", owned(GuildMembership, GuildMembership.guild_id),
        owned(GuildTaskSubmission, GuildTaskSubmission.guild_id, GuildTaskSubmission.level, GuildTaskSubmission.revision),
        owned(GuildCertificationRequest, GuildCertificationRequest.id, GuildCertificationRequest.status))
    section("rewards", "经验发放与兑换记录", *(receipts(m) for m in (
        CourseStudyAward, OfflineExperienceGrant, MedalRedemption, NoviceUnlockDebit, MallPointExchange)))
    for query in (owned(ExplorationWork, ExplorationWork.task_id, ExplorationWork.opened_materials,
                  ExplorationWork.checkin_confirmed), owned(ExplorationProgress, ExplorationProgress.treasures,
                  ExplorationProgress.unlocked_at)):
        digest.update(json.dumps(sorted(json.dumps(list(r), sort_keys=True, default=str)
            for r in session.execute(query))).encode())
    return ProgressPlan(owner, sections, digest.hexdigest())


def apply_progress_reset(session, organization_id, principal_id, plan):
    principal = session.scalar(select(User).where(User.id == principal_id,
        User.organization_id == organization_id, User.status == UserStatus.ACTIVE).with_for_update())
    if principal is None or plan.owner_id != inherited_learner_ids(session, organization_id,
            [principal_id]).get(principal_id, principal_id):
        raise ApiError(409, "RESET_PREVIEW_CHANGED", "账号学习档案已变化，请重新预览。")
    # Share the locks taken by reviewer transitions before changing their queue scope.
    session.execute(select(Enrollment.id).where(Enrollment.organization_id == organization_id,
        Enrollment.learner_id.in_({principal_id, plan.owner_id})).order_by(Enrollment.id).with_for_update()).all()
    session.execute(select(GuildCertificationRequest.id).where(GuildCertificationRequest.organization_id == organization_id,
        GuildCertificationRequest.user_id.in_({principal_id, plan.owner_id})).order_by(
            GuildCertificationRequest.id).with_for_update()).all()
    if progress_plan(session, organization_id, principal_id, lock=True).fingerprint != plan.fingerprint:
        raise ApiError(409, "RESET_PREVIEW_CHANGED", "学员进度已变化，请重新预览。")
    previous = current_round(session, organization_id, principal_id)
    if previous:
        previous.ended_at = datetime.now(UTC)
        session.flush()
    owner = User(id=uuid4(), organization_id=organization_id, display_name=principal.display_name,
                 status=UserStatus.DISABLED)
    session.add(owner)
    session.flush()
    session.add(RoleAssignment(id=uuid4(), organization_id=organization_id, user_id=owner.id, role=Role.LEARNER))
    session.add(AccountLearningRound(organization_id=organization_id, principal_id=principal.id,
        previous_owner_id=plan.owner_id, owner_id=owner.id))
    # Knowledge-library bookmarks belong to the person, independently of the
    # courses they have studied. Carry their selections into the new round.
    session.execute(insert(KnowledgeFavorite).from_select(["organization_id", "user_id", "item_id"],
        select(KnowledgeFavorite.organization_id, literal(owner.id), KnowledgeFavorite.item_id).where(
            KnowledgeFavorite.organization_id == organization_id, KnowledgeFavorite.user_id == plan.owner_id)))
    # Recreate the ordinary onboarding enrollment, never a later controlled admission.
    # Older invitations could have a fixed set of tasks with no JourneyVersion.
    base = select(Enrollment).where(Enrollment.organization_id == organization_id,
        Enrollment.learner_id == plan.owner_id, Enrollment.novice_task_id.is_(None))
    formal = session.scalar(base.join(JourneyVersion, JourneyVersion.id == Enrollment.journey_version_id)
        .join(JourneyDefinition, JourneyDefinition.id == JourneyVersion.journey_definition_id)
        .where(JourneyDefinition.stable_key == FORMAL_JOURNEY_KEY)
        .order_by(JourneyVersion.version.desc(), Enrollment.id).limit(1))
    template = formal or session.scalar(base.where(Enrollment.journey_version_id.is_(None))
        .order_by(Enrollment.id).limit(1))
    if template:
        fresh = Enrollment(id=uuid4(), organization_id=organization_id, learner_id=owner.id,
            reviewer_id=template.reviewer_id, review_assignment_mode=template.review_assignment_mode,
            journey_version_id=template.journey_version_id, status=EnrollmentStatus.ACTIVE, revision=1)
        session.add(fresh)
        session.flush()
        if formal:
            create_journey_assignments(session, enrollment=fresh)
        else:
            for old in session.scalars(select(Assignment).where(Assignment.enrollment_id == template.id,
                    Assignment.organization_id == organization_id)):
                session.add(Assignment(id=uuid4(), organization_id=organization_id, enrollment_id=fresh.id,
                    task_definition_id=old.task_definition_id, task_version_id=old.task_version_id,
                    position=old.position, status=AssignmentStatus.AVAILABLE, revision=1))
    session.flush()
    return owner.id
