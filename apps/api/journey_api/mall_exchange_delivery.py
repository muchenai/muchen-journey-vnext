"""Durable delivery of learner exchange requests to the configured company ledger."""
import hashlib
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from journey_api import feishu_mall_exchange
from journey_api.config import get_settings
from journey_api.errors import ApiError
from journey_api.management_access_models import MallExchangeDelivery, MallPointExchange

logger = logging.getLogger(__name__)


def target_hash(settings):
    identifiers = [settings.feishu_app_id, str(settings.feishu_learner_organization_id),
                   settings.feishu_mall_base_token, settings.feishu_mall_table_id]
    # Existing orders store an open_id from the login application. Only a different
    # writer needs an additional binding, since its open_ids have a different scope.
    if settings.feishu_mall_app_id and settings.feishu_mall_app_id != settings.feishu_app_id:
        identifiers.extend(["writer_open_id", settings.feishu_mall_app_id])
    return hashlib.sha256("\0".join(identifiers).encode()).hexdigest()


def process_next_exchange(session) -> bool:
    settings = get_settings()
    if not settings.feishu_mall_exchange_enabled:
        return False
    # Lock one due delivery without blocking workers handling other learners.
    item = session.execute(select(MallExchangeDelivery, MallPointExchange)
        .join(MallPointExchange, MallPointExchange.id == MallExchangeDelivery.exchange_id)
        .where(MallPointExchange.organization_id == settings.feishu_learner_organization_id,
               MallExchangeDelivery.target_hash == target_hash(settings),
               MallExchangeDelivery.status == "pending", MallExchangeDelivery.next_attempt_at <= func.now())
        .order_by(MallExchangeDelivery.next_attempt_at, MallExchangeDelivery.exchange_id)
        .limit(1).with_for_update(of=MallExchangeDelivery, skip_locked=True)).first()
    if item is None:
        return False
    delivery, exchange = item
    claimed_here = False

    def before_create():
        nonlocal claimed_here
        if delivery.create_started_at is not None or delivery.record_id is not None:
            return False
        now = datetime.now(UTC)
        delivery.create_started_at = now
        delivery.next_attempt_at = now + timedelta(minutes=2)
        # Commit the one-time permission before sending any write. A lost response,
        # deleted row or crash now leaves only read/reconciliation attempts possible.
        session.commit()
        session.refresh(delivery, with_for_update=True)
        claimed_here = delivery.status == "pending" and delivery.record_id is None and delivery.create_started_at is not None
        return claimed_here

    native = bool(getattr(settings, "feishu_mall_summary_table_id", ""))
    readback = feishu_mall_exchange.NativeReadback() if native else None
    sync_options = {"readback": readback} if native else {}
    try:
        # A new native order has at most three writes: create, post and acknowledge.
        # Each step requires fresh provider evidence. External-ledger settlements
        # keep their normal polling cadence while the company processes the order.
        for _ in range(4 if native else 1):
            previous_stage = readback.stage if readback else None
            result = feishu_mall_exchange.sync_exchange_record(
                exchange_id=exchange.id, open_id=delivery.open_id, points=exchange.points,
                spent_xp=exchange.spent_xp, created_at=exchange.created_at, record_id=delivery.record_id,
                before_create=before_create, **sync_options)
            if (not result.record_id or result.status not in {"pending", "credited", "failed"}
                    or delivery.record_id and result.record_id != delivery.record_id):
                raise ValueError("Unexpected exchange record")
            # Preserve the first verified record even if a later read fails.
            delivery.record_id = result.record_id
            if result.status != "pending" or not readback or readback.stage == previous_stage:
                break
    except SQLAlchemyError:
        raise
    except Exception as error:
        # The remote write may have succeeded. Keep the reservation and retry.
        if claimed_here and isinstance(error, ApiError) and error.code == "MALL_EXCHANGE_CREATE_REJECTED":
            delivery.create_started_at = None
        delivery.attempts += 1
        delay = min(3600, 15 * 2 ** min(delivery.attempts - 1, 8))
        delivery.next_attempt_at = datetime.now(UTC) + timedelta(seconds=delay)
        reason = error.code if isinstance(error, ApiError) else type(error).__name__
        logger.warning("Feishu exchange %s retry scheduled after %s", exchange.id, reason)
    else:
        delivery.status = result.status
        delivery.receipt = result.receipt
        delivery.credited_at = result.credited_at
        if result.status == "pending" and native:
            delivery.attempts += 1
            delay = min(120, 5 * 2 ** min(delivery.attempts - 1, 5))
            delivery.next_attempt_at = datetime.now(UTC) + timedelta(seconds=delay)
        elif result.status == "pending":
            delivery.attempts = 0
            delivery.next_attempt_at = datetime.now(UTC) + timedelta(minutes=2)
        else:
            delivery.attempts = 0
    session.commit()
    return True
