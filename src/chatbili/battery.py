"""Manual, pre-quoted B-coin coupon exchanges for the signed-in Live account."""

import time
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

from chatbili.coupons import CouponError, _amount, _Session

LIVE = "https://link.bilibili.com"
REVENUE = "https://api.live.bilibili.com/xlive/revenue/v1"
CENTER = "https://api.live.bilibili.com/xlive/web-ucenter/user"
WALLET = REVENUE + "/wallet/myWallet?need_bp=1&need_metal=1&platform=pc&bp_with_decimal=1&ios_bp_afford_party=1"
BP_UNITS = 1000
BATTERY_UNITS = 100


def battery_balance(path: Path | None, *, expected_mid: int) -> int:
    """Display the current PC Live balance even when no coupons are available."""
    info = _Session(path).read(CENTER + "/get_user_info", origin=LIVE)
    gold = info.get("gold")
    if info.get("uid") != expected_mid or type(gold) is not int or gold < 0:
        raise CouponError("暂时无法确认直播电池余额。")
    return gold // BATTERY_UNITS


def _coupons(session: _Session, mid: int) -> Decimal:
    wallet = session.account(mid).get("wallet")
    if not isinstance(wallet, dict) or wallet.get("mid") != mid:
        raise CouponError("无法确认 B 币钱包所属账号。")
    coupons = _amount(wallet.get("coupon_balance"))
    total = _amount(wallet.get("bcoin_balance"))
    if coupons is None or total is None:
        raise CouponError("无法确认可用券额，请刷新后再试。")
    if total != coupons:
        raise CouponError("钱包并非全额 B 币券，已停止。")
    return coupons


def _units_match(data: dict, key: str, expected: int | Decimal) -> bool:
    return type(data.get(key)) is int and data[key] == expected


def _live_gold(session: _Session, coupons: Decimal) -> int:
    wallet = session.read(WALLET, origin=LIVE)
    gold = wallet.get("gold")
    if (type(gold) is not int or gold < 0 or gold % BATTERY_UNITS
            or wallet.get("need_use_new_bp") is not True
            or not _units_match(wallet, "ios_bp", 0)
            or not _units_match(wallet, "common_bp", coupons * BP_UNITS)
            or _amount(wallet.get("new_bp")) != coupons):
        raise CouponError("直播钱包与券余额不一致或包含 iOS 余额，已停止。")
    return gold


def _quote(session: _Session, mid: int, amount: int) -> dict:
    coupons = _coupons(session, mid)
    if coupons < amount:
        raise CouponError("B 币券不足，已停止。")
    quote = session.read(f"{REVENUE}/wallet/bp2Gold?bp={amount}&t={int(time.time() * 1000)}", origin=LIVE)
    units = amount * BP_UNITS
    if not (_units_match(quote, "gold", units) and _units_match(quote, "common_bp", units)
            and _units_match(quote, "ios_bp", 0)):
        raise CouponError("电池报价不符或涉及 iOS 余额，已停止。")
    gold = _live_gold(session, coupons)
    return {"mid": mid, "amount": amount, "batteries": units // BATTERY_UNITS,
            "balance": str(coupons), "battery_balance": gold // BATTERY_UNITS}


def battery_quote(path: Path | None, *, expected_mid: int, amount: int) -> dict:
    """Read both wallets and the PC price. No payment is submitted."""
    if type(amount) is not int or not 1 <= amount <= 999999999:
        raise CouponError("请输入正整数券额。")
    return _quote(_Session(path), expected_mid, amount)


def exchange_battery(path: Path | None, *, quote: dict, still_valid: Callable[[], bool]) -> dict:
    """Submit a single previously authorized PC exchange. Only reads can be retried."""
    mid, amount = quote["mid"], quote["amount"]
    if type(amount) is not int or not 1 <= amount <= 999999999:
        raise CouponError("请输入正整数券额。")
    session = _Session(path)
    if session.read(CENTER + "/get_user_info", origin=LIVE).get("uid") != mid:
        raise CouponError("直播账号不一致，已停止。")
    room_id = session.read(CENTER + "/live_info", origin=LIVE).get("room_id")
    if type(room_id) is not int or room_id < 0:
        raise CouponError("无法确认直播中心信息，已停止。")
    current = _quote(session, mid, amount)
    if any(quote.get(k) != v for k, v in current.items()) or not still_valid():
        raise CouponError("报价已过期，或账号、余额有变化，请重新预估。")

    # Live's B-coin-only shop counts whole B-coins in goods_num, thousandths in pay_bp.
    # No cash order, automatic top-up, or retry on an ambiguous response.
    units = amount * BP_UNITS
    form = {"platform": "pc", "context_id": room_id or 1, "context_type": 11,
            "goods_id": 1, "goods_type": 2, "goods_num": amount,
            "pay_bp": units, "common_bp": units, "ios_bp": 0}
    problem = ""
    try:
        session.request(REVENUE + "/order/createOrder", form, origin=LIVE)
    except CouponError as exc:
        problem = str(exc)
    expected = Decimal(current["balance"]) - amount
    batteries = current["battery_balance"] + current["batteries"]
    for delay in (0, 1, 2):
        if delay:
            time.sleep(delay)
        try:
            remaining = _coupons(session, mid)
            gold = _live_gold(session, remaining)
        except CouponError:
            continue
        if not problem and remaining == expected and gold // BATTERY_UNITS == batteries:
            return {**current, "state": "verified", "balance": str(remaining), "battery_balance": batteries}
    return {"state": "unverified",
            "message": problem + "尚未确认扣券和电池到账，请先到 B 站核对记录，勿重复兑换。"}
