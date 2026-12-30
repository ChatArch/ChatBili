"""Personal Bilibili benefits. No shared download credentials are accepted."""

import secrets
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field

from chatbili.auth import user_cookie_path
from chatbili.battery import battery_balance, battery_quote, exchange_battery
from chatbili.coupons import CouponError, check_coupon
from chatbili.web.worker import Worker


class AccountInput(BaseModel):
    mid: int = Field(strict=True, gt=0)


class BatteryInput(AccountInput):
    amount: int = Field(strict=True, gt=0, le=999999999)


class ExchangeInput(BatteryInput):
    quote_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    agreed: bool = Field(strict=True)


def _session_version(path: Path) -> str:
    """Bind a quote to the QR cookie file that was atomically installed, never its contents."""
    try:
        stat = path.lstat()
    except OSError:
        return ""
    return f"{stat.st_dev}:{stat.st_ino}:{stat.st_mtime_ns}"


def benefits_router(worker: Worker, tokens_dir: Path, Reader, Writer) -> APIRouter:
    router = APIRouter(prefix="/api/bili-coupon")
    store = worker.store

    def personal_cookie(user: str) -> Path:
        return user_cookie_path(user, tokens_dir)

    worker.coupon_resolver = personal_cookie

    def status(user: str, mid: int, *, claim: bool = False, scheduled: bool = False) -> dict:
        try:
            data = worker.check_coupon(user, mid, scheduled=scheduled) if claim else None
            if not data:
                data = check_coupon(personal_cookie(user), expected_mid=mid)
        except CouponError as exc:
            raise HTTPException(409, str(exc)) from None
        plan = store.coupon_plan(user)
        return {**data, "plan": plan if plan and plan["mid"] == mid else None}

    @router.get("")
    def get_coupon(user: Reader, response: Response, mid: int = Query(gt=0)) -> dict:
        response.headers["Cache-Control"] = "private, no-store"
        return status(user, mid)

    @router.post("/claim")
    def claim_coupon(body: AccountInput, user: Writer) -> dict:
        return status(user, body.mid, claim=True)

    @router.put("/auto")
    def enable(body: AccountInput, user: Writer) -> dict:
        # Logout, a new QR session or disabling from another tab invalidates this request.
        attempt = object()
        with worker.coupon_settings_lock:
            worker.coupon_enabling[user] = attempt
        try:
            data = status(user, body.mid)
            if not data["annual"]:
                raise HTTPException(409, "请确认当前账号已开通年度大会员。")
            with worker.coupon_settings_lock:
                if worker.coupon_enabling.get(user) is not attempt:
                    raise HTTPException(409, "登录或计划已变更，请刷新后再试。")
                if data["plan"]:
                    return data
                store.set_coupon_plan(user, body.mid)
        finally:
            with worker.coupon_settings_lock:
                if worker.coupon_enabling.get(user) is attempt:
                    del worker.coupon_enabling[user]
        return status(user, body.mid, claim=True, scheduled=True)

    @router.delete("/auto")
    def disable(user: Writer) -> dict:
        with worker.coupon_settings_lock:
            worker.coupon_enabling.pop(user, None)
            store.set_coupon_plan(user, None)
        return {"ok": True}

    @router.get("/battery/balance")
    def get_balance(user: Reader, response: Response, mid: int = Query(gt=0)) -> dict:
        response.headers["Cache-Control"] = "private, no-store"
        try:
            return {"battery_balance": battery_balance(personal_cookie(user), expected_mid=mid)}
        except CouponError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.post("/battery/quote")
    def quote(body: BatteryInput, user: Writer, response: Response) -> dict:
        response.headers["Cache-Control"] = "private, no-store"
        path = personal_cookie(user)
        version = _session_version(path)
        try:
            data = battery_quote(path, expected_mid=body.mid, amount=body.amount)
        except CouponError as exc:
            raise HTTPException(409, str(exc)) from None
        if not version or version != _session_version(path):
            raise HTTPException(409, "登录已变更，请刷新后重新预估。")
        key = secrets.token_hex(16)
        if not store.offer_battery(user, f"{version}:{key}", data):
            raise HTTPException(409, "上笔兑换正在核对，请先查看 B 站记录，暂勿重复兑换。")
        return {**data, "quote_id": key}

    @router.post("/battery/exchange")
    def exchange(body: ExchangeInput, user: Writer, response: Response) -> dict:
        response.headers["Cache-Control"] = "private, no-store"
        if not body.agreed:
            raise HTTPException(400, "请阅读并同意 B 币兑换电池规则。")
        path = personal_cookie(user)
        version = _session_version(path)
        key = f"{version}:{body.quote_id}"
        data = store.reserve_battery(user, body.mid, body.amount, key)
        if not data:
            raise HTTPException(409, "报价已失效或已提交，请先核对钱包。")

        def still_valid() -> bool:
            return store.battery_active(user, key) and version == _session_version(path)

        try:
            result = exchange_battery(path, quote=data, still_valid=still_valid)
        except CouponError as exc:  # outcome after a submission is always verified or unverified
            store.discard_battery(user, key)
            raise HTTPException(409, "本次未提交。" + str(exc)) from None
        if result["state"] == "verified":
            store.discard_battery(user, key)
        return result

    return router
