"""Regression coverage for refresh requests arriving during a running refresh."""
import threading

from chatbili.web.store import Store
from chatbili.web.worker import Worker


def test_load_more_while_refresh_is_running_is_not_lost(tmp_path, monkeypatch):
    store = Store(tmp_path / "test.sqlite3")
    worker = Worker(store, tmp_path / "cache")
    entered = threading.Event()
    release = threading.Event()
    retried = threading.Event()
    calls = []

    def fake_refresh(uid, *, backfill_pages, older_only):
        calls.append((uid, backfill_pages, older_only))
        if len(calls) == 1:
            entered.set()
            assert release.wait(2)
        else:
            retried.set()

    monkeypatch.setattr(worker, "run_refresh", fake_refresh)
    monkeypatch.setattr("chatbili.web.worker.PAUSE", 0)
    worker.refresh([7])
    thread = threading.Thread(target=worker._refresh_loop, daemon=True)
    thread.start()
    try:
        assert entered.wait(2)
        assert worker.refreshing() == {7}
        worker.load_more(7, pages=5)
        release.set()
        assert retried.wait(2), "a queued load-more request was lost while refresh was active"
        assert calls[1] == (7, 5, True)
    finally:
        release.set()
        worker.stop()
        thread.join(timeout=2)
        store.close()
