"""Annual VIP B-coin coupons. Only the current web user's QR session is valid."""

from __future__ import annotations

import http.client
import http.cookiejar
import json
import urllib.parse
import urllib.request
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path

from chatbili.auth import NAV_URL
from chatbili.native import USER_AGENT

ACCOUNT = "https://account.bilibili.com"
PRIVILEGES = "https://api.bilibili.com/x/vip/privilege/my?platform=pc"
RECEIVE = "https://api.bilibili.com/x/vip/privilege/receive"
LOGIN_REQUIRED = "请先在 ChatBili 重新扫码登录 B 站。"


class CouponError(RuntimeError):
    """Safe to display. Never propagate request bodies, URLs or upstream messages."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class _Session:
    """One snapshot of a QR session for all calls in a single operation."""

    def __init__(self, path: Path | None):
        if not path or path.is_symlink() or not path.is_file():
            raise CouponError(LOGIN_REQUIRED)
        jar = http.cookiejar.MozillaCookieJar(str(path))
        try:
            jar.load(ignore_discard=True)
        except (OSError, ValueError):
            raise CouponError(LOGIN_REQUIRED) from None
        cookies = {c.name: c.value for c in jar if c.domain.lstrip(".") == "bilibili.com"}
        if not cookies.get("SESSDATA"):
            raise CouponError(LOGIN_REQUIRED)
        self._csrf = cookies.get("bili_jct")
        self._http = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPCookieProcessor(jar))

    def request(self, url: str, form: dict | None = None, *, origin: str = ACCOUNT) -> dict:
        data = None
        if form is not None:
            if not self._csrf:
                raise CouponError(LOGIN_REQUIRED)
            fields = {**form, "csrf": self._csrf}
            if url.startswith("https://api.live.bilibili.com/"):
                fields["csrf_token"] = self._csrf
            data = urllib.parse.urlencode(fields).encode("ascii")
        req = urllib.request.Request(url, data=data, headers={
            "User-Agent": USER_AGENT, "Origin": origin, "Referer": origin + "/",
        })
        try:
            with self._http.open(req, timeout=10) as response:
                payload = json.load(response)
        except (OSError, ValueError, http.client.HTTPException):
            raise CouponError("暂时无法确认 B 站返回的状态，请稍后刷新。") from None
        if not isinstance(payload, dict) or type(payload.get("code")) is not int:
            raise CouponError("B 站响应异常，请稍后刷新。")
        code = payload["code"]
        if code in (-101, -111):
            raise CouponError(LOGIN_REQUIRED)
        if code in (73319, -352):
            raise CouponError("请前往 B 站卡券包完成安全验证。")
        if code and not (url == RECEIVE and code == 69801):
            raise CouponError(f"B 站未能处理请求（{code}），请稍后刷新。")
        return payload

    def read(self, url: str, *, origin: str = ACCOUNT) -> dict:
        data = self.request(url, origin=origin).get("data")
        if not isinstance(data, dict):
            raise CouponError("B 站返回的数据不完整，请稍后刷新。")
        return data

    def account(self, expected_mid: int) -> dict:
        nav = self.read(NAV_URL)
        if not nav.get("isLogin") or not nav.get("mid"):
            raise CouponError(LOGIN_REQUIRED)
        if nav["mid"] != expected_mid:
            raise CouponError("B 站登录账号已变更，请刷新后重新确认。")
        return nav


def _timestamp(value) -> int:
    return value if type(value) is int and 0 < value < 10**11 else 0


def _amount(value) -> Decimal | None:
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and 0 <= amount < 10**9 else None


def _inspect(session: _Session, mid: int) -> dict:
    nav = session.account(mid)
    wallet = nav.get("wallet")
    balance = _amount(wallet.get("coupon_balance")) if isinstance(wallet, dict) and wallet.get("mid") == mid else None
    data = session.read(PRIVILEGES)
    rows = data.get("list")
    if not isinstance(rows, list):
        raise CouponError("B 站未返回卡券列表，请稍后刷新。")
    coupons = [r for r in rows if isinstance(r, dict) and type(r.get("type")) is int and r["type"] == 1]
    coupon = coupons[0] if len(coupons) == 1 else {}
    annual = nav.get("vipStatus") == 1 and nav.get("vipType") == 2 and data.get("vip_is_annual") is True
    state = "unavailable"
    if type(coupon.get("state")) is int:
        if coupon["state"] == 1:
            state = "received"
        elif annual and coupon["state"] == 0 and coupon.get("recive_state", 1) == 1:
            state = "available"
    return {
        "mid": mid, "state": state, "annual": annual,
        "balance": str(balance) if balance is not None else None,
        "expires_at": _timestamp(coupon.get("expire_time")),
        "next_at": _timestamp(coupon.get("period_end_unix")) if state == "received" else 0,
    }


def check_coupon(path: Path | None, *, expected_mid: int, claim: bool = False,
                 still_enabled: Callable[[], bool] | None = None) -> dict:
    """Read or claim type 1 only. A successful POST alone does not prove receipt."""
    session = _Session(path)
    status = _inspect(session, expected_mid)
    if not claim or status["state"] != "available":
        return status
    if still_enabled is not None and not still_enabled():
        raise CouponError("自动领取计划已变更。")
    result = session.request(RECEIVE, {"type": 1, "platform": "web"})
    status = _inspect(session, expected_mid)
    if status["state"] != "received":
        raise CouponError("尚未确认到账，请稍后刷新卡券状态。")
    if result["code"] == 0:
        status["state"] = "claimed"
    return status
