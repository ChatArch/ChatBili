"""Personal Bilibili benefits. No shared download credentials are accepted."""

from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field

from chatbili.auth import user_cookie_path
from chatbili.battery import battery_quote
from chatbili.coupons import CouponError, check_coupon
from chatbili.web.worker import Worker


class AccountInput(BaseModel):
    mid: int = Field(strict=True, gt=0)


class BatteryInput(AccountInput):
    amount: int = Field(strict=True, gt=0, le=999999999)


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

    @router.post("/battery/quote")
    def quote(body: BatteryInput, user: Writer) -> dict:
        try:
            return battery_quote(personal_cookie(user), expected_mid=body.mid, amount=body.amount)
        except CouponError as exc:
            raise HTTPException(409, str(exc)) from None

    return router
