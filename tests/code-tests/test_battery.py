"""Offline checks for B-coin coupon pricing and spending boundaries."""

import pytest

from chatbili import battery
from chatbili.coupons import CouponError


@pytest.fixture
def session(monkeypatch):
    class Session:
        wallet = {"mid": 42, "bcoin_balance": 5, "coupon_balance": 5}
        quote = {"gold": 5000, "common_bp": 5000, "ios_bp": 0}
        calls = []

        def account(self, expected_mid):
            assert expected_mid == 42
            self.calls.append("account")
            return {"mid": 42, "wallet": self.wallet}

        def read(self, url, *, origin):
            assert url.startswith(battery.REVENUE + "/wallet/bp2Gold?bp=5&t=")
            assert origin == battery.LIVE
            self.calls.append("quote")
            return self.quote

    obj = Session()
    monkeypatch.setattr(battery, "_Session", lambda path: obj)
    return obj


def test_live_quote_is_read_only(session):
    assert battery.battery_quote(None, expected_mid=42, amount=5) == {
        "amount": 5, "batteries": 50, "balance": "5", "mid": 42}
    assert session.calls == ["account", "quote"]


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


@pytest.mark.parametrize("changes", [{"gold": 4900}, {"ios_bp": 1}, {"ios_bp": None}, {"common_bp": 4999}])
def test_reject_mismatched_quote(session, changes):
    session.quote.update(changes)
    with pytest.raises(CouponError):
        battery.battery_quote(None, expected_mid=42, amount=5)
