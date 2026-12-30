"""Account isolation, scheduling and races in the opt-in coupon worker."""

import threading
import time

import pytest

from chatbili.coupons import CouponError
from chatbili.web.store import Store
from chatbili.web.worker import Worker


@pytest.fixture
def worker(tmp_path):
    store = Store(tmp_path / "test.sqlite3")
    worker = Worker(store, tmp_path / "cache")
    worker.coupon_resolver = lambda user: tmp_path / user
    yield worker
    worker.stop()
    store.close()


def test_manual_check_is_isolated_and_does_not_opt_in(worker, monkeypatch, tmp_path):
    calls = []

    def check(path, *, expected_mid, claim, **kwargs):
        calls.append((path, expected_mid, claim))
        return {"mid": expected_mid, "state": "claimed"}

    monkeypatch.setattr("chatbili.web.worker.check_coupon", check)
    worker.store.set_coupon_plan("other", 2)
    assert worker.check_coupon("me", 1)["state"] == "claimed"
    assert worker.store.coupon_plan("me") is None
    assert worker.store.coupon_plan("other")["checked"] == 0
    worker.cookie_resolver = lambda user: tmp_path / "shared"
    worker.coupon_resolver = lambda user: None
    with pytest.raises(CouponError, match="扫码登录"):
        worker.check_coupon("me", 1)
    assert calls == [(tmp_path / "me", 1, True)]


def test_due_on_start_and_next_period_survives_restart(worker, monkeypatch, tmp_path):
    due = int(time.time()) + 19 * 86400
    worker.store.set_coupon_plan("me", 1)

    def check(path, *, expected_mid, claim, **kwargs):
        worker.stop()
        return {"mid": expected_mid, "state": "received", "next_at": due}

    monkeypatch.setattr("chatbili.web.worker.check_coupon", check)
    thread = threading.Thread(target=worker._coupon_loop, daemon=True)
    thread.start()
    thread.join(timeout=2)
    assert not thread.is_alive()
    worker.store.close()
    store = Store(tmp_path / "test.sqlite3")
    try:
        plan = store.coupon_plan("me")
        assert plan["mid"] == 1 and plan["result"] == "received"
        assert 0 < plan["checked"] < due
        assert plan["next_check"] == due + 300
        assert store.due_coupon_plans() == []
        # A stale sweep from another worker cannot repeat a completed check.
        assert Worker(store, tmp_path / "cache").check_coupon("me", 1, scheduled=True) == {}
    finally:
        store.close()


@pytest.mark.parametrize("next_at", [0, -1, 9999999999])
def test_invalid_next_period_is_rechecked(worker, monkeypatch, next_at):
    worker.store.set_coupon_plan("me", 1)
    monkeypatch.setattr("chatbili.web.worker.check_coupon",
                        lambda *a, **kw: {"mid": 1, "state": "claimed", "next_at": next_at})
    worker.check_coupon("me", 1, scheduled=True)
    plan = worker.store.coupon_plan("me")
    assert 23 * 3600 <= plan["next_check"] - plan["checked"] <= 86400


def test_failure_backoff_without_sensitive_error(worker, monkeypatch, caplog):
    worker.store.set_coupon_plan("me", 1)

    def failed(*args, **kwargs):
        raise ValueError("sensitive-data")

    monkeypatch.setattr("chatbili.web.worker.check_coupon", failed)
    with pytest.raises(CouponError) as exc:
        worker.check_coupon("me", 1, scheduled=True)
    plan = worker.store.coupon_plan("me")
    assert plan["result"] == "error"
    assert plan["next_check"] > plan["checked"] + 3600
    assert "sensitive-data" not in str(exc.value) + str(plan) + caplog.text


def test_crash_recovery_does_not_override_newer_results(worker, monkeypatch):
    store = worker.store
    store.set_coupon_plan("me", 1)
    orphan = store.reserve_coupon_check("me", 1, scheduled=True)
    assert orphan is not None and store.due_coupon_plans() == []
    monkeypatch.setattr(time, "time", lambda: orphan + 1)
    assert store.due_coupon_plans() == [{"user": "me", "mid": 1}]
    retry = store.reserve_coupon_check("me", 1, scheduled=True)
    assert retry is not None
    store.finish_coupon_check("me", 1, retry, "claimed", int(retry) + 86400)
    store.finish_coupon_check("me", 1, orphan, "error", 0)
    assert store.coupon_plan("me")["result"] == "claimed"


@pytest.mark.parametrize("new_mid", [None, 1, 2])
def test_concurrent_checks_and_replaced_plan(worker, monkeypatch, new_mid, tmp_path):
    worker.store.set_coupon_plan("me", 1)
    second = Worker(worker.store, tmp_path / "cache")

    def check(path, *, expected_mid, claim, **kwargs):
        with pytest.raises(CouponError, match="正在检查"):
            worker.check_coupon("me", 1)
        assert second.check_coupon("me", 1, scheduled=True) == {}
        worker.store.set_coupon_plan("me", new_mid)
        return {"mid": 1, "state": "received"}

    monkeypatch.setattr("chatbili.web.worker.check_coupon", check)
    worker.check_coupon("me", 1, scheduled=True)
    plan = worker.store.coupon_plan("me")
    if new_mid is None:
        assert plan is None
    else:
        assert plan == {"mid": new_mid, "checked": 0, "next_check": 0, "result": ""}
    if new_mid != 1:
        assert worker.check_coupon("me", 1, scheduled=True) == {}
