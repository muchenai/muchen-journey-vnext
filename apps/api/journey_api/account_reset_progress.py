"""Reset a learner by starting a new record set or selectively resetting chosen sections in the caller's transaction."""
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
import json
from uuid import UUID, uuid4

from sqlalchemy import delete, insert, literal, select, update

from journey_api.academy_homework_files import AcademyHomeworkFile
from journey_api.academy_homework_models import AcademyHomework, AcademyHomeworkNotification, AcademyHomeworkSubmission
from journey_api.academy_models import AcademyLearningRecord
from journey_api.account_learning_owner import current_round, lock_learning_round
from journey_api.auth import inherited_learner_ids
from journey_api.community_models import GuildContribution, KnowledgeFavorite
from journey_api.course_workspace_models import (
    CourseAnswerFile,
    CourseLinkTimer,
    CourseRosterCode,
    CourseStudyAward,
    CourseStudyPreference,
    CourseStudyRecord,
    WorkspaceCourse,
)
from journey_api.errors import ApiError
from journey_api.exploration_models import ExplorationProgress, ExplorationSelfCheck, ExplorationWork
from journey_api.guild_models import GuildCertificationRequest, GuildMembership, GuildSelection, GuildTaskSubmission
from journey_api.journey_service import FORMAL_JOURNEY_KEY, create_journey_assignments
from journey_api.management_access_models import MallPointExchange, OfflineExperienceGrant
from journey_api.models import (
    AISelfCheck,
    AccountLearningRound,
    Assignment,
    AssignmentStatus,
    Attachment,
    CompletionCode,
    Enrollment,
    EnrollmentStatus,
    HandoffAcceptance,
    JoinContext,
    JourneyDefinition,
    JourneyVersion,
    LearningMaterialCompletion,
    Outcome,
    Role,
    RoleAssignment,
    SubmissionDraft,
    SubmissionVersionAttachment,
    User,
    UserStatus,
)
from journey_api.review_admin_models import MedalRedemption, NoviceUnlockDebit

SECTION_KEYS = ("exploration", "novice", "journey", "courses", "link_time", "guild", "rewards")


@dataclass
class ProgressPlan:
    owner_id: UUID
    sections: list[dict]
    fingerprint: str


def normalize_selected_sections(selected_keys, plan: ProgressPlan) -> list[str]:
    valid_order = [item["key"] for item in plan.sections]
    if selected_keys is None:
        return valid_order
    if (
        not isinstance(selected_keys, list)
        or not selected_keys
        or len(set(selected_keys)) != len(selected_keys)
        or not all(isinstance(key, str) and key in valid_order for key in selected_keys)
    ):
        raise ApiError(422, "INVALID_RESET_SECTIONS", "请至少勾选一项有效的重置内容。")
    chosen = set(selected_keys)
    return [key for key in valid_order if key in chosen]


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


def _create_archived_owner(session, organization_id: UUID, display_name: str) -> UUID:
    """Create a disabled record owner recognized as archived without altering the login's active round."""
    retired = User(id=uuid4(), organization_id=organization_id, display_name=display_name, status=UserStatus.DISABLED)
    sink = User(id=uuid4(), organization_id=organization_id, display_name=display_name, status=UserStatus.DISABLED)
    session.add_all((retired, sink))
    session.flush()
    now = datetime.now(UTC)
    session.add(AccountLearningRound(
        organization_id=organization_id,
        principal_id=retired.id,
        previous_owner_id=retired.id,
        owner_id=sink.id,
        started_at=now,
        ended_at=now,
    ))
    session.flush()
    return retired.id


def _move_enrollments_and_work(session, organization_id: UUID, enrollment_ids: set[UUID],
                               assignment_ids: set[UUID], target_user_id: UUID, *, source_users: set[UUID]) -> None:
    if enrollment_ids:
        session.execute(delete(JoinContext).where(
            JoinContext.organization_id == organization_id,
            JoinContext.enrollment_id.in_(enrollment_ids),
        ))
        session.execute(update(Enrollment).where(
            Enrollment.organization_id == organization_id,
            Enrollment.id.in_(enrollment_ids),
        ).values(learner_id=target_user_id))
    if assignment_ids:
        session.execute(update(AISelfCheck).where(
            AISelfCheck.organization_id == organization_id,
            AISelfCheck.assignment_id.in_(assignment_ids),
            AISelfCheck.learner_id.in_(source_users),
        ).values(learner_id=target_user_id))
        session.execute(update(SubmissionDraft).where(
            SubmissionDraft.organization_id == organization_id,
            SubmissionDraft.assignment_id.in_(assignment_ids),
            SubmissionDraft.owner_id.in_(source_users),
        ).values(owner_id=target_user_id))
        bound_ids = select(SubmissionVersionAttachment.attachment_id).where(
            SubmissionVersionAttachment.organization_id == organization_id,
            SubmissionVersionAttachment.assignment_id.in_(assignment_ids),
        )
        session.execute(update(Attachment).where(
            Attachment.organization_id == organization_id,
            Attachment.assignment_id.in_(assignment_ids),
            Attachment.owner_id.in_(source_users),
            Attachment.id.not_in(bound_ids),
        ).values(owner_id=target_user_id))


def _move_courses(session, organization_id: UUID, source_owner: UUID, target_owner: UUID) -> None:
    org_courses = select(WorkspaceCourse.id).where(WorkspaceCourse.organization_id == organization_id)
    org_homeworks = select(AcademyHomework.id).where(AcademyHomework.organization_id == organization_id)
    session.execute(update(AcademyLearningRecord).where(
        AcademyLearningRecord.organization_id == organization_id,
        AcademyLearningRecord.user_id == source_owner,
    ).values(user_id=target_owner))
    study_rows = session.scalars(select(CourseStudyRecord).where(
        CourseStudyRecord.user_id == source_owner,
        CourseStudyRecord.course_id.in_(org_courses),
    )).all()
    if study_rows:
        # Answer files allow SELECT/INSERT only in production. Retain their IDs
        # and bytes across the parent's cascading delete instead of UPDATE.
        answer_files = [dict(row._mapping) for row in session.execute(select(
            CourseAnswerFile.id, CourseAnswerFile.course_id, CourseAnswerFile.revision,
            CourseAnswerFile.name, CourseAnswerFile.content,
        ).where(CourseAnswerFile.user_id == source_owner, CourseAnswerFile.course_id.in_(org_courses)))]
        for row in study_rows:
            session.add(CourseStudyRecord(
                course_id=row.course_id,
                user_id=target_owner,
                revision=row.revision,
                state=row.state,
            ))
        session.flush()
        session.execute(delete(CourseStudyRecord).where(
            CourseStudyRecord.user_id == source_owner,
            CourseStudyRecord.course_id.in_(org_courses),
        ))
        if answer_files:
            session.execute(insert(CourseAnswerFile), [dict(row, user_id=target_owner) for row in answer_files])
    session.execute(update(CourseStudyPreference).where(
        CourseStudyPreference.user_id == source_owner,
        CourseStudyPreference.course_id.in_(org_courses),
    ).values(user_id=target_owner))
    session.execute(update(CourseRosterCode).where(
        CourseRosterCode.organization_id == organization_id,
        CourseRosterCode.user_id == source_owner,
    ).values(user_id=target_owner))
    session.execute(update(AcademyHomeworkSubmission).where(
        AcademyHomeworkSubmission.user_id == source_owner,
        AcademyHomeworkSubmission.work_id.in_(org_homeworks),
    ).values(user_id=target_owner))
    file_scope = (
        AcademyHomeworkFile.user_id == source_owner,
        AcademyHomeworkFile.kind == "answer",
        AcademyHomeworkFile.work_id.in_(org_homeworks),
    )
    homework_files = [dict(row._mapping) for row in session.execute(select(
        AcademyHomeworkFile.id, AcademyHomeworkFile.work_id, AcademyHomeworkFile.kind,
        AcademyHomeworkFile.name, AcademyHomeworkFile.size, AcademyHomeworkFile.content,
    ).where(*file_scope))]
    if homework_files:
        # This table permits DELETE/INSERT, but not UPDATE.
        session.execute(delete(AcademyHomeworkFile).where(*file_scope))
        session.execute(insert(AcademyHomeworkFile), [dict(row, user_id=target_owner) for row in homework_files])


def _clear_courses(session, organization_id: UUID, owner_id: UUID, retired_id: UUID) -> None:
    org_courses = select(WorkspaceCourse.id).where(WorkspaceCourse.organization_id == organization_id)
    org_homeworks = select(AcademyHomework.id).where(AcademyHomework.organization_id == organization_id)
    session.execute(delete(AcademyLearningRecord).where(
        AcademyLearningRecord.organization_id == organization_id,
        AcademyLearningRecord.user_id == owner_id,
    ))
    session.execute(delete(CourseStudyRecord).where(
        CourseStudyRecord.user_id == owner_id,
        CourseStudyRecord.course_id.in_(org_courses),
    ))
    session.execute(delete(CourseStudyPreference).where(
        CourseStudyPreference.user_id == owner_id,
        CourseStudyPreference.saved.is_(True),
        CourseStudyPreference.course_id.in_(org_courses),
    ))
    session.execute(delete(AcademyHomeworkFile).where(
        AcademyHomeworkFile.user_id == owner_id,
        AcademyHomeworkFile.kind == "answer",
        AcademyHomeworkFile.work_id.in_(org_homeworks),
    ))
    # Production permits updating submissions, not deleting them. Retain the old
    # evidence under an archived owner, outside the learner's active records.
    session.execute(update(AcademyHomeworkSubmission).where(
        AcademyHomeworkSubmission.user_id == owner_id,
        AcademyHomeworkSubmission.work_id.in_(org_homeworks),
    ).values(user_id=retired_id))


def _move_guild(session, organization_id: UUID, source_owner: UUID, target_owner: UUID) -> None:
    for model in (GuildMembership, GuildSelection, GuildTaskSubmission, GuildCertificationRequest, GuildContribution):
        session.execute(update(model).where(
            model.organization_id == organization_id,
            model.user_id == source_owner,
        ).values(user_id=target_owner))


def _clear_guild(session, organization_id: UUID, owner_id: UUID) -> None:
    for model in (GuildTaskSubmission, GuildCertificationRequest, GuildSelection, GuildMembership, GuildContribution):
        session.execute(delete(model).where(
            model.organization_id == organization_id,
            model.user_id == owner_id,
        ))


def _snapshot_formal_template(session, organization_id: UUID, owner_id: UUID):
    base = select(Enrollment).where(
        Enrollment.organization_id == organization_id,
        Enrollment.learner_id == owner_id,
        Enrollment.novice_task_id.is_(None),
    )
    formal = session.scalar(
        base.join(JourneyVersion, JourneyVersion.id == Enrollment.journey_version_id)
        .join(JourneyDefinition, JourneyDefinition.id == JourneyVersion.journey_definition_id)
        .where(JourneyDefinition.stable_key == FORMAL_JOURNEY_KEY)
        .order_by(JourneyVersion.version.desc(), Enrollment.id)
        .limit(1)
    )
    template = formal or session.scalar(
        base.where(Enrollment.journey_version_id.is_(None)).order_by(Enrollment.id).limit(1)
    )
    template_assignments = (
        list(session.scalars(select(Assignment).where(
            Assignment.enrollment_id == template.id,
            Assignment.organization_id == organization_id,
        ).order_by(Assignment.position)))
        if template is not None
        else []
    )
    return formal, template, template_assignments


def _create_formal_enrollment_from_template(session, organization_id: UUID, target_owner: UUID,
                                            formal, template, template_assignments, *, keep_progress: bool = False) -> None:
    if template is None:
        return
    fresh = Enrollment(
        id=uuid4(),
        organization_id=organization_id,
        learner_id=target_owner,
        reviewer_id=template.reviewer_id,
        review_assignment_mode=template.review_assignment_mode,
        journey_version_id=template.journey_version_id,
        status=template.status if keep_progress else EnrollmentStatus.ACTIVE,
        revision=1,
    )
    session.add(fresh)
    session.flush()
    if formal and not keep_progress:
        create_journey_assignments(session, enrollment=fresh)
    else:
        assignment_map: dict[UUID, UUID] = {}
        for old in template_assignments:
            copied_id = uuid4()
            assignment_map[old.id] = copied_id
            session.add(Assignment(
                id=copied_id,
                organization_id=organization_id,
                enrollment_id=fresh.id,
                journey_stage_version_id=old.journey_stage_version_id if keep_progress else None,
                task_definition_id=old.task_definition_id,
                task_version_id=old.task_version_id,
                position=old.position,
                status=old.status if keep_progress else AssignmentStatus.AVAILABLE,
                revision=1,
            ))
        session.flush()
        if keep_progress and assignment_map:
            old_completions = session.scalars(select(LearningMaterialCompletion).where(
                LearningMaterialCompletion.organization_id == organization_id,
                LearningMaterialCompletion.enrollment_id == template.id,
            )).all()
            for comp in old_completions:
                if new_assignment_id := assignment_map.get(comp.assignment_id):
                    session.add(LearningMaterialCompletion(
                        id=uuid4(),
                        organization_id=organization_id,
                        enrollment_id=fresh.id,
                        assignment_id=new_assignment_id,
                        learner_id=target_owner,
                        task_version_id=comp.task_version_id,
                        material_key=comp.material_key,
                        completed_at=comp.completed_at,
                    ))


def apply_progress_reset(session, organization_id, principal_id, plan, selected_keys=None):
    selected = set(normalize_selected_sections(selected_keys, plan))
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

    old_owner = plan.owner_id
    active_round = current_round(session, organization_id, principal_id)
    wallet_owners = {old_owner} if active_round else {principal_id, old_owner}

    # Snapshot section boundaries upfront before mutating any rows.
    exp_assignment_ids = set(session.scalars(select(ExplorationWork.assignment_id).where(
        ExplorationWork.organization_id == organization_id,
        ExplorationWork.user_id == old_owner,
    )))
    exp_enrollment_ids = (
        set(session.scalars(select(Assignment.enrollment_id).where(
            Assignment.organization_id == organization_id,
            Assignment.id.in_(exp_assignment_ids),
        )))
        if exp_assignment_ids
        else set()
    )
    novice_filter = [
        Enrollment.organization_id == organization_id,
        Enrollment.learner_id.in_(wallet_owners),
        Enrollment.novice_task_id.is_not(None),
    ]
    if exp_enrollment_ids:
        novice_filter.append(Enrollment.id.not_in(exp_enrollment_ids))
    novice_enrollment_ids = set(session.scalars(select(Enrollment.id).where(*novice_filter)))
    novice_assignment_ids = (
        set(session.scalars(select(Assignment.id).where(
            Assignment.organization_id == organization_id,
            Assignment.enrollment_id.in_(novice_enrollment_ids),
        )))
        if novice_enrollment_ids
        else set()
    )
    formal_enrollment_ids = set(session.scalars(select(Enrollment.id).where(
        Enrollment.organization_id == organization_id,
        Enrollment.learner_id == old_owner,
        Enrollment.novice_task_id.is_(None),
    )))
    formal_assignment_ids = (
        set(session.scalars(select(Assignment.id).where(
            Assignment.organization_id == organization_id,
            Assignment.enrollment_id.in_(formal_enrollment_ids),
        )))
        if formal_enrollment_ids
        else set()
    )
    formal_locked = bool(formal_enrollment_ids) and any(
        session.scalar(query.limit(1)) is not None
        for query in (
            select(LearningMaterialCompletion.id).where(LearningMaterialCompletion.enrollment_id.in_(formal_enrollment_ids)),
            select(Outcome.id).where(Outcome.enrollment_id.in_(formal_enrollment_ids)),
            select(HandoffAcceptance.id).where(HandoffAcceptance.target_enrollment_id.in_(formal_enrollment_ids)),
        )
    )
    formal, template, template_assignments = _snapshot_formal_template(session, organization_id, old_owner)

    # Switch to a new learning round whenever immutable reward receipts are reset,
    # when all sections are reset, or when formal journey has immutable composite-FK rows.
    switch_round = (
        selected == set(SECTION_KEYS)
        or "rewards" in selected
        or ("journey" in selected and formal_locked)
    )

    if switch_round:
        if active_round:
            active_round.ended_at = datetime.now(UTC)
            session.flush()
        owner = User(id=uuid4(), organization_id=organization_id, display_name=principal.display_name,
                     status=UserStatus.DISABLED)
        session.add(owner)
        session.flush()
        session.add(RoleAssignment(id=uuid4(), organization_id=organization_id, user_id=owner.id, role=Role.LEARNER))
        session.add(AccountLearningRound(organization_id=organization_id, principal_id=principal.id,
            previous_owner_id=old_owner, owner_id=owner.id))
        # Knowledge-library bookmarks belong to the person, independently of the
        # courses they have studied. Carry their selections into the new round.
        session.execute(insert(KnowledgeFavorite).from_select(["organization_id", "user_id", "item_id"],
            select(KnowledgeFavorite.organization_id, literal(owner.id), KnowledgeFavorite.item_id).where(
                KnowledgeFavorite.organization_id == organization_id, KnowledgeFavorite.user_id == old_owner)))

        if "journey" in selected:
            _create_formal_enrollment_from_template(
                session, organization_id, owner.id, formal, template, template_assignments, keep_progress=False,
            )
        else:
            if not formal_locked:
                _move_enrollments_and_work(
                    session, organization_id, formal_enrollment_ids, formal_assignment_ids, owner.id,
                    source_users={old_owner},
                )
                session.execute(update(CompletionCode).where(
                    CompletionCode.organization_id == organization_id,
                    CompletionCode.user_id == old_owner,
                    CompletionCode.used_at.is_(None),
                ).values(user_id=owner.id))
            else:
                _create_formal_enrollment_from_template(
                    session, organization_id, owner.id, formal, template, template_assignments, keep_progress=True,
                )

        if "exploration" not in selected:
            _move_enrollments_and_work(
                session, organization_id, exp_enrollment_ids, exp_assignment_ids, owner.id,
                source_users={old_owner},
            )
            for model in (ExplorationWork, ExplorationProgress, ExplorationSelfCheck):
                session.execute(update(model).where(
                    model.organization_id == organization_id,
                    model.user_id == old_owner,
                ).values(user_id=owner.id))

        if "novice" not in selected:
            _move_enrollments_and_work(
                session, organization_id, novice_enrollment_ids, novice_assignment_ids, owner.id,
                source_users=wallet_owners,
            )

        if "courses" not in selected:
            _move_courses(session, organization_id, old_owner, owner.id)

        if "link_time" not in selected:
            session.execute(update(CourseLinkTimer).where(
                CourseLinkTimer.organization_id == organization_id,
                CourseLinkTimer.user_id == old_owner,
            ).values(user_id=owner.id))

        if "guild" not in selected:
            _move_guild(session, organization_id, old_owner, owner.id)

        if "rewards" not in selected:
            # Transfer mutable reward receipts when a round switch was triggered solely by locked formal journey rows.
            seen_awards: set[tuple[UUID, str]] = set()
            for award in session.scalars(select(CourseStudyAward).where(
                CourseStudyAward.organization_id == organization_id,
                CourseStudyAward.user_id.in_(wallet_owners),
            )):
                key = (award.course_id, award.award_key)
                if key not in seen_awards:
                    seen_awards.add(key)
                    award.user_id = owner.id
                    session.execute(update(AcademyHomeworkNotification).where(
                        AcademyHomeworkNotification.organization_id == organization_id,
                        AcademyHomeworkNotification.id == award.id,
                        AcademyHomeworkNotification.event_type == "COURSE_XP",
                    ).values(learner_id=owner.id))
            seen_batches: set[str] = set()
            for grant in session.scalars(select(OfflineExperienceGrant).where(
                OfflineExperienceGrant.organization_id == organization_id,
                OfflineExperienceGrant.user_id.in_(wallet_owners),
            )):
                if grant.batch not in seen_batches:
                    seen_batches.add(grant.batch)
                    grant.user_id = owner.id
            seen_keys: set[str] = set()
            for exch in session.scalars(select(MallPointExchange).where(
                MallPointExchange.organization_id == organization_id,
                MallPointExchange.user_id.in_(wallet_owners),
            )):
                if exch.request_key not in seen_keys:
                    seen_keys.add(exch.request_key)
                    exch.user_id = owner.id

        session.flush()
        return owner.id

    # In-place selective reset: keep active record owner untouched and archive/clear only selected sections.
    retired_id: UUID | None = None
    if selected & {"exploration", "novice", "journey", "courses", "link_time"}:
        retired_id = _create_archived_owner(session, organization_id, principal.display_name)

    if "exploration" in selected and retired_id is not None:
        _move_enrollments_and_work(
            session, organization_id, exp_enrollment_ids, exp_assignment_ids, retired_id,
            source_users={old_owner},
        )
        for model in (ExplorationWork, ExplorationProgress, ExplorationSelfCheck):
            session.execute(update(model).where(
                model.organization_id == organization_id,
                model.user_id == old_owner,
            ).values(user_id=retired_id))

    if "novice" in selected and retired_id is not None:
        _move_enrollments_and_work(
            session, organization_id, novice_enrollment_ids, novice_assignment_ids, retired_id,
            source_users=wallet_owners,
        )

    if "journey" in selected and retired_id is not None:
        _move_enrollments_and_work(
            session, organization_id, formal_enrollment_ids, formal_assignment_ids, retired_id,
            source_users={old_owner},
        )
        session.execute(update(CompletionCode).where(
            CompletionCode.organization_id == organization_id,
            CompletionCode.user_id == old_owner,
            CompletionCode.used_at.is_(None),
        ).values(user_id=retired_id))
        _create_formal_enrollment_from_template(
            session, organization_id, old_owner, formal, template, template_assignments, keep_progress=False,
        )

    if "courses" in selected and retired_id is not None:
        _clear_courses(session, organization_id, old_owner, retired_id)

    if "link_time" in selected and retired_id is not None:
        session.execute(update(CourseLinkTimer).where(
            CourseLinkTimer.organization_id == organization_id,
            CourseLinkTimer.user_id == old_owner,
        ).values(user_id=retired_id, active=False))

    if "guild" in selected:
        _clear_guild(session, organization_id, old_owner)

    session.flush()
    return old_owner
