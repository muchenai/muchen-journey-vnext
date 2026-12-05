"""Read-only production checks, executed inside the candidate API image."""
import time
import sys
from uuid import uuid4


FIELD_TYPES = {"兑换单号": 1, "兑换员工": 11, "消耗经验": 2, "兑换积分": 2,
               "兑换时间": 5, "到账状态": 3, "到账时间": 5, "入账凭证": 1}


def verify_fields(items):
    fields = {item["field_name"]: item for item in items}
    assert len(fields) == len(items) and all(fields.get(name, {}).get("type") == kind
                                            for name, kind in FIELD_TYPES.items()), "MALL_FIELD_TYPES"
    assert fields["兑换单号"].get("is_primary") is True, "MALL_PRIMARY_FIELD"
    assert (fields["兑换员工"].get("property") or {}).get("multiple", False) is False, "MALL_PERSON_FIELD"
    statuses = [item["name"] for item in fields["到账状态"]["property"]["options"]]
    assert sorted(statuses) == sorted(["待入账", "已入账", "入账失败"]), "MALL_STATUS_OPTIONS"


def verify_target(settings, gateway):
    path = f"/bitable/v1/apps/{settings.feishu_mall_base_token}/tables/{settings.feishu_mall_table_id}"
    items, seen, params = [], set(), {"page_size": 100}
    while True:
        page = gateway.app_data(path + "/fields", params)
        items.extend(page["items"])
        if page.get("has_more") is False:
            break
        token = page.get("page_token")
        assert token and token not in seen and len(seen) < 10, "MALL_FIELDS_INCOMPLETE"
        seen.add(token)
        params = {**params, "page_token": token}
    verify_fields(items)
    result = gateway.app_data(path + "/records/search", {"user_id_type": "open_id", "page_size": 1},
                              body={"field_names": list(FIELD_TYPES), "filter": {"conjunction": "and",
                                    "conditions": [{"field_name": "兑换单号", "operator": "is",
                                                    "value": [str(uuid4())]}]}})
    assert (result.get("has_more") is False and result.get("total", 0) == 0
            and (result.get("items") == [] or result.get("items") is None and result.get("total") == 0)), "MALL_RECORD_SEARCH"


def verify_member_mapping(session, settings, subject, login_id):
    from journey_api.feishu_directory import get_directory
    from journey_api.feishu_mall_exchange import resolve_exchange_open_id

    writer_id = resolve_exchange_open_id(session, settings.feishu_learner_organization_id, subject)
    if settings.feishu_mall_app_id == settings.feishu_app_id:
        assert writer_id == login_id and get_directory().get_user(login_id)["open_id"] == login_id, "MALL_SAME_APP_MEMBER"
    else:
        assert writer_id != login_id, "MALL_CROSS_APP_MEMBER"
    return writer_id


def verify_company_member(session, settings, gateway):
    from sqlalchemy import select
    from journey_api.directory_cache_models import DirectoryMember
    from journey_api.errors import ApiError
    from journey_api.identity import credential_hash
    from journey_api.feishu_points_ledger import find_employee_summary
    from journey_api.models import ExternalIdentity, Role, RoleAssignment, User, UserStatus

    org = settings.feishu_learner_organization_id
    subjects = session.scalars(select(ExternalIdentity.subject)
        .join(User, User.id == ExternalIdentity.user_id)
        .join(RoleAssignment, RoleAssignment.user_id == User.id)
        .where(ExternalIdentity.organization_id == org, ExternalIdentity.provider == "FEISHU",
               ExternalIdentity.revoked_at.is_(None), User.status == UserStatus.ACTIVE,
               RoleAssignment.organization_id == org, RoleAssignment.role == Role.LEARNER)
        .order_by(ExternalIdentity.verified_at.desc(), ExternalIdentity.id)).all()
    members = session.scalars(select(DirectoryMember.open_id).where(
        DirectoryMember.organization_id == org, DirectoryMember.app_id == settings.feishu_app_id))
    member_by_subject = {credential_hash(settings.identity_subject_secret, f"external:FEISHU:{settings.feishu_app_id}", value): value
                         for value in members}
    deadline = time.monotonic() + 120
    attempts = 0
    for subject in subjects:
        if subject not in member_by_subject:
            continue
        if time.monotonic() >= deadline or attempts >= 6:
            break
        attempts += 1
        try:
            writer_id = verify_member_mapping(session, settings, subject, member_by_subject[subject])
            find_employee_summary(settings, gateway, writer_id)
            return
        except ApiError as exc:
            if exc.retryable:
                raise
    raise RuntimeError("MALL_COMPANY_MEMBER_MAPPING_UNVERIFIED")


def main():
    from sqlalchemy import text
    from journey_api.config import get_settings
    from journey_api.db import SessionLocal
    from journey_api.feishu_directory import get_mall_gateway
    from journey_api.feishu_points_ledger import verify_ledger_schema
    from journey_api.novice_economy import mall_exchange_mode

    settings = get_settings()
    assert settings.app_env == "production" and not settings.allow_fixture_identity
    assert mall_exchange_mode(settings.feishu_learner_organization_id, settings) == "company"
    assert settings.feishu_mall_app_id
    gateway = get_mall_gateway(settings)
    verify_target(settings, gateway)
    verify_ledger_schema(settings, gateway)
    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        verify_company_member(session, settings, gateway)
    print("MALL_TARGET_AND_COMPANY_MEMBER_VERIFIED")


if __name__ == "__main__":
    from journey_api.errors import ApiError
    try:
        main()
    except (AssertionError, RuntimeError, ApiError) as exc:
        known = {"MALL_FIELD_TYPES", "MALL_PRIMARY_FIELD", "MALL_PERSON_FIELD", "MALL_STATUS_OPTIONS",
                 "MALL_FIELDS_INCOMPLETE", "MALL_RECORD_SEARCH", "MALL_COMPANY_MEMBER_MAPPING_UNVERIFIED",
                 "MALL_SAME_APP_MEMBER", "MALL_CROSS_APP_MEMBER"}
        if isinstance(exc, ApiError):
            code = exc.details.get("provider_code")
            category = f"MALL_PROVIDER_{code}" if type(code) is int else "MALL_PROVIDER_UNAVAILABLE"
        else:
            category = str(exc) if str(exc) in known else "MALL_PREFLIGHT_FAILED"
        print(category)
        sys.exit(1)
