"""Offline B-coin coupon checks through urllib's request and cookie handlers."""

import io
import json
import urllib.request
from email.message import Message
from urllib.parse import parse_qs
from urllib.response import addinfourl

import pytest

from chatbili.coupons import CouponError, check_coupon

NAV = "https://api.bilibili.com/x/web-interface/nav"
BAG = "https://api.bilibili.com/x/vip/privilege/my?platform=pc"
CLAIM = "https://api.bilibili.com/x/vip/privilege/receive"
READY = {"type": 1, "state": 0, "recive_state": 1, "next_receive_days": 29}
TAKEN = {"type": 1, "state": 1, "expire_time": 1900000000, "period_end_unix": 1900086400}


def nav(mid=42, **fields):
    return {"code": 0, "data": {"isLogin": True, "mid": mid, "vipStatus": 1, "vipType": 2, **fields}}


def bag(*rows, annual=True):
    return {"code": 0, "data": {"vip_is_annual": annual, "list": [{"type": 2, "state": 0}, *rows]}}


def cookies(path, user="alice", *, expires="", csrf=True):
    text = "# Netscape HTTP Cookie File\n"
    text += f".bilibili.com\tTRUE\t/\tTRUE\t{expires}\tSESSDATA\t{user}-session\n"
    if csrf:
        text += f".bilibili.com\tTRUE\t/\tFALSE\t\tbili_jct\t{user}+secret\n"
    path.write_text(text)
    return path


@pytest.fixture(autouse=True)
def http(monkeypatch):
    replies, requests = [], []

    def respond(handler, request):
        requests.append(request)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        headers = Message()
        if reply == "redirect":
            headers["Location"] = "https://example.org/alice-session"
        response = addinfourl(io.BytesIO(json.dumps(reply).encode()), headers, request.full_url,
                              302 if reply == "redirect" else 200)
        response.msg = "test"
        return response

    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", respond)
    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", respond)
    yield replies, requests
    assert not replies


@pytest.mark.parametrize("code,state", [(0, "claimed"), (69801, "received")])
def test_claim_only_type_one_and_verify_again(http, tmp_path, code, state):
    replies, requests = http
    replies.extend([nav(), bag(READY), {"code": code},
                    nav(wallet={"mid": 42, "coupon_balance": "5.00", "bcoin_balance": 99}), bag(TAKEN)])
    status = check_coupon(cookies(tmp_path / "a"), expected_mid=42, claim=True)
    assert status == {"mid": 42, "annual": True, "state": state, "balance": "5.00",
                      "expires_at": TAKEN["expire_time"], "next_at": TAKEN["period_end_unix"]}
    assert [r.full_url for r in requests] == [NAV, BAG, CLAIM, NAV, BAG]
    assert [r.get_method() for r in requests] == ["GET", "GET", "POST", "GET", "GET"]
    post = requests[2]
    assert post.get_header("Content-type") == "application/x-www-form-urlencoded"
    assert parse_qs(post.data.decode()) == {"type": ["1"], "platform": ["web"], "csrf": ["alice+secret"]}


@pytest.mark.parametrize("account,privileges", [
    (nav(vipStatus=0), bag(READY)), (nav(vipType=1), bag(READY)), (nav(), bag(READY, annual=False)),
    (nav(), bag()), (nav(), bag(READY, TAKEN)), (nav(), bag(dict(READY, recive_state=0))),
    (nav(), bag(dict(READY, state=2))), (nav(), bag(dict(READY, state=False))),
    (nav(), bag(dict(READY, type=True))),
])
def test_no_claim_on_ineligible_or_ambiguous_status(http, tmp_path, account, privileges):
    replies, requests = http
    replies.extend([account, privileges])
    assert check_coupon(cookies(tmp_path / "a"), expected_mid=42, claim=True)["state"] == "unavailable"
    assert [r.full_url for r in requests] == [NAV, BAG]


def test_read_only_and_already_claimed_keep_sessions_separate(http, tmp_path):
    replies, requests = http
    replies.extend([nav(wallet={"mid": 43, "coupon_balance": 9}), bag(READY), nav(43), bag(TAKEN)])
    alice = check_coupon(cookies(tmp_path / "a"), expected_mid=42)
    bob = check_coupon(cookies(tmp_path / "b", "bob"), expected_mid=43, claim=True)
    assert alice["state"] == "available" and alice["balance"] is None
    assert bob["state"] == "received"
    for req, user in zip(requests, ["alice", "alice", "bob", "bob"], strict=True):
        assert req.get_method() == "GET"
        assert set(req.get_header("Cookie").split("; ")) == {f"SESSDATA={user}-session", f"bili_jct={user}+secret"}
        assert user not in str((alice, bob))


@pytest.mark.parametrize("responses,reason", [
    ([nav(43)], "账号已变更"),
    ([nav(isLogin=False)], "扫码登录"),
    ([nav(), bag(READY), {"code": 0}, nav(43)], "账号已变更"),
    ([nav(), bag(READY), {"code": 0}, nav(), bag(READY)], "未确认到账"),
    ([nav(), bag(READY), {"code": 73319, "message": "alice-session"}], "安全验证"),
    ([nav(), bag(READY), TimeoutError("alice+secret")], "稍后刷新"),
    ([{"code": -101}], "扫码登录"),
    ([{"code": 69801, "message": "alice+secret"}], "69801"),
    ([{"code": False}], "响应异常"),
    (["redirect"], "稍后刷新"),
])
def test_errors_never_retry_or_expose_credentials(http, tmp_path, caplog, responses, reason):
    replies, _ = http
    replies.extend(responses)
    with pytest.raises(CouponError, match=reason) as exc:
        check_coupon(cookies(tmp_path / "a"), expected_mid=42, claim=True)
    assert "alice" not in str(exc.value) + caplog.text


def test_refuse_expired_session_symlink_and_missing_csrf(http, tmp_path):
    replies, requests = http
    link = tmp_path / "link"
    link.symlink_to(cookies(tmp_path / "a"))
    for path in (None, link, cookies(tmp_path / "expired", expires="1")):
        with pytest.raises(CouponError, match="扫码登录"):
            check_coupon(path, expected_mid=42, claim=True)
    replies.extend([nav(), bag(READY)])
    with pytest.raises(CouponError, match="扫码登录"):
        check_coupon(cookies(tmp_path / "b", csrf=False), expected_mid=42, claim=True)
    assert [r.full_url for r in requests] == [NAV, BAG]


def test_disabled_during_status_read_does_not_claim(http, tmp_path):
    replies, requests = http
    replies.extend([nav(), bag(READY)])
    with pytest.raises(CouponError, match="计划已变更"):
        check_coupon(cookies(tmp_path / "a"), expected_mid=42, claim=True, still_enabled=lambda: False)
    assert [r.full_url for r in requests] == [NAV, BAG]


def test_live_exchange_form_has_both_csrf_fields(http, tmp_path):
    from chatbili.coupons import _Session
    replies, requests = http
    replies.append({"code": 0})
    _Session(cookies(tmp_path / "a")).request(
        "https://api.live.bilibili.com/xlive/revenue/v1/order/createOrder", {"goods_num": 1},
        origin="https://link.bilibili.com")
    assert len(requests) == 1
    req = requests[0]
    assert req.get_header("Origin") == "https://link.bilibili.com"
    assert parse_qs(req.data.decode()) == {
        "csrf_token": ["alice+secret"], "csrf": ["alice+secret"], "goods_num": ["1"]}
