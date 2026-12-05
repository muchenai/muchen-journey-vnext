"""Reconcile an existing and a new equal-value exchange for the same employee."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from time import monotonic, sleep
from uuid import UUID, uuid4

from journey_api import feishu_mall_exchange, mall_exchange_delivery, novice_economy
from journey_api.db import SessionLocal
from journey_api.feishu_points_ledger import POSTED
from journey_api.mall_exchange_worker import start_exchange_worker
from journey_api.management_access_models import MallExchangeDelivery
from test_feishu_points_ledger import CompanyLedger
from test_profile_mall_exchange import HISTORY, WALLET, company, data, exchange


class EmployeeLedger(CompanyLedger):
    def __init__(self):
        super().__init__()
        self.intake = []
        self.created = []

    def app_data(self, path, params, *, body=None, method=None, retry_transport=True):
        if path.endswith("/records"):
            assert not retry_transport
            row = {"record_id": "recNewOrder", "fields": deepcopy(body["fields"])}
            self.created.append(row["fields"]["兑换单号"])
            self.intake.append(row)
            return {"record": deepcopy(row)}
        if method == "PUT":
            assert not retry_transport
            row, = [r for r in self.intake if path.endswith("/records/" + r["record_id"])]
            self.writes.append((row["record_id"], deepcopy(body["fields"])))
            row["fields"].update(body["fields"])
            return {"record": deepcopy(row)}
        return super().app_data(path, params, body=body, method=method, retry_transport=retry_transport)


def test_pending_and_new_one_point_orders_settle_once_without_waiting_for_a_poll_interval(company, monkeypatch):
    table = EmployeeLedger()
    settings = table.settings
    settings.app_env = "production"
    settings.feishu_app_id = "testApp"
    settings.feishu_mall_app_id = ""
    settings.feishu_learner_organization_id = company["org"]
    for module in (novice_economy, mall_exchange_delivery, feishu_mall_exchange):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    monkeypatch.setattr(feishu_mall_exchange, "get_mall_gateway", lambda _: table)
    monkeypatch.setattr(feishu_mall_exchange, "resolve_exchange_open_id", lambda *args: "ou_employee")

    old = data(exchange(company, 1))
    old_time = datetime.fromisoformat(old["createdAt"])
    if old_time.tzinfo is None:
        old_time = old_time.replace(tzinfo=UTC)
    old_time_ms = (old_time - feishu_mall_exchange.EPOCH) // timedelta(milliseconds=1)
    table.intake.append({"record_id": "recExisting", "fields": {
        "兑换单号": old["id"], "兑换员工": [{"id": "ou_employee"}], "消耗经验": 10,
        "兑换积分": 1, "兑换时间": old_time_ms,
        "到账状态": "待入账",
    }})
    with SessionLocal.begin() as session:
        delivery = session.get(MallExchangeDelivery, UUID(old["id"]))
        delivery.record_id = "recExisting"
        delivery.create_started_at = old_time

    key = uuid4().hex
    new = data(exchange(company, 1, key))
    assert new["id"] != old["id"] and new["wallet"]["reservedXp"] == 20
    assert data(exchange(company, 1, key))["id"] == new["id"]

    stop_worker = start_exchange_worker(settings)
    try:
        deadline = monotonic() + 12
        while True:
            wallet = data(company["client"].get(WALLET))
            if wallet["companyCreditedPoints"] == 2 or monotonic() >= deadline:
                break
            sleep(0.05)
    finally:
        stop_worker()

    assert (wallet["companyCreditedPoints"], wallet["reservedXp"], wallet["redeemedXp"]) == (2, 0, 20)
    assert table.created == [new["id"]]
    assert sorted((rid, fields[POSTED]) for rid, fields in table.writes if POSTED in fields) == [
        ("recExisting", 1), ("recNewOrder", 1)]
    assert {r["fields"]["入账凭证"] for r in table.intake} == {
        "feishu:tblOrders:recExisting", "feishu:tblOrders:recNewOrder"}
    entries = data(company["client"].get(HISTORY, params={"kind": "mall_exchange"}))["items"]
    assert {(e["id"], e["settlementStatus"]) for e in entries} == {
        ("mall_exchange:" + old["id"], "credited"), ("mall_exchange:" + new["id"], "credited")}
