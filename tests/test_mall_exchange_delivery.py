"""Integration coverage for XP reservations and settlement by the company ledger."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from journey_api import feishu_mall_exchange, mall_exchange_delivery, novice_economy
from journey_api.db import SessionLocal
from journey_api.errors import ApiError
from journey_api.management_access_models import MallExchangeDelivery, MallPointExchange
from test_profile_mall_exchange import HISTORY, WALLET, company, data, exchange


@pytest.fixture
def ledger(company, monkeypatch):
    settings = SimpleNamespace(app_env="production", feishu_mall_exchange_enabled=True,
        feishu_learner_organization_id=company["org"], feishu_app_id="cli_test", feishu_mall_app_id="",
        feishu_mall_base_token="test-base", feishu_mall_table_id="test-table")
    monkeypatch.setattr(novice_economy, "get_settings", lambda: settings)
    monkeypatch.setattr(mall_exchange_delivery, "get_settings", lambda: settings)
    monkeypatch.setattr(feishu_mall_exchange, "resolve_exchange_open_id", lambda *args: "ou_test")
    return settings


def process():
    with SessionLocal() as session:
        return mall_exchange_delivery.process_next_exchange(session)


def due(exchange_id):
    with SessionLocal.begin() as session:
        session.get(MallExchangeDelivery, UUID(exchange_id)).next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)


def test_native_followup_read_failure_preserves_pin_and_yields_to_other_orders(company, ledger, monkeypatch):
    ledger.feishu_mall_summary_table_id = "tblStaff"
    key = UUID(data(exchange(company, 1))["id"])
    calls = []

    def remote(*, readback, record_id, **kwargs):
        calls.append(record_id)
        if len(calls) == 1:
            readback.stage = "created"
            return feishu_mall_exchange.ExchangeRecord("recOriginal", "pending", None, None)
        raise TimeoutError("readback unavailable")

    monkeypatch.setattr(feishu_mall_exchange, "sync_exchange_record", remote)
    assert process() and calls == [None, "recOriginal"]
    assert not process()
    with SessionLocal() as session:
        delivery = session.get(MallExchangeDelivery, key)
        assert delivery.record_id == "recOriginal" and delivery.status == "pending"
        assert delivery.credited_at is None and delivery.receipt is None
        assert delivery.next_attempt_at > datetime.now(UTC)


def test_wake_happens_once_after_committed_exchange_is_visible(company, ledger, monkeypatch):
    from journey_api import medal_routes
    from journey_api.management_access_models import MallPointExchange

    seen = []
    key = uuid4().hex
    def wake():
        with SessionLocal() as session:
            order = session.scalar(select(MallPointExchange).where(MallPointExchange.request_key == key))
            assert session.get(MallExchangeDelivery, order.id).status == "pending"
            seen.append(str(order.id))

    monkeypatch.setattr(medal_routes, "wake_exchange_worker", wake)
    original = data(exchange(company, 1, key))["id"]
    assert data(exchange(company, 1, key))["id"] == original
    assert seen == [original]


@pytest.mark.parametrize("outcome", ["credited", "failed"])
def test_write_timeout_retry_then_read_company_settlement(company, ledger, monkeypatch, outcome):
    key = uuid4().hex
    queued = data(exchange(company, 10, key))
    assert queued["settlementStatus"] == "pending"
    assert queued["wallet"]["mallExchangeMode"] == "company"
    assert data(exchange(company, 10, key)) == queued
    assert queued["wallet"]["exchangeAccountId"] == str(company["id"])
    assert queued["wallet"]["availableXp"] == 5 and queued["wallet"]["reservedXp"] == 100
    assert queued["wallet"]["redeemedXp"] == queued["wallet"]["mallPoints"] == 0
    assert exchange(company, 1).status_code == 409
    assert exchange(company, 9, key).status_code == 409

    sends = []
    def remote(*, before_create, **entry):
        sends.append(entry)
        if len(sends) == 1:
            assert before_create()
            raise TimeoutError("reply lost after first write")
        status = "pending" if len(sends) == 2 else outcome
        return SimpleNamespace(record_id="rec_example", status=status, receipt="company-receipt",
                               credited_at=datetime.now(UTC) if status == "credited" else None)
    monkeypatch.setattr(feishu_mall_exchange, "sync_exchange_record", remote)
    assert process() and not process()
    assert data(company["client"].get(WALLET)) == queued["wallet"]
    due(queued["id"])
    assert process() and sends[0] == sends[1]
    assert sends[0]["open_id"] == "ou_test" and str(sends[0]["exchange_id"]) == queued["id"]
    assert data(exchange(company, 10, key)) == queued

    due(queued["id"])
    assert process() and sends[2]["record_id"] == "rec_example"
    assert not process()
    replay = data(exchange(company, 10, key))
    assert replay["id"] == queued["id"] and replay["settlementStatus"] == outcome
    wallet = replay["wallet"]
    assert wallet["reservedXp"] == 0
    assert wallet["mallPoints"] == (10 if outcome == "credited" else 0)
    assert wallet["companyCreditedPoints"] == wallet["mallPoints"]
    assert wallet["availableXp"] == (5 if outcome == "credited" else 105)
    assert wallet["redeemedXp"] == (100 if outcome == "credited" else 0)
    history = data(company["client"].get(HISTORY, params={"kind":"mall_exchange"}))
    assert history["total"] == 1
    entry = history["items"][0]
    assert entry["settlementStatus"] == outcome and entry["spentXp"] == 100
    assert entry["xp"] == (-100 if outcome == "credited" else 0)


def test_mismatched_target_locked_order_and_old_local_receipts_are_skipped(company, ledger):
    ledger.app_env = "local"
    ledger.feishu_mall_exchange_enabled = False
    legacy = data(exchange(company, 1))
    assert "settlementStatus" not in legacy
    assert legacy["wallet"]["mallPoints"] == 1 and legacy["wallet"]["companyCreditedPoints"] == 0
    ledger.feishu_mall_exchange_enabled = True
    assert not process()
    new = data(exchange(company, 1))
    ledger.feishu_mall_app_id = "another-writer"
    assert not process()
    ledger.feishu_mall_app_id = ""
    ledger.feishu_mall_table_id = "another-table"
    assert not process()
    ledger.feishu_mall_table_id = "test-table"
    with SessionLocal.begin() as session:
        session.scalar(select(MallExchangeDelivery).where(
            MallExchangeDelivery.exchange_id == UUID(new["id"])).with_for_update())
        assert not process()
    assert data(company["client"].get(WALLET))["reservedXp"] == 10


def test_creation_permit_survives_crash_and_hidden_row(company, ledger, monkeypatch):
    queued = data(exchange(company, 3))
    calls = []
    permissions = []

    class WorkerKilled(BaseException):
        pass

    def gateway(*, before_create, **entry):
        calls.append(entry)
        if len(calls) == 1:
            # Permission error while searching. No create was attempted yet.
            raise ApiError(503, "MALL_EXCHANGE_SYNC_UNAVAILABLE", "unavailable")
        permissions.append(before_create())
        if len(calls) == 2:
            # An explicit no-write error from the create endpoint permits retry.
            raise ApiError(503, "MALL_EXCHANGE_CREATE_REJECTED", "fix schema")
        if len(calls) == 3:
            raise WorkerKilled()
        # The row is hidden or an earlier POST has an unknown outcome. This
        # must never authorize a second create even after a long outage.
        raise ApiError(503, "MALL_EXCHANGE_AWAITING_RECORD", "awaiting")

    monkeypatch.setattr(feishu_mall_exchange, "sync_exchange_record", gateway)
    assert process()
    due(queued["id"])
    assert process()
    due(queued["id"])
    with pytest.raises(WorkerKilled):
        process()
    for _ in range(2):
        due(queued["id"])
        assert process()
    assert len(calls) == 5
    assert permissions == [True, True, False, False]
    with SessionLocal() as session:
        row = session.get(MallExchangeDelivery, UUID(queued["id"]))
        assert row.create_started_at and row.record_id is None and row.status == "pending"
    assert data(company["client"].get(WALLET))["reservedXp"] == 30


def test_unresolved_or_wrong_company_identity_creates_no_order(company, ledger, monkeypatch):
    def unmapped(*args):
        raise ApiError(403, "FEISHU_IDENTITY_REQUIRED", "需要关联公司飞书身份")
    monkeypatch.setattr(feishu_mall_exchange, "resolve_exchange_open_id", unmapped)
    assert exchange(company, 1).status_code == 403
    assert data(company["client"].get(WALLET))["availableXp"] == 105
    ledger.feishu_learner_organization_id = uuid4()
    assert data(company["client"].get(WALLET))["mallExchangeAvailable"] is False
    assert exchange(company, 1).json()["error"]["code"] == "MALL_EXCHANGE_UNAVAILABLE"
    with SessionLocal() as session:
        assert session.scalar(select(MallPointExchange.id).where(MallPointExchange.user_id == company["id"])) is None
