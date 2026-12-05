from contextlib import nullcontext
from threading import Event
from types import SimpleNamespace

from journey_api import mall_exchange_worker as worker


def test_order_committed_during_idle_scan_wakes_worker_before_fallback_poll(monkeypatch):
    scanning, finish_query, rescanned = Event(), Event(), Event()

    def process(_session):
        if not scanning.is_set():
            scanning.set()
            finish_query.wait(2)
        else:
            rescanned.set()
        return False

    monkeypatch.setattr(worker, "process_next_exchange", process)
    monkeypatch.setattr(worker, "SessionLocal", nullcontext)
    close = worker.start_exchange_worker(SimpleNamespace(app_env="production", feishu_mall_exchange_enabled=True))
    try:
        assert scanning.wait(2)
        worker.wake_exchange_worker()
        finish_query.set()
        assert rescanned.wait(2)
    finally:
        finish_query.set()
        close()
