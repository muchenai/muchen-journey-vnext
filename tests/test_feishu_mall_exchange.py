from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib import error, request
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from journey_api import feishu_mall_exchange as exchange
from journey_api.config import Settings
from journey_api.directory_cache_models import DirectoryMember
from journey_api.errors import ApiError
from journey_api.feishu_directory import FeishuDirectory
from journey_api.identity import credential_hash


class Table:
    def __init__(self):
        self.rows = []
        self.creates = []
        self.searches = []
        self.timeout_after_create = False
        self.permit_available = True

    def consume_permit(self):
        available = self.permit_available
        self.permit_available = False
        return available

    def app_data(self, path, params, *, body, retry_transport=True):
        assert params["user_id_type"] == "open_id"
        if path.endswith("/search"):
            self.searches.append(body)
            return {"has_more": False, "total": len(self.rows), "items": deepcopy(self.rows)}
        assert path == "/bitable/v1/apps/testBase/tables/tblTest/records"
        assert retry_transport is False
        self.creates.append((params["client_token"], body))
        self.rows.append({"record_id": "recExample", **deepcopy(body)})
        if self.timeout_after_create:
            raise ApiError(503, "DIRECTORY_UNAVAILABLE", "provider unsynchronized")
        return {"record": deepcopy(self.rows[-1])}


@pytest.fixture
def account(monkeypatch):
    settings = SimpleNamespace(feishu_app_id="testApp", feishu_mall_app_id="", feishu_mall_exchange_enabled=True,
                               feishu_learner_organization_id=uuid4(), identity_subject_secret="test",
                               feishu_mall_base_token="testBase", feishu_mall_table_id="tblTest")
    monkeypatch.setattr(exchange, "get_settings", lambda: settings)
    return settings


@pytest.fixture
def order(monkeypatch, account):
    table = Table()
    monkeypatch.setattr(exchange, "get_mall_gateway", lambda settings: table)
    payload = dict(exchange_id=uuid4(), open_id="ou_test", spent_xp=80, points=8,
                   created_at=datetime(2026, 1, 1, tzinfo=UTC), before_create=table.consume_permit)
    return table, payload


def test_timeout_recovers_same_exchange_without_recreating(order):
    table, payload = order
    table.timeout_after_create = True
    with pytest.raises(ApiError, match="重试"):
        exchange.sync_exchange_record(**payload)
    assert exchange.sync_exchange_record(**payload) == exchange.ExchangeRecord("recExample", "pending", None, None)
    key = str(payload["exchange_id"])
    assert table.creates == [(key, {"fields": {"兑换单号": key, "兑换员工": [{"id": "ou_test"}],
                              "消耗经验": 80, "兑换积分": 8, "兑换时间": 1767225600000, "到账状态": "待入账"}})]
    assert all(s["filter"]["conditions"] == [{"field_name": "兑换单号", "operator": "is", "value": [key]}]
               for s in table.searches)


def test_read_back_confirmed_credit_and_explicit_failure(order):
    table, payload = order
    record_id = exchange.sync_exchange_record(**payload).record_id
    row = table.rows[0]["fields"]
    row.update({"兑换单号": [{"type": "text", "text": str(payload["exchange_id"])}],
                "到账状态": "已入账", "入账凭证": [{"type": "text", "text": "wallet-001"}],
                "到账时间": 1767225660000})
    receipt = exchange.sync_exchange_record(**payload, record_id=record_id)
    assert receipt == exchange.ExchangeRecord(record_id, "credited", "wallet-001", datetime(2026, 1, 1, 0, 1, tzinfo=UTC))
    row.update({"到账状态": "入账失败", "到账时间": None, "入账凭证": ""})
    assert exchange.sync_exchange_record(**payload, record_id=record_id).status == "failed"
    assert len(table.creates) == 1


def test_timeout_with_hidden_record_never_issues_another_create(order):
    table, payload = order
    table.timeout_after_create = True
    with pytest.raises(ApiError):
        exchange.sync_exchange_record(**payload)
    hidden = table.rows.pop()
    for _ in range(3):
        with pytest.raises(ApiError) as exc:
            exchange.sync_exchange_record(**payload)
        assert exc.value.code == "MALL_EXCHANGE_AWAITING_RECORD"
    assert len(table.creates) == 1
    table.rows.append(hidden)
    assert exchange.sync_exchange_record(**payload).status == "pending"


def test_uncertain_write_is_sent_once_at_the_http_transport(monkeypatch, account):
    attempts = []
    def lose_response(self, req, timeout):
        attempts.append(req.get_method())
        raise error.URLError("test timeout")
    monkeypatch.setattr(request.OpenerDirector, "open", lose_response)
    gateway = FeishuDirectory(account)
    monkeypatch.setattr(gateway, "_tenant_token", lambda: "test-token")
    with pytest.raises(ApiError):
        gateway.app_data("/bitable/v1/apps/testBase/tables/tblTest/records", {"client_token": str(uuid4())},
                         body={"fields": {"兑换单号": "test"}}, retry_transport=False)
    assert attempts == ["POST"]


@pytest.mark.parametrize(("code", "expected"), [(1254302, "MALL_EXCHANGE_CREATE_REJECTED"),
                                                (1254066, "MALL_EXCHANGE_CREATE_REJECTED"),
                                                (1255006, "MALL_EXCHANGE_SYNC_UNAVAILABLE"),
                                                (1255040, "MALL_EXCHANGE_SYNC_UNAVAILABLE")])
def test_only_explicit_write_rejection_can_rearm_create_permit(order, monkeypatch, code, expected):
    table, payload = order
    original = table.app_data
    def reject_create(path, params, **kwargs):
        if path.endswith("/search"):
            return original(path, params, **kwargs)
        raise ApiError(503, "DIRECTORY_UNAVAILABLE", "provider error", details={"provider_code": code})
    monkeypatch.setattr(table, "app_data", reject_create)
    with pytest.raises(ApiError) as exc:
        exchange.sync_exchange_record(**payload)
    assert exc.value.code == expected
    assert not table.permit_available


@pytest.mark.parametrize("change", [
    {"兑换员工": [{"id": "ou_other"}]}, {"消耗经验": 79}, {"兑换积分": 9}, {"兑换时间": 1},
    {"兑换单号": "another-order"}, {"到账状态": "已入账"}, {"到账状态": "已入账", "入账凭证": "abc"},
    {"到账状态": "入账失败", "到账时间": 1767225660000}, {"到账状态": "入账失败", "入账凭证": "abc"},
    {"到账状态": "其他"},
])
def test_conflicting_evidence_is_never_settled(order, change):
    table, payload = order
    exchange.sync_exchange_record(**payload)
    table.rows[0]["fields"].update(change)
    with pytest.raises(ApiError) as exc:
        exchange.sync_exchange_record(**payload)
    assert exc.value.code == "MALL_EXCHANGE_RECORD_CONFLICT"
    assert len(table.creates) == 1


def test_pinned_and_duplicate_rows_are_never_recreated(order):
    table, payload = order
    original = exchange.sync_exchange_record(**payload)
    table.rows.append(deepcopy(table.rows[0]))
    with pytest.raises(ApiError):
        exchange.sync_exchange_record(**payload)
    table.rows.pop()
    table.rows[0]["record_id"] = "recReplacement"
    with pytest.raises(ApiError):
        exchange.sync_exchange_record(**payload, record_id=original.record_id)
    table.rows.clear()
    with pytest.raises(ApiError):
        exchange.sync_exchange_record(**payload, record_id=original.record_id)
    assert len(table.creates) == 1


def test_only_matching_application_and_organization_can_resolve_person(account):
    engine = create_engine("sqlite://")
    DirectoryMember.__table__.create(engine)
    org = account.feishu_learner_organization_id
    other = uuid4()
    def digest(open_id):
        return credential_hash(account.identity_subject_secret, "external:FEISHU:testApp", open_id)
    with Session(engine) as session:
        for uid, org_id, app in [("ou_test", org, "testApp"), ("ou_otherOrg", other, "testApp"),
                                 ("ou_otherApp", org, "anotherApp")]:
            session.add(DirectoryMember(organization_id=org_id, app_id=app, open_id=uid,
                                        search_name="同名员工", profile={}))
        session.flush()
        assert exchange.resolve_exchange_open_id(session, org, digest("ou_test")) == "ou_test"
        for org_id, uid in [(org, "ou_otherOrg"), (org, "ou_otherApp"), (other, "ou_otherOrg")]:
            with pytest.raises(ApiError, match="飞书员工"):
                exchange.resolve_exchange_open_id(session, org_id, digest(uid))


@pytest.mark.parametrize(("login_user", "writer_user", "expected"), [
    ({"open_id": "ou_login", "union_id": "on_shared"}, {"union_id": "on_shared", "open_id": "ou_writer"}, "ou_writer"),
    ({"open_id": "ou_other", "union_id": "on_shared"}, None, None),
    ({"open_id": "ou_login", "name": "同名员工"}, None, None),
    ({"open_id": "ou_login", "union_id": "on_bad/path"}, None, None),
    ({"open_id": "ou_login", "union_id": "on_shared", "status": {"is_resigned": True}}, None, None),
    ({"open_id": "ou_login", "union_id": "on_shared"}, {"union_id": "on_different", "open_id": "ou_writer"}, None),
    ({"open_id": "ou_login", "union_id": "on_shared"}, {"union_id": "on_shared", "open_id": "ou_login"}, None),
    ({"open_id": "ou_login", "union_id": "on_shared"}, {"union_id": "on_shared", "open_id": "on_shared"}, None),
    ({"open_id": "ou_login", "union_id": "on_shared"}, {}, None),
    ({"open_id": "ou_login", "union_id": "on_shared"},
     {"union_id": "on_shared", "open_id": "ou_writer", "status": {"is_activated": False}}, None),
    ({"open_id": "ou_login", "union_id": "on_shared", "user_id": "employee1"},
     {"union_id": "on_shared", "open_id": "ou_writer", "user_id": "employee2"}, None),
])
def test_cross_app_mapping_requires_provider_evidence_from_both_apps(account, monkeypatch, login_user, writer_user, expected):
    account.feishu_mall_app_id = "pointsBot"
    org = account.feishu_learner_organization_id

    def login_contact(path, params):
        assert (path, params) == ("/contact/v3/users/ou_login", {"user_id_type": "open_id"})
        return {"user": login_user}

    def writer_contact(path, params):
        assert writer_user is not None, "never send an unverified identifier to the writer"
        assert (path, params) == ("/contact/v3/users/on_shared", {"user_id_type": "union_id"})
        return {"user": writer_user}

    monkeypatch.setattr(exchange, "get_directory", lambda: SimpleNamespace(app_data=login_contact))
    monkeypatch.setattr(exchange, "get_mall_gateway", lambda settings: SimpleNamespace(app_data=writer_contact))
    engine = create_engine("sqlite://")
    DirectoryMember.__table__.create(engine)
    subject = credential_hash(account.identity_subject_secret, "external:FEISHU:testApp", "ou_login")
    with Session(engine) as session:
        session.add(DirectoryMember(organization_id=org, app_id="testApp", open_id="ou_login",
                                    search_name="同名员工", profile={"name": "同名员工"}))
        session.flush()
        if expected:
            assert exchange.resolve_exchange_open_id(session, org, subject) == expected
        else:
            with pytest.raises(ApiError) as denied:
                exchange.resolve_exchange_open_id(session, org, subject)
            assert denied.value.code == "MALL_EXCHANGE_MEMBER_UNAVAILABLE"


def test_writer_rejects_foreign_tenant_union_id(account, monkeypatch):
    account.feishu_mall_app_id = "pointsBot"
    login = SimpleNamespace(app_data=lambda *args: {"user": {"open_id": "ou_login", "union_id": "on_foreign"}})

    def reject_cross_tenant(path, params):
        assert (path, params) == ("/contact/v3/users/on_foreign", {"user_id_type": "union_id"})
        raise ApiError(503, "DIRECTORY_UNAVAILABLE", "lookup failed", details={"provider_code": 99992381})

    monkeypatch.setattr(exchange, "get_directory", lambda: login)
    monkeypatch.setattr(exchange, "get_mall_gateway", lambda settings: SimpleNamespace(app_data=reject_cross_tenant))
    with pytest.raises(ApiError) as denied:
        exchange._writer_open_id(account, "ou_login")
    assert denied.value.code == "MALL_EXCHANGE_MEMBER_LOOKUP_UNAVAILABLE"
    assert denied.value.details["provider_code"] == 99992381


def test_enabled_configuration_requires_oauth_organization_base_and_table():
    valid = dict(feishu_oauth_enabled=True, feishu_app_id="testApp", feishu_app_secret="testSecret" * 2,
                 feishu_learner_organization_id=uuid4(), feishu_mall_exchange_enabled=True,
                 feishu_mall_base_token="testBase", feishu_mall_table_id="tblTest")
    assert Settings(**valid).feishu_mall_exchange_enabled
    for name, value in [("feishu_oauth_enabled", False), ("feishu_learner_organization_id", None),
                        ("feishu_mall_base_token", "https://feishu.cn/wiki/example"),
                        ("feishu_mall_table_id", "../table")]:
        with pytest.raises(ValidationError):
            Settings(**{**valid, name: value})
