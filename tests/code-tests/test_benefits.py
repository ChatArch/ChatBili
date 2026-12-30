from types import SimpleNamespace

import pytest
from fastapi import APIRouter, HTTPException
from fastapi.testclient import TestClient

from chatbili.auth import BiliAccount, QRPollResult, user_cookie_path
from chatbili.coupons import CouponError
from chatbili.web import benefits, server, worker


class Auth:
    router = APIRouter()

    async def current_user(self, request):
        if not (user := request.headers.get("x-user")):
            raise HTTPException(401)
        return SimpleNamespace(user_id=user)

    async def csrf_user(self, request):
        if request.headers.get("x-csrf-token") != "ok":
            raise HTTPException(403)
        return await self.current_user(request)


@pytest.fixture
def app(tmp_path):
    shared = tmp_path / "shared"
    shared.touch()
    settings = server.Settings(home=tmp_path, origin="http://localhost", cookies_file=shared)
    app = server.create_app(settings, auth=Auth(), start_worker=False)
    yield app
    app.state.store.close()


def client(app, name="a"):
    return TestClient(app, headers={"x-user": name, "x-csrf-token": "ok"})


def test_auth_csrf_cookie_isolation_and_plan_lifecycle(app, tmp_path, monkeypatch):
    base = "/api/bili-coupon"
    assert TestClient(app).get(base, params={"mid": 42}).status_code == 401
    untrusted = TestClient(app, headers={"x-user": "a"})
    assert untrusted.post(base + "/claim", json={"mid": 42}).status_code == 403
    assert untrusted.put(base + "/auto", json={"mid": 42}).status_code == 403
    assert untrusted.delete(base + "/auto").status_code == 403
    a, b = client(app), client(app, "b")
    assert b.get(base, params={"mid": 42}).status_code == 409  # no global cookie fallback
    assert b.post(base + "/claim", json={"mid": 42}).status_code == 409
    personal = user_cookie_path("a", tmp_path / "tokens")
    personal.parent.mkdir(parents=True)
    personal.touch()
    calls = []

    def fake(path, *, expected_mid, claim=False, **kwargs):
        assert path == user_cookie_path("a", tmp_path / "tokens")
        if expected_mid != 42:
            raise CouponError("登录账号已变更")
        calls.append(claim)
        return {"state": "received", "mid": 42, "annual": True, "balance": "5"}

    monkeypatch.setattr(benefits, "check_coupon", fake)
    monkeypatch.setattr(worker, "check_coupon", fake)
    assert a.put(base + "/auto", json={"mid": 43}).status_code == 409
    assert app.state.store.coupon_plan("a") is None
    initial = a.get(base, params={"mid": 42})
    assert initial.json()["plan"] is None and "no-store" in initial.headers["cache-control"]
    assert calls == [False]
    assert a.post(base + "/claim", json={"mid": 42}).json()["plan"] is None
    assert calls[-1]
    plan = a.put(base + "/auto", json={"mid": 42}).json()["plan"]
    assert plan["result"] == "received" and plan["next_check"] > plan["checked"]
    assert a.put(base + "/auto", json={"mid": 42}).json()["plan"] == plan
    assert calls.count(True) == 2
    assert not b.get("/api/me").json()["coupon_auto"]
    b.delete(base + "/auto")
    assert a.get("/api/me").json()["coupon_auto"]
    assert a.delete(base + "/auto").status_code == 200
    assert app.state.store.coupon_plan("a") is None
    app.state.store.set_coupon_plan("a", 42)
    a.delete("/api/bili-auth")
    assert app.state.store.coupon_plan("a") is None


def test_scan_another_account_clears_previous_plan(app, monkeypatch):
    a = client(app)
    app.state.store.set_coupon_plan("a", 42)
    monkeypatch.setattr(server, "generate_qrcode", lambda: SimpleNamespace(qrcode_key="qrkey_1234", url="", svg=""))
    monkeypatch.setattr(server, "poll_qrcode", lambda *args, **kwargs:
                        QRPollResult("confirmed", 0, "OK", BiliAccount(True, mid=43)))
    a.post("/api/bili-auth/qrcode")
    assert a.get("/api/bili-auth/qrcode/qrkey_1234").status_code == 200
    assert app.state.store.coupon_plan("a") is None


def test_quote_requires_personal_login_csrf_and_valid_amount(app, monkeypatch, tmp_path):
    path = "/api/bili-coupon/battery/quote"
    data = {"amount": 5, "mid": 42}
    assert TestClient(app, headers={"x-user": "a"}).post(path, json=data).status_code == 403
    a = client(app)
    assert a.post(path, json=data).status_code == 409
    assert a.post(path, json=dict(data, amount=True)).status_code == 422

    personal = user_cookie_path("a", tmp_path / "tokens")
    personal.parent.mkdir(parents=True, exist_ok=True)
    personal.touch()

    def quote(cookie, *, expected_mid, amount):
        assert cookie == user_cookie_path("a", tmp_path / "tokens")
        return {"mid": expected_mid, "amount": amount, "batteries": 50, "balance": "5", "battery_balance": 0}

    monkeypatch.setattr(benefits, "battery_quote", quote)
    assert a.post(path, json=data).json()["batteries"] == 50


def test_logout_during_enable_cannot_restore_old_plan(app, monkeypatch, tmp_path):
    a = client(app)
    personal = user_cookie_path("a", tmp_path / "tokens")
    personal.parent.mkdir(parents=True)
    personal.touch()

    def during_check(*args, **kwargs):
        assert a.delete("/api/bili-auth").status_code == 200
        return {"mid": 42, "annual": True}

    monkeypatch.setattr(benefits, "check_coupon", during_check)
    assert a.put("/api/bili-coupon/auto", json={"mid": 42}).status_code == 409
    assert app.state.store.coupon_plan("a") is None


@pytest.fixture
def offers(monkeypatch, tmp_path):
    path = user_cookie_path("a", tmp_path / "tokens")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    calls = []

    def quote(cookie, *, expected_mid, amount):
        return {"mid": expected_mid, "amount": amount, "batteries": 10 * amount,
                "balance": "5", "battery_balance": 0}

    def submit(cookie, *, quote, still_valid):
        assert still_valid()
        calls.append(quote)
        return {**quote, "state": "verified", "balance": "4", "battery_balance": 10}

    monkeypatch.setattr(benefits, "battery_quote", quote)
    monkeypatch.setattr(benefits, "exchange_battery", submit)
    return calls


QUOTE = "/api/bili-coupon/battery/quote"
EXCHANGE = "/api/bili-coupon/battery/exchange"


def confirmation(a):
    data = {"mid": 42, "amount": 1}
    offered = a.post(QUOTE, json=data)
    assert offered.status_code == 200 and "no-store" in offered.headers["cache-control"]
    return {**data, "quote_id": offered.json()["quote_id"], "agreed": True}


def test_exchange_requires_owner_consent_and_one_use_quote(app, offers):
    a, b = client(app), client(app, "b")
    old = confirmation(a)
    body = confirmation(a)
    assert TestClient(app, headers={"x-user": "a"}).post(EXCHANGE, json=body).status_code == 403
    assert a.post(EXCHANGE, json=old).status_code == 409
    assert b.post(EXCHANGE, json=body).status_code == 409
    for wrong in ({"mid": 43}, {"amount": 2}, {"agreed": False}, {"agreed": 1}, {"quote_id": ""}):
        assert a.post(EXCHANGE, json={**body, **wrong}).status_code in (400, 409, 422)
    assert not offers
    result = a.post(EXCHANGE, json=body)
    assert result.json()["state"] == "verified" and result.json()["battery_balance"] == 10
    assert a.post(EXCHANGE, json=body).status_code == 409
    assert len(offers) == 1 and offers[0]["amount"] == 1


def test_expired_and_logged_out_quotes(app, offers, monkeypatch):
    import time

    a = client(app)
    request = confirmation(a)
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 121)
    assert a.post(EXCHANGE, json=request).status_code == 409
    request = confirmation(a)
    a.delete("/api/bili-auth")
    assert a.post(EXCHANGE, json=request).status_code == 409
    assert not offers


def test_conflicting_requests_and_ambiguous_result_block_replay(app, offers, monkeypatch):
    a = client(app)
    data = confirmation(a)

    def submit(cookie, *, quote, still_valid):
        assert still_valid()
        assert a.post(EXCHANGE, json=data).status_code == 409
        assert a.post(QUOTE, json={"mid": 42, "amount": 1}).status_code == 409
        return {"state": "unverified", "message": "核对余额"}

    monkeypatch.setattr(benefits, "exchange_battery", submit)
    assert a.post(EXCHANGE, json=data).json()["state"] == "unverified"
    assert a.post(EXCHANGE, json=data).status_code == 409
    assert a.post(QUOTE, json={"mid": 42, "amount": 1}).status_code == 409


def test_live_balance_uses_personal_session_only(app, monkeypatch, tmp_path):
    path = "/api/bili-coupon/battery/balance?mid=42"
    assert TestClient(app).get(path).status_code == 401
    a = client(app)
    assert a.get(path).status_code == 409

    def balance(cookie, *, expected_mid):
        assert cookie == user_cookie_path("a", tmp_path / "tokens")
        assert expected_mid == 42
        return 10

    monkeypatch.setattr(benefits, "battery_balance", balance)
    response = a.get(path)
    assert response.json() == {"battery_balance": 10}
    assert "no-store" in response.headers["cache-control"]


def test_replacing_qr_file_invalidates_quote_before_and_during_exchange(app, offers, monkeypatch, tmp_path):
    a = client(app)
    path = user_cookie_path("a", tmp_path / "tokens")

    def replace_session():
        new = path.with_suffix(".new")
        new.touch()
        new.replace(path)

    body = confirmation(a)
    replace_session()
    assert a.post(EXCHANGE, json=body).status_code == 409
    assert not offers

    def submit(cookie, *, quote, still_valid):
        assert still_valid()
        replace_session()
        assert not still_valid()
        raise CouponError("登录已变更")

    monkeypatch.setattr(benefits, "exchange_battery", submit)
    response = a.post(EXCHANGE, json=confirmation(a))
    assert response.status_code == 409
    assert response.json()["detail"].startswith("本次未提交。")
