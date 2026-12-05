"""Deliver queued redemptions and read settlement outcomes while the API runs."""
import logging
from threading import Event, Thread

from journey_api.db import SessionLocal
from journey_api.mall_exchange_delivery import process_next_exchange

logger = logging.getLogger(__name__)
_work_available = Event()


def wake_exchange_worker():
    """Signal this API process after a new delivery commits."""
    _work_available.set()


def start_exchange_worker(settings):
    if not settings.feishu_mall_exchange_enabled or settings.app_env == "test":
        return lambda: None

    stop = Event()

    def run():
        while not stop.is_set():
            # Clear before checking the durable queue so a concurrent commit during
            # or after the query leaves its signal set for the wait below.
            _work_available.clear()
            if stop.is_set():
                break
            try:
                with SessionLocal() as session:
                    processed = process_next_exchange(session)
                if processed:
                    continue
            except Exception as error:
                logger.warning("mall.exchange.worker_failed type=%s", type(error).__name__)
            _work_available.wait(5)

    thread = Thread(target=run, name="mall-exchange-delivery", daemon=True)
    thread.start()

    def close():
        stop.set()
        wake_exchange_worker()
        thread.join(timeout=5)

    return close
