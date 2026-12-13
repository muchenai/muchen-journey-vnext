"""Authenticated staff capability, roster matching and growth-account invariants."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from starlette.requests import Request

from journey_api.auth import Actor
from journey_api.course_workspace_models import CourseStudyAward, WorkspaceCourse
from journey_api.db import SessionLocal
from journey_api.errors import ApiError
from journey_api.management_access import course_scope
from journey_api.management_access_routes import (
    Grant, MatchNames, SetIssuers, change_experience,
    configure_issuers, match_directory, read_experience, read_issuer_settings,
)
from journey_api.management_access_models import CourseManagementSettings, ExperienceRosterSnapshot
from journey_api.models import CompletionCode, ExternalIdentity, Organization, Role, RoleAssignment, User, UserStatus
from journey_api.novice_economy import growth_history, wallet
from journey_api.review_admin_models import ReviewAdminAccess


def request():
    req = Request({"type": "http", "headers": []})
    req.state.request_id = str(uuid4())
    return req


def person(org, name, staff=None):
    role = Role.REVIEWER if staff else Role.LEARNER
    user_id = uuid4()
    with SessionLocal.begin() as session:
        session.add(User(id=user_id, organization_id=org, display_name=name))
        session.flush()
        session.add(RoleAssignment(id=uuid4(), organization_id=org, user_id=user_id, role=role))
        if staff:
            session.add(ExternalIdentity(id=uuid4(), organization_id=org, user_id=user_id,
                                         provider="FEISHU", subject=uuid4().hex))
            session.add(ReviewAdminAccess(user_id=user_id, organization_id=org, access_role=staff,
                                          granted_by=user_id, can_grant_super_admin=(staff == "super_admin")))
    return Actor(user_id, org, frozenset({role}), name, entry_role=role)


@pytest.fixture
def accounts():
    org = uuid4()
    with SessionLocal.begin() as session:
        session.add(Organization(id=org, name="管理权限隔离组织"))
    return (person(org, "课程负责人", "super_admin"), person(org, "发放人一", "admin"),
            person(org, "发放人二", "admin"), person(org, "测试学员"))


def change(actor, command):
    with SessionLocal() as session:
        handler = configure_issuers if isinstance(command, SetIssuers) else change_experience
        return handler(command, request(), actor, session)["data"]


def configure(owner, a, b):
    return change(owner, SetIssuers(action="configure", issuers=[a.id, b.id], revision=0))


def lookup(actor, names):
    with SessionLocal() as session:
        return match_directory(MatchNames(names=names), request(), actor, session)["data"]


def test_course_and_issuer_rights_are_independent_of_retired_assignments(accounts):
    owner, issuer, other, learner = accounts
    with pytest.raises(ApiError) as denied:
        configure(issuer, issuer, other)
    assert denied.value.status_code == 403
    with pytest.raises(ApiError):
        configure(owner, issuer, issuer)
    configure(owner, issuer, other)
    with pytest.raises(ApiError) as stale:
        configure(owner, issuer, other)
    assert stale.value.status_code == 409
    with SessionLocal.begin() as session:
        state = session.get(CourseManagementSettings, owner.organization_id)
        state.assignments = {"ownerId": str(issuer.id), "adminIds": [str(learner.id)], "reviewers": []}
    with SessionLocal() as session:
        assert course_scope(session, owner)["isSuperAdmin"]
        assert not course_scope(session, issuer)["isSuperAdmin"]
        assert read_experience(request(), issuer, session)["data"]["canGrant"]
        with pytest.raises(ApiError):
            course_scope(session, learner)
        with pytest.raises(ApiError):
            read_issuer_settings(request(), issuer, session)


def test_racing_same_batch_posts_credit_once_and_visible_in_history(accounts):
    owner, issuer, other, learner = accounts
    configure(owner, issuer, other)
    command = Grant(action="grant", mode="single", batch="入职培训", reason="现场课程通过",
                    rows=[{"learnerId": learner.id, "points": 6}])
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda actor: change(actor, command), (issuer, other)))
    assert sorted(row["added"] for row in results) == [0, 1]
    conflict = command.model_copy(update={"reason": "不同的事由"})
    with pytest.raises(ApiError) as stale:
        change(issuer, conflict)
    assert stale.value.status_code == 409
    with SessionLocal.begin() as session:
        course = WorkspaceCourse(scope="academy", author_id=owner.id, organization_id=owner.organization_id, draft={})
        session.add(course)
        session.flush()
        session.add(CourseStudyAward(scope="academy", course_id=course.id, user_id=learner.id, title="完成第 1 章",
                                    organization_id=owner.organization_id, award_key="chapter:1", xp=10))
    with SessionLocal() as session:
        assert wallet(session, learner)["availableXp"] == 70
        history = growth_history(session, learner)
        assert {(row["kind"], row["xp"]) for row in history["items"]} == {("offline_grant", 60), ("course_reward", 10)}
        assert history["total"] == 2 and growth_history(session, owner)["total"] == 0
        assert len(read_experience(request(), issuer, session)["data"]["grants"]) == 1
        assert len(read_experience(request(), owner, session)["data"]["grants"]) == 1

    # Standard super admin (can_grant_super_admin=False) outside configured slots still cannot issue.
    ordinary_super = person(owner.organization_id, "普通超管", "super_admin")
    with SessionLocal.begin() as session:
        session.get(ReviewAdminAccess, ordinary_super.id).can_grant_super_admin = False
    with SessionLocal() as session:
        with pytest.raises(ApiError) as denied:
            read_experience(request(), ordinary_super, session)
        assert denied.value.status_code == 403


def test_roster_requires_matching_snapshot_and_active_authorized_issuer(accounts):
    owner, issuer, other, learner = accounts
    configure(owner, issuer, other)
    name = learner.display_name
    snapshot = lookup(issuer, [name])
    assert snapshot["matches"][0]["candidates"][0]["id"] == str(learner.id)
    command = Grant(action="grant", mode="list", batch="名单导入", reason="核对后发放",
                    snapshotId=snapshot["snapshotId"], rows=[{"learnerId": learner.id, "name": name, "points": 2}])
    with pytest.raises(ApiError) as foreign:
        change(other, command)
    assert foreign.value.status_code == 409
    assert change(issuer, command) == {"added": 1, "skipped": 0}
    with SessionLocal.begin() as session:
        session.get(ExperienceRosterSnapshot, command.snapshotId).expires_at = datetime.now(UTC) - timedelta(minutes=1)
    with pytest.raises(ApiError):
        change(issuer, command)
    person(owner.organization_id, name)
    same_name = lookup(issuer, [name])["matches"][0]["candidates"]
    assert len(same_name) == 2 and all(row["indistinguishable"] for row in same_name)
    with SessionLocal.begin() as session:
        session.get(ReviewAdminAccess, issuer.id).revoked_at = datetime.now(UTC)
    with pytest.raises(ApiError) as revoked:
        lookup(issuer, [name])
    assert revoked.value.status_code == 403


def test_grants_follow_graduation_code_account_and_replay_consistently(accounts):
    owner, issuer, other, corporate = accounts
    configure(owner, issuer, other)
    retired = person(owner.organization_id, "已迁移的临时学员")
    command = Grant(action="grant", mode="single", batch="迁移前", reason="线下学习",
                    rows=[{"learnerId": corporate.id, "xp": 11}])
    assert change(issuer, command)["added"] == 1
    now = datetime.now(UTC)
    with SessionLocal.begin() as session:
        session.get(User, retired.id).status = UserStatus.DISABLED
        session.add(CompletionCode(id=uuid4(), organization_id=retired.organization_id, user_id=retired.id,
                                   code_hash=uuid4().hex, code_ciphertext="test", code_hint="test",
                                   expires_at=now + timedelta(days=1), used_at=now, migrated_to_user_id=corporate.id))
    assert change(issuer, command)["skipped"] == 1
    assert change(issuer, command.model_copy(update={"batch":"迁移后"}))["added"] == 1
    with SessionLocal() as session:
        assert wallet(session, retired)["xp"] == 22
        assert growth_history(session, retired)["total"] == 2

def test_only_protected_admin_configures_and_invalid_selection_does_not_replace_existing(accounts):
    owner, issuer, other, learner = accounts
    configure(owner, issuer, other)
    with SessionLocal.begin() as session:
        ordinary_super = session.get(ReviewAdminAccess, issuer.id)
        ordinary_super.access_role = "super_admin"
        state = session.get(CourseManagementSettings, owner.organization_id)
        state.assignments = {"ownerId": str(issuer.id), "adminIds": [], "reviewers": []}
    # A previous course owner who is also a standard super admin cannot configure issuers.
    with SessionLocal() as session:
        with pytest.raises(ApiError) as denied:
            read_issuer_settings(request(), issuer, session)
        assert denied.value.status_code == 403
    invalid = SetIssuers(action="configure", issuers=[learner.id, other.id], revision=1)
    with pytest.raises(ApiError) as blocked:
        change(owner, invalid)
    assert blocked.value.message == f"「{learner.display_name}」尚未开通管理系统访问权限。请先在「成员认证」中为其开通权限"
    with SessionLocal() as session:
        saved = read_issuer_settings(request(), owner, session)["data"]
        assert saved["issuers"] == [str(issuer.id),str(other.id)] and saved["revision"] == 1
        assert all(person["hasManagementAccess"] for person in saved["selected"])
        granted = change(owner, SetIssuers(action="configure", issuers=[owner.id,other.id], revision=1))
        assert granted["configured"]
        with pytest.raises(ApiError) as replaced:
            read_experience(request(), issuer, session)
        assert replaced.value.status_code == 403
    with pytest.raises(ApiError) as replaced:
        change(issuer, Grant(action="grant",mode="single",batch="旧页面",reason="旧请求",
            rows=[{"learnerId":learner.id,"xp":10}]))
    assert replaced.value.status_code == 403
    with pytest.raises(ApiError) as replaced:
        lookup(issuer, [learner.display_name])
    assert replaced.value.status_code == 403


@pytest.mark.parametrize("reason", ["role", "excluded", "revoked", "identity", "disabled", "foreign"])
def test_cannot_assign_someone_without_review_login(accounts, reason, monkeypatch):
    from sqlalchemy import select
    from journey_api.config import get_settings
    owner, issuer, other, _ = accounts
    with SessionLocal.begin() as session:
        if reason == "role":
            role = session.scalar(select(RoleAssignment).where(RoleAssignment.user_id == issuer.id))
            role.role = Role.OPERATOR
        if reason == "excluded":
            monkeypatch.setattr(get_settings(), "reviewer_excluded_user_ids", [issuer.id])
        if reason == "revoked":
            session.get(ReviewAdminAccess,issuer.id).revoked_at = datetime.now(UTC)
        if reason == "identity":
            session.scalar(select(ExternalIdentity).where(ExternalIdentity.user_id == issuer.id)).revoked_at = datetime.now(UTC)
        if reason == "disabled":
            session.get(User, issuer.id).status = UserStatus.DISABLED
        if reason == "foreign":
            foreign = uuid4()
            session.add(Organization(id=foreign,name="其他组织"))
    if reason == "foreign":
        issuer = person(foreign, "其他管理员", "admin")
    with pytest.raises(ApiError) as blocked:
        configure(owner, issuer, other)
    assert blocked.value.status_code == 422


def test_feishu_directory_selection_sync_employee_no_batch_and_cloud_doc_parsing(accounts, monkeypatch):
    from journey_api.config import get_settings
    from journey_api.directory_cache_models import DirectoryMember, DirectorySync
    from journey_api.feishu_roster_import import parse_feishu_cloud_url, read_feishu_cloud_roster
    from journey_api.review_admin_routes import directory_subject

    owner, issuer, other, _ = accounts
    configure(owner, issuer, other)
    settings = get_settings()
    monkeypatch.setattr(settings, "feishu_app_id", "cli_test_xp_app")
    monkeypatch.setattr(settings, "feishu_learner_organization_id", owner.organization_id)

    now = datetime.now(UTC)
    with SessionLocal.begin() as session:
        session.add(DirectorySync(
            organization_id=owner.organization_id,
            app_id="cli_test_xp_app",
            last_attempt=now,
            last_success=now,
            finished_at=now,
            member_count=2,
            department_tree=[],
        ))
        session.add_all([
            DirectoryMember(
                organization_id=owner.organization_id,
                app_id="cli_test_xp_app",
                open_id="ou_new_colleague_1",
                search_name="张三",
                profile={
                    "open_id": "ou_new_colleague_1",
                    "name": "张三",
                    "employee_no": "MCE00008001",
                    "departments": ["产品部"],
                    "department_paths": ["平台中心 / 产品部"],
                },
            ),
            DirectoryMember(
                organization_id=owner.organization_id,
                app_id="cli_test_xp_app",
                open_id="ou_new_colleague_2",
                search_name="张三",
                profile={
                    "open_id": "ou_new_colleague_2",
                    "name": "张三",
                    "employee_no": "MCE00008002",
                    "departments": ["研发部"],
                    "department_paths": ["平台中心 / 研发部"],
                },
            ),
        ])

    # 1. Unbound Feishu directory members appear in read_experience and can receive single grants directly.
    with SessionLocal() as session:
        data = read_experience(request(), issuer, session)["data"]
        emp_nos = {p["employeeNo"] for p in data["learners"] if p.get("employeeNo")}
        assert {"MCE00008001", "MCE00008002"} <= emp_nos

    single_cmd = Grant(
        action="grant",
        mode="single",
        batch="飞书直选批次",
        reason="通讯录选人发放",
        rows=[{"openId": "ou_new_colleague_1", "points": 3}],
    )
    assert change(issuer, single_cmd) == {"added": 1, "skipped": 0}

    # Verify auto-provisioned user received the 30 XP and updates name when Feishu directory updates.
    subj1 = directory_subject("ou_new_colleague_1")
    with SessionLocal.begin() as session:
        from sqlalchemy import select
        ident = session.scalar(select(ExternalIdentity).where(
            ExternalIdentity.organization_id == owner.organization_id,
            ExternalIdentity.subject == subj1,
        ))
        assert ident is not None
        provisioned = Actor(ident.user_id, owner.organization_id, frozenset({Role.LEARNER}), "张三")
        assert wallet(session, provisioned)["availableXp"] == 30
        # Update directory member name -> next grant syncs User.display_name
        dm = session.get(DirectoryMember, (owner.organization_id, "cli_test_xp_app", "ou_new_colleague_1"))
        dm.profile = {**dm.profile, "name": "张三（更名）"}

    change(issuer, single_cmd.model_copy(update={"batch": "更名同步批次"}))
    with SessionLocal() as session:
        assert session.get(User, provisioned.id).display_name == "张三（更名）"

    # 2. Batch validation by employeeNo distinguishes same-named people and flags non-existent employeeNo.
    with SessionLocal() as session:
        snap = match_directory(
            MatchNames(employeeNos=["MCE00008001", "MCE00008002", "MCE99999999"]),
            request(),
            issuer,
            session,
        )["data"]
    by_emp = {m["employeeNo"]: m["candidates"] for m in snap["employeeMatches"]}
    assert len(by_emp["MCE00008001"]) == 1 and len(by_emp["MCE00008002"]) == 1
    assert by_emp["MCE99999999"] == []

    # Attempting to credit a non-existent employeeNo fails closed (does not enter ledger).
    with pytest.raises(ApiError) as bad_emp:
        change(issuer, Grant(
            action="grant",
            mode="list",
            batch="工号批量批次",
            reason="按工号核对",
            snapshotId=snap["snapshotId"],
            rows=[{"employeeNo": "MCE99999999", "points": 2}],
        ))
    assert bad_emp.value.status_code == 409

    # Crediting the valid employeeNos succeeds cleanly even for two same-named colleagues.
    batch_res = change(issuer, Grant(
        action="grant",
        mode="list",
        batch="工号批量批次",
        reason="按工号核对",
        snapshotId=snap["snapshotId"],
        rows=[
            {"employeeNo": "MCE00008001", "openId": "ou_new_colleague_1", "points": 2},
            {"employeeNo": "MCE00008002", "openId": "ou_new_colleague_2", "points": 4},
        ],
    ))
    assert batch_res == {"added": 2, "skipped": 0}

    # 3. Feishu Cloud Document parser supports Sheets, Base, Docx Table, and Wiki, and blocks non-Feishu hosts.
    with pytest.raises(ApiError) as ssrf:
        parse_feishu_cloud_url("https://evil.example.com/sheets/shtcn1234567890")
    assert ssrf.value.status_code == 422

    class FakeFeishuCloudClient:
        def app_data(self, path, params=None):
            if path == "/wiki/v2/spaces/get_node":
                return {"node": {"obj_type": "sheet", "obj_token": "shtcnWikiTarget01"}}
            if path == "/sheets/v3/spreadsheets/shtcnWikiTarget01":
                return {"spreadsheet": {"title": "线下培训名单"}}
            if path == "/sheets/v3/spreadsheets/shtcnWikiTarget01/sheets/query":
                return {"sheets": [{"sheet_id": "s1", "title": "第一批", "index": 0, "hidden": False}]}
            if path == "/sheets/v2/spreadsheets/shtcnWikiTarget01/values/s1":
                return {"valueRange": {"values": [
                    ["工号", "姓名", "线下积分"],
                    ["MCE00008001", "张三", 5],
                ]}}
            raise AssertionError(f"Unexpected path: {path}")

    cloud = read_feishu_cloud_roster("https://muchen.feishu.cn/wiki/wikcnTestNode1234", client=FakeFeishuCloudClient())
    assert cloud["kind"] == "sheets"
    assert cloud["rows"] == [["工号", "姓名", "线下积分"], ["MCE00008001", "张三", "5"]]


def test_two_protected_super_admins_issue_by_default_plus_two_configured_issuers(accounts):
    owner_one, issuer_one, issuer_two, learner = accounts
    owner_two = person(owner_one.organization_id, "第二最高权限超管", "super_admin")
    unconfigured_admin = person(owner_one.organization_id, "未配置普通管理员", "admin")

    # Even before any CourseManagementSettings slots are configured, both highest-authority super admins can issue.
    for idx, actor in enumerate((owner_one, owner_two), 1):
        res = change(actor, Grant(
            action="grant",
            mode="single",
            batch=f"超超管默认发放-{idx}",
            reason="默认具备发放权限",
            rows=[{"learnerId": learner.id, "points": 1}],
        ))
        assert res == {"added": 1, "skipped": 0}

    # Configure two additional distinct administrators into the two configurable slots -> all 4 can issue!
    configure(owner_two, issuer_one, issuer_two)
    with SessionLocal() as session:
        info = read_issuer_settings(request(), owner_one, session)["data"]
        assert {item["id"] for item in info["defaultIssuers"]} == {str(owner_one.id), str(owner_two.id)}
        assert info["issuers"] == [str(issuer_one.id), str(issuer_two.id)]

    for idx, actor in enumerate((owner_one, owner_two, issuer_one, issuer_two), 1):
        res = change(actor, Grant(
            action="grant",
            mode="single",
            batch=f"四人并行发放-{idx}",
            reason="超超管+配置发放管理员",
            rows=[{"learnerId": learner.id, "points": 2}],
        ))
        assert res == {"added": 1, "skipped": 0}

    with SessionLocal() as session:
        assert wallet(session, learner)["availableXp"] == 100
        with pytest.raises(ApiError) as denied:
            read_experience(request(), unconfigured_admin, session)
        assert denied.value.status_code == 403


def test_experience_grants_deliver_learner_notifications_with_read_and_migration_continuity(accounts):
    from journey_api.account_reset_progress import apply_progress_reset, progress_plan
    from journey_api.learner_notification_routes import list_notifications, read_all, read_one
    from journey_api.management_access_models import OfflineExperienceGrant

    owner, issuer, other, corporate = accounts
    configure(owner, issuer, other)
    colleague = person(owner.organization_id, "同批次同事")

    # Historical grants without `notified: True` never spam learners retroactively.
    with SessionLocal.begin() as session:
        session.add(OfflineExperienceGrant(
            organization_id=owner.organization_id,
            user_id=corporate.id,
            issuer_id=issuer.id,
            xp=40,
            points=4,
            batch="历史存量批次",
            reason="历史线下积分",
            content={"name": corporate.display_name, "employeeNo": "", "department": "", "by": issuer.display_name},
        ))

    with SessionLocal() as session:
        assert list_notifications(request(), limit=30, actor=corporate, session=session)["data"] == {
            "items": [], "unreadCount": 0, "nextCursor": None,
        }

    # Single grant immediately delivers an unread EXPERIENCE notification to the recipient.
    assert change(issuer, Grant(
        action="grant",
        mode="single",
        batch="12 月新员工集训",
        reason="完成线下实操考核",
        rows=[{"learnerId": corporate.id, "points": 5}],
    )) == {"added": 1, "skipped": 0}

    # Batch roster grant delivers notifications to each newly credited learner without duplicating skipped ones.
    snap = lookup(issuer, [corporate.display_name, colleague.display_name])
    assert change(issuer, Grant(
        action="grant",
        mode="list",
        batch="12 月团建共创",
        reason="小组路演优胜奖励",
        snapshotId=snap["snapshotId"],
        rows=[
            {"learnerId": corporate.id, "name": corporate.display_name, "points": 3},
            {"learnerId": colleague.id, "name": colleague.display_name, "points": 2},
        ],
    )) == {"added": 2, "skipped": 0}

    with SessionLocal() as session:
        admin_grants = read_experience(request(), issuer, session)["data"]["grants"]
        assert all("notified" not in g and "notificationReadAt" not in g for g in admin_grants)

        inbox = list_notifications(request(), limit=30, actor=corporate, session=session)["data"]
        assert inbox["unreadCount"] == 2 and len(inbox["items"]) == 2
        latest, first = inbox["items"]
        assert latest["source"] == "EXPERIENCE" and latest["eventType"] == "XP_CREDITED"
        assert latest["batch"] == "12 月团建共创" and latest["taskTitle"] == "小组路演优胜奖励"
        assert latest["awardedXp"] == 30 and latest["points"] == 3
        assert latest["issuerName"] == issuer.display_name and latest["readAt"] is None
        assert first["batch"] == "12 月新员工集训" and first["awardedXp"] == 50

        colleague_inbox = list_notifications(request(), limit=30, actor=colleague, session=session)["data"]
        assert colleague_inbox["unreadCount"] == 1 and colleague_inbox["items"][0]["awardedXp"] == 20

        # Cross-learner isolation holds for cursor and mark-read.
        with pytest.raises(ApiError) as foreign_read:
            read_one(UUID(latest["id"]), request(), actor=colleague, session=session)
        assert foreign_read.value.status_code == 404

    # Phone-to-Feishu graduation code migration retains unread pre-migration Feishu XP notifications and can mark them read.
    retired = person(owner.organization_id, "毕业码迁移学员")
    now = datetime.now(UTC)
    with SessionLocal.begin() as session:
        session.get(User, retired.id).status = UserStatus.DISABLED
        session.add(CompletionCode(
            id=uuid4(),
            organization_id=retired.organization_id,
            user_id=retired.id,
            code_hash=uuid4().hex,
            code_ciphertext="test",
            code_hint="test",
            expires_at=now + timedelta(days=1),
            used_at=now,
            migrated_to_user_id=corporate.id,
        ))

    with SessionLocal() as session:
        migrated_inbox = list_notifications(request(), limit=30, actor=retired, session=session)["data"]
        assert migrated_inbox["unreadCount"] == 2
        read_one(UUID(first["id"]), request(), actor=retired, session=session)
        after_one = list_notifications(request(), limit=30, actor=retired, session=session)["data"]
        assert after_one["unreadCount"] == 1 and after_one["items"][0]["id"] == latest["id"]

    # Replaying an already-granted single batch never re-opens an already-read notification.
    assert change(issuer, Grant(
        action="grant",
        mode="single",
        batch="12 月新员工集训",
        reason="完成线下实操考核",
        rows=[{"learnerId": corporate.id, "points": 5}],
    )) == {"added": 0, "skipped": 1}

    with SessionLocal() as session:
        still_one = list_notifications(request(), limit=30, actor=retired, session=session)["data"]
        assert still_one["unreadCount"] == 1 and still_one["items"][0]["id"] == latest["id"]
        read_all(request(), actor=colleague, session=session)
        assert list_notifications(request(), limit=30, actor=colleague, session=session)["data"]["unreadCount"] == 0

    # Resetting rewards clears unread XP notifications from the active learning round.
    with SessionLocal.begin() as session:
        plan = progress_plan(session, owner.organization_id, corporate.id, lock=True)
        new_owner_id = apply_progress_reset(session, owner.organization_id, corporate.id, plan, ["rewards"])
    reset_actor = Actor(new_owner_id, owner.organization_id, frozenset({Role.LEARNER}), corporate.display_name, entry_role=Role.LEARNER)
    with SessionLocal() as session:
        assert list_notifications(request(), limit=30, actor=reset_actor, session=session)["data"] == {
            "items": [], "unreadCount": 0, "nextCursor": None,
        }



