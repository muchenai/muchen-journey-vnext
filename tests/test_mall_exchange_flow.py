"""Exercise the authenticated redemption route, directory lookup and delivery worker together."""
from datetime import UTC, datetime
from threading import Event
from types import SimpleNamespace
from uuid import UUID, uuid4

from sqlalchemy import select

from journey_api import feishu_mall_exchange, mall_exchange_delivery, novice_economy
from journey_api.db import SessionLocal
from journey_api.directory_cache_models import DirectoryMember
from journey_api.identity import credential_hash
from journey_api.mall_exchange_worker import start_exchange_worker
from journey_api.management_access_models import MallExchangeDelivery
from journey_api.models import ExternalIdentity
from test_feishu_mall_exchange import Table
from test_mall_exchange_delivery import due, process
from test_profile_mall_exchange import HISTORY, WALLET, company, data, exchange


def test_company_exchange_reaches_one_feishu_row_and_credits_only_after_settlement(company, monkeypatch):
    settings = SimpleNamespace(app_env="production", feishu_mall_exchange_enabled=True,
        feishu_learner_organization_id=company["org"], feishu_app_id="testApp", feishu_mall_app_id="pointsBot",
        identity_subject_secret=uuid4().hex, feishu_mall_base_token="testBase", feishu_mall_table_id="tblTest")
    for module in (novice_economy, mall_exchange_delivery, feishu_mall_exchange):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    posted = Event()
    login_open_id = "ou_" + uuid4().hex
    writer_open_id = "ou_" + uuid4().hex
    union_id = "on_" + uuid4().hex

    class LoginDirectory:
        def app_data(self, path, params):
            assert (path, params) == (f"/contact/v3/users/{login_open_id}", {"user_id_type": "open_id"})
            return {"user": {"open_id": login_open_id, "union_id": union_id}}

    class TestTable(Table):
        matching_employee = False

        def app_data(self, path, params, **kwargs):
            if path.startswith("/contact/"):
                assert (path, params, kwargs) == (f"/contact/v3/users/{union_id}", {"user_id_type": "union_id"}, {})
                return {"user": {"open_id": writer_open_id,
                                 "union_id": union_id if self.matching_employee else "on_someone_else"}}
            try:
                return super().app_data(path, params, **kwargs)
            finally:
                if not path.endswith("/search"):
                    posted.set()

    table = TestTable()
    table.timeout_after_create = True
    monkeypatch.setattr(feishu_mall_exchange, "get_directory", LoginDirectory)
    monkeypatch.setattr(feishu_mall_exchange, "get_mall_gateway", lambda settings: table)

    with SessionLocal.begin() as session:
        login = session.scalars(select(ExternalIdentity).where(
            ExternalIdentity.user_id == company["id"], ExternalIdentity.provider == "FEISHU")).one()
        login.subject = credential_hash(settings.identity_subject_secret, "external:FEISHU:testApp", login_open_id)
        for member_id in ("ou_another_member", login_open_id):
            session.add(DirectoryMember(organization_id=company["org"], app_id=settings.feishu_app_id,
                open_id=member_id, search_name="同名员工", profile={"name": "同名员工"}))

    request_key = uuid4().hex
    previous_wallet = data(company["client"].get(WALLET))
    rejected = exchange(company, 3, request_key)
    assert rejected.status_code == 409 and rejected.json()["error"]["code"] == "MALL_EXCHANGE_MEMBER_UNAVAILABLE"
    assert data(company["client"].get(WALLET)) == previous_wallet
    assert data(company["client"].get(HISTORY, params={"kind": "mall_exchange"}))["total"] == 0
    assert not table.searches and not table.creates
    table.matching_employee = True
    order = data(exchange(company, 3, request_key))
    assert order["settlementStatus"] == "pending"
    assert order["wallet"]["availableXp"] == 75 and order["wallet"]["reservedXp"] == 30
    assert order["wallet"]["companyCreditedPoints"] == order["wallet"]["mallPoints"] == 0
    assert data(exchange(company, 3, request_key)) == order

    close = start_exchange_worker(settings)
    try:
        assert posted.wait(timeout=10), "the configured worker did not send the queued exchange"
    finally:
        close()
    assert len(table.rows) == len(table.creates) == 1
    fields = table.rows[0]["fields"]
    assert fields["兑换单号"] == table.creates[0][0] == order["id"]
    assert fields["兑换员工"] == [{"id": writer_open_id}]
    assert fields["消耗经验"] == 30 and fields["兑换积分"] == 3
    assert fields["到账状态"] == "待入账"
    assert data(company["client"].get(WALLET)) == order["wallet"]

    # The worker lost the create response. Recover the existing row by its order number.
    due(order["id"])
    assert process()
    assert data(exchange(company, 3, request_key)) == order
    paid_ms = fields["兑换时间"] + 60_000
    fields.update({"到账状态": "已入账", "到账时间": paid_ms, "入账凭证": "company-receipt-1"})
    due(order["id"])
    assert process()
    assert not process()
    assert len(table.rows) == len(table.creates) == 1
    with SessionLocal() as session:
        delivery = session.get(MallExchangeDelivery, UUID(order["id"]))
        assert delivery.record_id == table.rows[0]["record_id"]
        assert delivery.receipt == "company-receipt-1"
        assert delivery.credited_at == datetime.fromtimestamp(paid_ms / 1000, UTC)
    wallet = data(company["client"].get(WALLET))
    assert (wallet["xp"], wallet["availableXp"], wallet["reservedXp"], wallet["redeemedXp"]) == (105, 75, 0, 30)
    assert wallet["companyCreditedPoints"] == wallet["mallPoints"] == 3
    replay = data(exchange(company, 3, request_key))
    assert replay["id"] == order["id"] and replay["wallet"] == wallet and replay["settlementStatus"] == "credited"
    history = data(company["client"].get(HISTORY, params={"kind": "mall_exchange"}))
    assert history["total"] == 1 and history["items"][0]["settlementStatus"] == "credited"
