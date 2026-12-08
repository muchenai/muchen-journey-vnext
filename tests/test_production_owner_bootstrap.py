"""Production owner resolution against real ORM identities, without provider calls."""
from datetime import UTC, datetime
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import uuid

import pytest
from sqlalchemy import func, select
from journey_api import approved_owners
from journey_api.db import SessionLocal
from journey_api.directory_cache_models import DirectoryMember
from journey_api.models import AuditEntry, ExternalIdentity, Organization, Role, RoleAssignment, User, UserStatus
from journey_api.review_admin_models import ReviewAdminAccess

spec = importlib.util.spec_from_file_location('production_owner_bootstrap',
    Path(__file__).resolve().parents[1] / 'deploy/admin-directory/bootstrap_owners.py')
bootstrap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)


@pytest.fixture
def owners(monkeypatch):
    with SessionLocal() as session:
        org = uuid.uuid4()
        li, legacy_liu, current_liu = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        monkeypatch.setattr(bootstrap, 'OWNERS', [
            ('李鑫波','e10822a0',str(li)), ('刘默文','f20eef44',str(legacy_liu))])
        session.add(Organization(id=org,name='Owner bootstrap test'))
        session.flush()
        for uid, name in [(li,'李鑫波'),(legacy_liu,'刘默文'),(current_liu,'刘默文')]:
            session.add(User(id=uid,organization_id=org,display_name=name,status=UserStatus.ACTIVE))
        session.flush()
        for uid, role in [(li,Role.REVIEWER),(legacy_liu,Role.REVIEWER),(current_liu,Role.LEARNER)]:
            session.add(RoleAssignment(id=uuid.uuid4(),organization_id=org,user_id=uid,role=role))
        verified = []
        for expected, actual, name, suffix in [(li,li,'李鑫波','e10822a0'),(legacy_liu,current_liu,'刘默文','f20eef44')]:
            person={'name':name,'open_id':'ou_'+uuid.uuid4().hex+suffix}
            verified.append((expected,person))
            session.add(ExternalIdentity(id=uuid.uuid4(),organization_id=org,user_id=actual,
                provider='FEISHU',subject=bootstrap.directory_subject(person['open_id']),revision=1))
        session.flush()
        yield session, org, verified, li, legacy_liu, current_liu
        session.rollback()


def identity_for(session, person):
    return session.scalar(select(ExternalIdentity).where(
        ExternalIdentity.subject == bootstrap.directory_subject(person['open_id'])))


def test_default_owners_roster_includes_lizhongxu():
    assert [(name, suffix) for name, suffix, _ in bootstrap.OWNERS] == [
        ('李鑫波', 'e10822a0'),
        ('刘默文', 'f20eef44'),
        ('李忠旭', '0aded7c0'),
    ]
    assert bootstrap.OWNERS[2][2] is None


def test_existing_feishu_learner_receives_approved_grant_without_rebinding_or_merging(owners):
    session, org, verified, li, legacy, current = owners
    identity_id = identity_for(session,verified[1][1]).id
    bootstrap.configure_owners(session,org,verified,apply=False,release='test')
    assert not session.scalar(select(ReviewAdminAccess).where(ReviewAdminAccess.organization_id==org))
    bootstrap.configure_owners(session,org,verified,apply=True,release='test')
    assert identity_for(session,verified[1][1]).id == identity_id
    assert identity_for(session,verified[1][1]).user_id == current
    assert session.get(ReviewAdminAccess,legacy) is None
    assert session.get(User,legacy).display_name == '刘默文'
    assert set(session.scalars(select(User.id).where(User.organization_id==org))) == {li,legacy,current}
    assert set(session.scalars(select(RoleAssignment.role).where(RoleAssignment.user_id==current))) == {Role.LEARNER,Role.REVIEWER}
    assert set(session.scalars(select(ReviewAdminAccess.user_id).where(ReviewAdminAccess.organization_id==org))) == {li,current}
    audits = session.scalar(select(func.count()).select_from(AuditEntry).where(AuditEntry.organization_id==org))
    bootstrap.configure_owners(session,org,verified,apply=True,release='test')
    assert session.scalar(select(func.count()).select_from(AuditEntry).where(AuditEntry.organization_id==org)) == audits


@pytest.mark.parametrize('problem,code',[
    ('revoked','OWNER_IDENTITY_REVOKED'),('disabled','OWNER_USER_MISMATCH'),
    ('wrong_name','OWNER_USER_MISMATCH'),('wrong_org','OWNER_IDENTITY_WRONG_ORGANIZATION')])
def test_invalid_bound_identity_still_blocks_owner_grant(owners,problem,code):
    session, org, verified, _, _, current = owners
    identity = identity_for(session,verified[1][1])
    user = session.get(User,current)
    if problem == 'revoked':
        identity.revoked_at = datetime.now(UTC)
    elif problem == 'disabled':
        user.status = UserStatus.DISABLED
    elif problem == 'wrong_name':
        user.display_name = 'Different person'
    else:
        other = uuid.uuid4(); other_user = uuid.uuid4()
        session.add(Organization(id=other,name='Other organization')); session.flush()
        session.add(User(id=other_user,organization_id=other,display_name='刘默文',status=UserStatus.ACTIVE)); session.flush()
        identity.organization_id=other; identity.user_id=other_user
    session.flush()
    with pytest.raises(AssertionError, match=code):
        bootstrap.configure_owners(session,org,verified,apply=True,release='test')
    assert not session.scalar(select(ReviewAdminAccess).where(ReviewAdminAccess.organization_id==org))


def test_first_owner_stays_pinned_to_existing_approved_user(owners):
    session, org, verified, _, _, _ = owners
    other = User(id=uuid.uuid4(),organization_id=org,display_name='李鑫波',status=UserStatus.ACTIVE)
    session.add(other); session.flush()
    identity_for(session,verified[0][1]).user_id=other.id
    session.flush()
    with pytest.raises(AssertionError,match='PINNED_OWNER_IDENTITY_MISMATCH'):
        bootstrap.configure_owners(session,org,verified,apply=True,release='test')


def test_unbound_historical_reviewer_is_used_only_when_identity_does_not_exist(owners):
    session, org, verified, _, legacy, current = owners
    session.delete(identity_for(session,verified[1][1])); session.flush()
    bootstrap.configure_owners(session,org,verified,apply=False,release='test')
    assert identity_for(session,verified[1][1]) is None
    bootstrap.configure_owners(session,org,verified,apply=True,release='test')
    assert identity_for(session,verified[1][1]).user_id == legacy
    assert session.get(ReviewAdminAccess,legacy).can_grant_super_admin
    assert session.get(ReviewAdminAccess,current) is None


def test_revoked_explicit_access_is_not_reactivated(owners):
    session, org, verified, li, _, current = owners
    session.add(ReviewAdminAccess(user_id=current,organization_id=org,access_role='admin',
        level='初级',domain='产品开发',granted_by=li,revoked_at=datetime.now(UTC)))
    session.flush()
    with pytest.raises(AssertionError,match='OWNER_ACCESS_CONFLICT'):
        bootstrap.configure_owners(session,org,verified,apply=True,release='test')
    assert session.get(ReviewAdminAccess,current).revoked_at is not None


def test_bootstrap_promotes_existing_non_grantor_super_admin_and_provisions_unbound_owner(monkeypatch):
    with SessionLocal() as session:
        org = uuid.uuid4()
        li = uuid.uuid4()
        liu = uuid.uuid4()
        zhongxu = uuid.uuid4()
        monkeypatch.setattr(bootstrap, 'OWNERS', [
            ('李鑫波', 'e10822a0', str(li)),
            ('刘默文', 'f20eef44', str(liu)),
            ('李忠旭', '0aded7c0', None),
        ])
        session.add(Organization(id=org, name='Three owners bootstrap test'))
        session.flush()
        for uid, name in [(li, '李鑫波'), (liu, '刘默文'), (zhongxu, '李忠旭')]:
            session.add(User(id=uid, organization_id=org, display_name=name, status=UserStatus.ACTIVE))
        session.flush()
        for uid in (li, liu, zhongxu):
            session.add(RoleAssignment(id=uuid.uuid4(), organization_id=org, user_id=uid, role=Role.REVIEWER))
        # Existing active super_admin without can_grant_super_admin must be promoted cleanly.
        session.add(ReviewAdminAccess(
            user_id=zhongxu, organization_id=org, access_role='super_admin',
            can_grant_super_admin=False, level='高级', domain='产品开发', granted_by=li, revision=2,
        ))
        verified = []
        for expected, actual, name, suffix in [
            (li, li, '李鑫波', 'e10822a0'),
            (liu, liu, '刘默文', 'f20eef44'),
            (None, zhongxu, '李忠旭', '0aded7c0'),
        ]:
            person = {'name': name, 'open_id': 'ou_' + uuid.uuid4().hex[:24] + suffix}
            verified.append((expected, person))
            session.add(ExternalIdentity(
                id=uuid.uuid4(), organization_id=org, user_id=actual,
                provider='FEISHU', subject=bootstrap.directory_subject(person['open_id']), revision=1,
            ))
        session.flush()

        bootstrap.configure_owners(session, org, verified, apply=False, release='test')
        assert session.get(ReviewAdminAccess, zhongxu).can_grant_super_admin is False

        bootstrap.configure_owners(session, org, verified, apply=True, release='test')
        promoted = session.get(ReviewAdminAccess, zhongxu)
        assert promoted.access_role == 'super_admin'
        assert promoted.can_grant_super_admin is True
        assert promoted.revision == 3

        # Also verify unbound third owner provisioning (e.g. first-time production deployment before Feishu login).
        unbound_person = {'name': '李忠旭', 'open_id': 'ou_' + ('a' * 24) + '0aded7c0'}
        session.delete(promoted)
        session.delete(identity_for(session, verified[2][1]))
        session.flush()
        verified_unbound = [verified[0], verified[1], (None, unbound_person)]
        before_users = set(session.scalars(select(User.id).where(User.organization_id == org)))
        bootstrap.configure_owners(session, org, verified_unbound, apply=False, release='test')
        assert set(session.scalars(select(User.id).where(User.organization_id == org))) == before_users

        bootstrap.configure_owners(session, org, verified_unbound, apply=True, release='test')
        created_identity = identity_for(session, unbound_person)
        assert created_identity is not None
        created_access = session.get(ReviewAdminAccess, created_identity.user_id)
        assert created_access is not None and created_access.can_grant_super_admin is True
        session.rollback()


def test_runtime_approved_owners_reconciles_from_cache_and_oauth_safely(monkeypatch):
    with SessionLocal() as session:
        org = uuid.uuid4()
        monkeypatch.setattr(approved_owners, 'CORPORATE_ORGANIZATION_ID', org)
        session.add(Organization(id=org, name='Runtime owner reconcile test'))
        session.flush()

        settings = SimpleNamespace(
            app_env='production',
            allow_fixture_identity=False,
            feishu_oauth_enabled=True,
            feishu_app_id=approved_owners.CORPORATE_FEISHU_APP_ID,
            feishu_learner_organization_id=org,
            identity_subject_secret='test-subject-secret-32-characters-minimum',
            reviewer_excluded_user_ids=(),
            app_release='release-test',
        )

        # Preserve pre-existing third owner (e.g. 刘默文) untouched while promoting 李忠旭.
        liu_id = uuid.uuid4()
        zhongxu_id = uuid.uuid4()
        lixinbo_id = uuid.uuid4()
        for uid, name in [(liu_id, '刘默文'), (zhongxu_id, '李忠旭'), (lixinbo_id, '李鑫波')]:
            session.add(User(id=uid, organization_id=org, display_name=name, status=UserStatus.ACTIVE))
        session.flush()
        session.add(ReviewAdminAccess(
            user_id=liu_id, organization_id=org, access_role='super_admin',
            can_grant_super_admin=True, level='高级', domain='产品开发', granted_by=liu_id, revision=1,
        ))
        session.add(ReviewAdminAccess(
            user_id=lixinbo_id, organization_id=org, access_role='super_admin',
            can_grant_super_admin=True, level='高级', domain='产品开发', granted_by=lixinbo_id, revision=1,
        ))
        session.add(ReviewAdminAccess(
            user_id=zhongxu_id, organization_id=org, access_role='super_admin',
            can_grant_super_admin=False, level='高级', domain='产品开发', granted_by=lixinbo_id, revision=1,
        ))

        open_lixinbo = 'ou_' + ('1' * 24) + 'e10822a0'
        open_zhongxu = 'ou_' + ('2' * 24) + '0aded7c0'
        for uid, oid in [(lixinbo_id, open_lixinbo), (zhongxu_id, open_zhongxu)]:
            session.add(ExternalIdentity(
                id=uuid.uuid4(), organization_id=org, user_id=uid,
                provider='FEISHU',
                subject=approved_owners._feishu_subject(settings, oid),
                revision=1,
            ))
        session.add(DirectoryMember(
            organization_id=org, app_id=settings.feishu_app_id, open_id=open_lixinbo,
            search_name='李鑫波', profile={'name': '李鑫波', 'employee_no': 'MCE00002305'},
        ))
        session.add(DirectoryMember(
            organization_id=org, app_id=settings.feishu_app_id, open_id=open_zhongxu,
            search_name='李忠旭', profile={'name': '李忠旭', 'employee_no': 'MCE00001352'},
        ))
        session.flush()

        # Non-matching app_id or fixture mode never grants authority.
        wrong_app = SimpleNamespace(**{**settings.__dict__, 'feishu_app_id': 'cli_other'})
        assert approved_owners.reconcile_approved_owners_from_cache(wrong_app, session=session) == 0
        assert session.get(ReviewAdminAccess, zhongxu_id).can_grant_super_admin is False

        # Reconcile upgrades 李忠旭 to can_grant_super_admin=True and adds Role.REVIEWER, preserving 刘默文.
        assert approved_owners.reconcile_approved_owners_from_cache(settings, session=session) == 1
        session.flush()
        row = session.get(ReviewAdminAccess, zhongxu_id)
        assert row.access_role == 'super_admin' and row.can_grant_super_admin is True and row.revision == 2
        assert session.get(ReviewAdminAccess, liu_id).can_grant_super_admin is True
        roles = set(session.scalars(select(RoleAssignment.role).where(RoleAssignment.user_id == zhongxu_id)))
        assert Role.REVIEWER in roles

        # Second run is a pure no-op with zero extra audit entries.
        audit_count = session.scalar(select(func.count()).select_from(AuditEntry).where(AuditEntry.organization_id == org))
        assert approved_owners.reconcile_approved_owners_from_cache(settings, session=session) == 0
        assert session.scalar(select(func.count()).select_from(AuditEntry).where(AuditEntry.organization_id == org)) == audit_count

        # OAuth fallback never grants authority to a spoofed display name with wrong open_id suffix.
        spoof_open_id = 'ou_' + ('9' * 24) + 'deadbeef'
        assert approved_owners.ensure_approved_owner_on_oauth(
            session, settings, None, open_id=spoof_open_id, name='李忠旭', request_id='req-spoof'
        ) is None
        session.rollback()
