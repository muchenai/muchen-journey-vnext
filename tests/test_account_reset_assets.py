from uuid import uuid4

from sqlalchemy import select

from journey_api.account_learning_owner import archived_owner
from journey_api.account_reset_progress import apply_progress_reset, progress_plan
from journey_api.auth import Actor, get_learner_actor
from journey_api.community_models import KnowledgeFavorite
from journey_api.course_workspace_models import CourseStudyPreference, WorkspaceCourse
from journey_api.db import SessionLocal
from journey_api.fixtures import ORGANIZATION_ID, REVIEWER_ID
from journey_api.guild_routes import owned_evidence
from journey_api.management_access_models import MallPointExchange, OfflineExperienceGrant
from journey_api.models import Role, RoleAssignment, User, UserStatus
from journey_api.novice_economy import growth_history, owned_exchanges, wallet
from journey_api.review_admin_models import MedalDefinition, MedalRedemption


def test_reset_archives_course_progress_and_unspent_xp_but_preserves_redeemed_assets_and_bookmarks():
    org, principal, course, bookmark, medal = ORGANIZATION_ID, uuid4(), uuid4(), uuid4(), uuid4()
    with SessionLocal() as session:
        session.add(User(id=principal, organization_id=org, display_name="Reset asset fixture", status=UserStatus.ACTIVE))
        session.add(WorkspaceCourse(id=course, organization_id=org, author_id=REVIEWER_ID, scope="academy", draft={}))
        session.add(MedalDefinition(id=medal, organization_id=org, created_by=REVIEWER_ID, revision=1, content={"stock": 4}))
        session.flush()
        session.add(RoleAssignment(id=uuid4(), organization_id=org, user_id=principal, role=Role.LEARNER))
        session.add(CourseStudyPreference(course_id=course, user_id=principal, saved=True))
        session.add(KnowledgeFavorite(organization_id=org, user_id=principal, item_id=bookmark))
        session.add(MedalRedemption(id=uuid4(), organization_id=org, user_id=principal, medal_id=medal,
            content={"medalName": "Test", "costs": [], "artworkLevel": 1}))
        session.add(MallPointExchange(organization_id=org, user_id=principal, points=5, spent_xp=50, request_key="test-asset-exchange"))
        session.add(OfflineExperienceGrant(organization_id=org, user_id=principal, issuer_id=REVIEWER_ID,
            batch="test-round", reason="test", xp=100, content={}))
        session.flush()
        plan = progress_plan(session, org, principal, lock=True)
        assert next(x for x in plan.sections if x["key"] == "courses")["count"] == 1
        owner = apply_progress_reset(session, org, principal, plan)
        learner = get_learner_actor(Actor(principal, org, frozenset({Role.LEARNER}), "Test", inherited_learner_id=owner))
        result = wallet(session, learner)
        assert result["availableXp"] == 0 and result["mallPoints"] == 5 and result["ownedMedalCount"] == 1
        assert session.scalar(owned_exchanges(session, MedalRedemption, learner)).medal_id == medal
        assert len(owned_evidence(session, org, owner)) == 1
        assert growth_history(session, learner)["total"] == 2
        assert session.get(KnowledgeFavorite, (org, owner, bookmark))
        assert not session.get(CourseStudyPreference, (course, owner))
        assert session.scalar(select(archived_owner(org, principal)))
        assert not session.scalar(select(archived_owner(org, owner)))


def test_selective_reset_only_clears_checked_sections_and_preserves_unchecked_progress():
    from datetime import UTC, datetime
    from journey_api.course_workspace_models import CourseLinkTimer
    from journey_api.fixtures import TASK_DEFINITION_ID, TASK_VERSION_ID
    from journey_api.guild_models import GuildMembership
    from journey_api.models import Assignment, AssignmentStatus, Enrollment, EnrollmentStatus

    org, principal, course = ORGANIZATION_ID, uuid4(), uuid4()
    novice_enr, novice_asg = uuid4(), uuid4()
    now = datetime.now(UTC)
    with SessionLocal() as session:
        session.add(User(id=principal, organization_id=org, display_name="Selective reset fixture", status=UserStatus.ACTIVE))
        session.add(WorkspaceCourse(id=course, organization_id=org, author_id=REVIEWER_ID, scope="academy", draft={}))
        session.flush()
        session.add(RoleAssignment(id=uuid4(), organization_id=org, user_id=principal, role=Role.LEARNER))
        session.add(Enrollment(id=novice_enr, organization_id=org, learner_id=principal, reviewer_id=REVIEWER_ID,
                               novice_task_id=TASK_DEFINITION_ID, status=EnrollmentStatus.ACTIVE, revision=1))
        session.flush()
        session.add(Assignment(id=novice_asg, organization_id=org, enrollment_id=novice_enr,
                               task_definition_id=TASK_DEFINITION_ID, task_version_id=TASK_VERSION_ID, position=1,
                               status=AssignmentStatus.IN_PROGRESS, revision=1))
        session.add(CourseStudyPreference(course_id=course, user_id=principal, saved=True))
        session.add(CourseLinkTimer(id=uuid4(), organization_id=org, user_id=principal, scope="academy",
                                    course_id=course, revision=1, material_id="m1", started_at=now,
                                    last_seen_at=now, elapsed_ms=12000, active=False))
        session.add(GuildMembership(organization_id=org, user_id=principal, guild_id="product"))
        session.add(OfflineExperienceGrant(organization_id=org, user_id=principal, issuer_id=REVIEWER_ID,
                                           batch="selective-batch", reason="keep-xp", xp=80, content={}))
        session.add(MallPointExchange(organization_id=org, user_id=principal, points=2, spent_xp=20,
                                      request_key="selective-exchange"))
        session.flush()

        # 1. Reset ONLY novice & link_time; courses, guild, and rewards must remain untouched.
        plan1 = progress_plan(session, org, principal, lock=True)
        counts1 = {item["key"]: item["count"] for item in plan1.sections}
        assert counts1["novice"] == 1 and counts1["courses"] == 1 and counts1["link_time"] == 1
        assert counts1["guild"] == 1 and counts1["rewards"] == 2

        owner1 = apply_progress_reset(session, org, principal, plan1, selected_keys=["novice", "link_time"])
        assert owner1 == principal
        after1 = {item["key"]: item["count"] for item in progress_plan(session, org, principal).sections}
        assert after1["novice"] == 0 and after1["link_time"] == 0
        assert after1["courses"] == 1 and after1["guild"] == 1 and after1["rewards"] == 2
        learner1 = get_learner_actor(Actor(principal, org, frozenset({Role.LEARNER}), "Test", inherited_learner_id=None))
        bal1 = wallet(session, learner1)
        assert bal1["availableXp"] == 60 and bal1["mallPoints"] == 2

        # 2. Reset ONLY rewards (triggers round switch); courses & guild must carry forward to new owner!
        plan2 = progress_plan(session, org, principal, lock=True)
        owner2 = apply_progress_reset(session, org, principal, plan2, selected_keys=["rewards"])
        assert owner2 != principal
        after2 = {item["key"]: item["count"] for item in progress_plan(session, org, principal).sections}
        assert after2["rewards"] == 0
        assert after2["courses"] == 1 and after2["guild"] == 1
        learner2 = get_learner_actor(Actor(principal, org, frozenset({Role.LEARNER}), "Test", inherited_learner_id=owner2))
        bal2 = wallet(session, learner2)
        assert bal2["availableXp"] == 0 and bal2["mallPoints"] == 2

