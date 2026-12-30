"""Offline checks for B-coin coupon pricing and spending boundaries."""

import pytest

from chatbili import battery
from chatbili.coupons import CouponError


def live_wallet(balance, gold):
    return {"gold": gold, "need_use_new_bp": True, "common_bp": balance * 1000,
            "ios_bp": 0, "new_bp": str(balance)}


@pytest.fixture
def session(monkeypatch):
    class Session:
        wallet = {"mid": 42, "bcoin_balance": 5, "coupon_balance": 5}
        live = live_wallet(5, 0)
        after = {"mid": 42, "bcoin_balance": 4, "coupon_balance": 4}
        live_after = live_wallet(4, 1000)
        uid = 42
        room_id = 0
        quote = {}
        order = None
        timeout = False
        stale_reads = 0
        calls = []

        def account(self, expected_mid):
            assert expected_mid == 42
            self.calls.append("account")
            wallet = self.after if self.order and not self.stale_reads else self.wallet
            return {"mid": 42, "wallet": wallet}

        def read(self, url, *, origin):
            assert origin == battery.LIVE
            if url == battery.CENTER + "/get_user_info":
                self.calls.append("user")
                return {"uid": self.uid}
            if url == battery.CENTER + "/live_info":
                self.calls.append("room")
                return {"room_id": self.room_id}
            if url.startswith(battery.REVENUE + "/wallet/myWallet?"):
                self.calls.append("live")
                if self.order and self.stale_reads:
                    self.stale_reads -= 1
                    return self.live
                return self.live_after if self.order else self.live
            assert url.startswith(battery.REVENUE + "/wallet/bp2Gold?bp=") and "&t=" in url
            units = int(url.split("?bp=")[1].split("&")[0]) * 1000
            self.calls.append("quote")
            return {"gold": units, "common_bp": units, "ios_bp": 0, **self.quote}

        def request(self, url, form, *, origin):
            assert origin == battery.LIVE
            assert url == "https://api.live.bilibili.com/xlive/revenue/v1/order/createOrder"
            assert self.order is None, "an exchange must never submit a second order"
            self.order = dict(form)
            self.calls.append("submit")
            if self.timeout:
                raise CouponError("请求超时")
            return {"code": 0, "data": {"order_id": "private-order"}}

    obj = Session()
    monkeypatch.setattr(battery, "_Session", lambda path: obj)
    monkeypatch.setattr(battery.time, "sleep", lambda seconds: None)
    return obj


def test_live_quote_is_read_only(session):
    session.live["gold"] = 3200
    assert battery.battery_quote(None, expected_mid=42, amount=5) == {
        "amount": 5, "batteries": 50, "balance": "5", "mid": 42, "battery_balance": 32}
    assert session.calls == ["account", "quote", "live"]


@pytest.mark.parametrize("amount", [0, -1, True, 1.5, "5", 10**9])
def test_reject_invalid_amounts(session, amount):
    with pytest.raises(CouponError):
        battery.battery_quote(None, expected_mid=42, amount=amount)
    assert not session.calls


@pytest.mark.parametrize("changes", [
    {"mid": 41}, {"coupon_balance": "4.99"}, {"bcoin_balance": "5.01"},
    {"bcoin_balance": "nan"}, {"bcoin_balance": None}, {"coupon_balance": "Infinity"},
])
def test_reject_other_funds_insufficient_or_unknown_wallet(session, changes):
    session.wallet.update(changes)
    with pytest.raises(CouponError):
        battery.battery_quote(None, expected_mid=42, amount=5)
    assert session.calls == ["account"]


@pytest.mark.parametrize("changes", [
    {"gold": 4900}, {"ios_bp": 1}, {"ios_bp": None}, {"ios_bp": False}, {"common_bp": 4999},
])
def test_reject_mismatched_quote(session, changes):
    session.quote.update(changes)
    with pytest.raises(CouponError):
        battery.battery_quote(None, expected_mid=42, amount=5)


@pytest.fixture
def quote(session):
    preview = battery.battery_quote(None, expected_mid=42, amount=1)
    session.calls.clear()
    return preview


@pytest.mark.parametrize("stale_reads", [0, 2])
def test_one_coupon_for_ten_batteries_verifies_both_wallets(session, quote, stale_reads):
    session.stale_reads = stale_reads

    def confirm():
        session.calls.append("confirm")
        return True

    result = battery.exchange_battery(None, quote=quote, still_valid=confirm)
    assert session.calls == (["user", "room", "account", "quote", "live", "confirm", "submit"]
                             + ["account", "live"] * (1 + stale_reads))
    assert session.order == {
        "platform": "pc", "context_type": 11, "context_id": 1,
        "goods_id": 1, "goods_type": 2, "goods_num": 1,
        "pay_bp": 1000, "common_bp": 1000, "ios_bp": 0,
    }
    assert result == {"state": "verified", "mid": 42, "amount": 1, "batteries": 10,
                      "balance": "4", "battery_balance": 10}
    # Reusing an old preview after settlement must fail even if 4 coupons are left.
    with pytest.raises(CouponError):
        battery.exchange_battery(None, quote=quote, still_valid=lambda: True)
    assert session.calls.count("submit") == 1


def test_spend_remaining_coupons_with_existing_batteries(session):
    session.live["gold"] = 700
    session.room_id = 234
    preview = battery.battery_quote(None, expected_mid=42, amount=5)
    session.after.update(bcoin_balance=0, coupon_balance=0)
    session.live_after = live_wallet(0, 5700)
    result = battery.exchange_battery(None, quote=preview, still_valid=lambda: True)
    assert result["state"] == "verified" and result["balance"] == "0"
    assert result["battery_balance"] == 57 and result["batteries"] == 50
    assert session.order["context_id"] == 234 and session.order["goods_num"] == 5
    assert session.order["pay_bp"] == session.order["common_bp"] == 5000


@pytest.mark.parametrize("changes", [
    {"uid": 43}, {"room_id": None}, {"room_id": -1},
    {"wallet": {"mid": 43, "bcoin_balance": 5, "coupon_balance": 5}},
    {"wallet": {"mid": 42, "bcoin_balance": 0, "coupon_balance": 0}},
    {"wallet": {"mid": 42, "bcoin_balance": 6, "coupon_balance": 5}},
    {"quote": {"ios_bp": 1}}, {"quote": {"common_bp": 500}}, {"quote": {"gold": 2000}},
    {"live": dict(live_wallet(5, 0), ios_bp=1000)}, {"live": dict(live_wallet(5, 0), ios_bp=False)},
    {"live": dict(live_wallet(5, 0), common_bp=6000)},
    {"live": dict(live_wallet(5, 0), new_bp="4")},
    {"live": dict(live_wallet(5, 0), need_use_new_bp=False)},
    {"live": live_wallet(5, -100)}, {"live": live_wallet(5, 100)}, {"live": live_wallet(5, 99)},
])
def test_recheck_before_spending_rejects_account_funding_or_price_changes(session, quote, changes):
    for name, value in changes.items():
        setattr(session, name, value)
    with pytest.raises(CouponError):
        battery.exchange_battery(None, quote=quote, still_valid=lambda: True)
    assert session.order is None


def test_confirmation_invalidated_during_recheck(session, quote):
    with pytest.raises(CouponError):
        battery.exchange_battery(None, quote=quote, still_valid=lambda: False)
    assert session.order is None
    assert session.calls[-1] == "live"


@pytest.mark.parametrize("remaining,gold,timeout", [
    (4, 0, False), (4, 1100, False), (4, 1001, False), (5, 1000, False), (3, 1000, False), (4, 1000, True),
])
def test_ambiguous_payment_retries_only_reads(session, quote, remaining, gold, timeout):
    session.timeout = timeout
    session.after.update(bcoin_balance=remaining, coupon_balance=remaining)
    session.live_after = live_wallet(remaining, gold)
    result = battery.exchange_battery(None, quote=quote, still_valid=lambda: True)
    assert result["state"] == "unverified" and "勿重复" in result["message"]
    assert "private-order" not in str(result)
    assert session.calls[session.calls.index("submit"):] == ["submit"] + ["account", "live"] * 3


def test_balance_checks_live_uid_and_units(monkeypatch):
    class Session:
        def read(self, url, *, origin):
            assert url == battery.CENTER + "/get_user_info" and origin == battery.LIVE
            return {"uid": 42, "gold": 1000}

    monkeypatch.setattr(battery, "_Session", lambda path: Session())
    assert battery.battery_balance(None, expected_mid=42) == 10
    with pytest.raises(CouponError):
        battery.battery_balance(None, expected_mid=43)
