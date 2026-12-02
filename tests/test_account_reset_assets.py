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
