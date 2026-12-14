import uuid

import pytest
from sqlalchemy import func, select

from journey_api.config import get_settings
from journey_api.db import SessionLocal
from journey_api.fixtures import ORGANIZATION_ID
from journey_api.identity import credential_hash
from journey_api.learner_phone import remember_verified_phone
from journey_api.models import Assignment, AssignmentStatus, AuditEntry, ExternalIdentity, Organization, Role, RoleAssignment, User
from test_learner_feishu_login import learner_provider, login
from test_phone_password_flow import migrate, password_provider, register
from test_review_admin_access import admin_setup, grant, login_admin
from test_wp09_feishu_identity import assert_ok, client_for, oauth_provider


ACCOUNTS = "/api/v1/review-admin/account-reset/accounts"


def add_learner(session, org_id, name, provider):
    user = User(id=uuid.uuid4(), organization_id=org_id, display_name=name)
    session.add(user)
    session.flush()
    session.add(RoleAssignment(id=uuid.uuid4(), organization_id=org_id, user_id=user.id, role=Role.LEARNER))
    identity = ExternalIdentity(id=uuid.uuid4(), organization_id=org_id, user_id=user.id,
                                provider=provider, subject=uuid.uuid4().hex)
    session.add(identity)
    return user.id, identity


def test_account_search_and_confirmation_are_scoped_to_login_and_organization(admin_setup):
    super_client, headers, directory, provider, _ = admin_setup
    member = grant(admin_setup)
    member_id = uuid.UUID(member["id"])
    name = "重置测试" + uuid.uuid4().hex[:8]
    with SessionLocal.begin() as session:
        session.get(User, member_id).display_name = name
        session.add(RoleAssignment(id=uuid.uuid4(), organization_id=ORGANIZATION_ID,
                                   user_id=member_id, role=Role.LEARNER))
        other, phone = add_learner(session, ORGANIZATION_ID, name, "PHONE_PASSWORD")
        number = "139" + str(uuid.uuid4().int % 10**8).zfill(8)
        phone.subject = credential_hash(get_settings().identity_subject_secret, "phone-subject", number)
        remember_verified_phone(phone, number)
        foreign_org = uuid.uuid4()
        session.add(Organization(id=foreign_org, name="测试其他组织"))
        session.flush()
        foreign, _ = add_learner(session, foreign_org, name, "FEISHU")
    ordinary, login = login_admin(provider, directory.people[0]["open_id"])
    staff = {"X-CSRF-Token": assert_ok(login)["csrf_token"], "Idempotency-Key": str(uuid.uuid4())}
    result = assert_ok(super_client.get(ACCOUNTS, params={"q": name}))
    assert not result["hasMore"]
    people = {row["id"]: row for row in result["items"]}
    assert set(people) == {str(member_id), str(other)}
    assert people[str(other)]["identities"] == [f"手机号 · 尾号 {number[-4:]}"]
    assert "飞书账号" in people[str(member_id)]["identities"]
    assert number not in str(result) and phone.subject not in str(result)
    assert [row["id"] for row in assert_ok(ordinary.get(ACCOUNTS, params={"q": name}))["items"]] == [str(member_id)]
    for client, inaccessible in ((ordinary, other), (super_client, foreign)):
        assert client.get(f"{ACCOUNTS}/{inaccessible}/preview").status_code == 404
    assert client_for("learner-reset").get(ACCOUNTS, params={"q": name}, headers={"X-Fixture-Role":"LEARNER"}).status_code == 403

    preview = assert_ok(super_client.get(f"{ACCOUNTS}/{member_id}/preview"))
    # Even a valid preview for the same target cannot be used by a different operator.
    body = {"confirmedAccountId":str(member_id), "previewToken":preview["previewToken"]}
    assert ordinary.post(f"{ACCOUNTS}/{member_id}/reset", json=body, headers=staff).status_code == 409
    # Selecting another identically named account never consumes this confirmation.
    assert super_client.post(f"{ACCOUNTS}/{other}/reset", json={**body, "confirmedAccountId":str(other)},
                             headers={**headers, "Idempotency-Key":str(uuid.uuid4())}).status_code == 409
    assert ordinary.post(f"{ACCOUNTS}/{other}/reset", json=body, headers=staff).status_code == 404
    phone_preview = assert_ok(super_client.get(f"{ACCOUNTS}/{other}/preview"))
    assert assert_ok(super_client.post(f"{ACCOUNTS}/{other}/reset", json={
        "confirmedAccountId":str(other), "previewToken":phone_preview["previewToken"],
    }, headers={**headers, "Idempotency-Key":str(uuid.uuid4())}))["accountId"] == str(other)
    with SessionLocal() as session:
        binding = session.get(ExternalIdentity, phone.id)
        assert binding.user_id == other and binding.revoked_at is None and binding.subject == phone.subject

    own = assert_ok(ordinary.get(f"{ACCOUNTS}/{member_id}/preview"))
    body["previewToken"] = own["previewToken"]
    assert ordinary.post(f"{ACCOUNTS}/{member_id}/reset", json=body,
                         headers={"Idempotency-Key":str(uuid.uuid4())}).status_code == 403
    result = assert_ok(ordinary.post(f"{ACCOUNTS}/{member_id}/reset", json=body, headers=staff))
    assert result["reset"] and result["sections"] == own["sections"]
    replay = assert_ok(ordinary.post(f"{ACCOUNTS}/{member_id}/reset", json=body, headers=staff))
    assert replay["idempotency_replay"]
    stale = ordinary.post(f"{ACCOUNTS}/{member_id}/reset", json=body,
                          headers={**staff, "Idempotency-Key":str(uuid.uuid4())})
    assert stale.status_code == 409
    with SessionLocal() as session:
        assert session.scalar(select(func.count()).select_from(AuditEntry).where(
            AuditEntry.action == "review_admin.account_reset", AuditEntry.actor_id == member_id,
            AuditEntry.resource_id == member_id,
        )) == 1


@pytest.mark.parametrize("reset_phone,reset_company", [(True, False), (True, True), (False, False)])
def test_phone_graduation_then_corporate_reset_uses_current_learning_record(
        password_provider, admin_setup, reset_phone, reset_company, graduation_clock):
    admin, headers, *_ = admin_setup
    phone, _ = register("phone-learning-reset")
    phone_id = assert_ok(phone.get("/api/v1/session"))["user_id"]
    company, response = login(password_provider, "feishu-learning-reset" + uuid.uuid4().hex, "ou_" + uuid.uuid4().hex)
    assert_ok(response)
    company_id = assert_ok(company.get("/api/v1/session"))["user_id"]

    def reset(user_id):
        preview = assert_ok(admin.get(f"{ACCOUNTS}/{user_id}/preview"))
        return assert_ok(admin.post(f"{ACCOUNTS}/{user_id}/reset",
            headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
            json={"confirmedAccountId": user_id, "previewToken": preview["previewToken"]}))

    def tasks(client):
        view = assert_ok(client.get("/api/v1/me/current-action"))
        return {uuid.UUID(item["assignment_id"]) for item in view["journey"]["nodes"]}

    def graduate():
        # As in the existing graduation suite, only synthetic test assignments
        # are advanced; code issuance, reset, migration and login are real routes.
        ids = tasks(phone)
        with SessionLocal.begin() as session:
            for assignment in session.scalars(select(Assignment).where(Assignment.id.in_(ids))):
                assignment.status = AssignmentStatus.COMPLETED
        return assert_ok(phone.get("/api/v1/me/completion-code"))["code"]

    old_tasks = tasks(phone)
    initial_code = graduate()
    assert initial_code
    if reset_phone:
        reset(phone_id)
        assert tasks(phone).isdisjoint(old_tasks)
        assert assert_ok(phone.get("/api/v1/me/completion-code"))["status"] == "LOCKED"
        assert migrate(company, initial_code).status_code == 409
        active_code = graduate()
        assert active_code and active_code != initial_code
    else:
        active_code = initial_code
    if reset_company:
        reset(company_id)
    active_tasks = tasks(phone)
    assert assert_ok(migrate(company, active_code))["status"] == "MIGRATED"
    assert tasks(company) == active_tasks
    assert phone.get("/api/v1/session").status_code == 401

    reset(company_id)
    assert assert_ok(company.get("/api/v1/session"))["user_id"] == company_id
    assert tasks(company).isdisjoint(active_tasks | old_tasks)
    assert company.get(f"/api/v1/me/assignments/{next(iter(active_tasks))}").status_code == 404


def test_account_reset_route_validates_and_applies_selective_sections(admin_setup):
    from journey_api.fixtures import REVIEWER_ID
    from journey_api.management_access_models import OfflineExperienceGrant

    super_client, headers, *_ = admin_setup
    name = "分项重置" + uuid.uuid4().hex[:8]
    with SessionLocal.begin() as session:
        learner_id, _ = add_learner(session, ORGANIZATION_ID, name, "FEISHU")
        session.add(OfflineExperienceGrant(
            organization_id=ORGANIZATION_ID,
            user_id=learner_id,
            issuer_id=REVIEWER_ID,
            batch="api-selective-" + uuid.uuid4().hex[:8],
            reason="retain",
            xp=100,
            content={},
        ))

    preview = assert_ok(super_client.get(f"{ACCOUNTS}/{learner_id}/preview"))
    for invalid_sections in ([], ["invalid_section"], ["novice", "novice"]):
        bad = super_client.post(
            f"{ACCOUNTS}/{learner_id}/reset",
            headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
            json={
                "confirmedAccountId": str(learner_id),
                "previewToken": preview["previewToken"],
                "sections": invalid_sections,
            },
        )
        assert bad.status_code == 422

    res = assert_ok(super_client.post(
        f"{ACCOUNTS}/{learner_id}/reset",
        headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
        json={
            "confirmedAccountId": str(learner_id),
            "previewToken": preview["previewToken"],
            "sections": ["novice", "courses"],
        },
    ))
    assert [item["key"] for item in res["sections"]] == ["novice", "courses"]
    after_preview = assert_ok(super_client.get(f"{ACCOUNTS}/{learner_id}/preview"))
    counts = {item["key"]: item["count"] for item in after_preview["sections"]}
    assert counts["rewards"] == 1

