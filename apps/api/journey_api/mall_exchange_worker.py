"""Deliver queued redemptions and read settlement outcomes while the API runs."""
import logging
from threading import Event, Thread

from journey_api.db import SessionLocal
from journey_api.mall_exchange_delivery import process_next_exchange

logger = logging.getLogger(__name__)


def start_exchange_worker(settings):
    if not settings.feishu_mall_exchange_enabled or settings.app_env == "test":
        return lambda: None

    stop = Event()

    def run():
        while not stop.is_set():
            try:
                with SessionLocal() as session:
                    processed = process_next_exchange(session)
                if processed:
                    continue
            except Exception as error:
                logger.warning("mall.exchange.worker_failed type=%s", type(error).__name__)
            stop.wait(5)

    thread = Thread(target=run, name="mall-exchange-delivery", daemon=True)
    thread.start()

    def close():
        stop.set()
        thread.join(timeout=5)

    return close
