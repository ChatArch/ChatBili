"""Read-only quotes for Bilibili Live battery exchange."""

import time
from pathlib import Path

from chatbili.coupons import CouponError, _amount, _Session

LIVE = "https://link.bilibili.com"
REVENUE = "https://api.live.bilibili.com/xlive/revenue/v1"


def battery_quote(path: Path | None, *, expected_mid: int, amount: int) -> dict:
    """Validate a whole B-coin coupon amount and read the PC exchange breakdown."""
    if type(amount) is not int or not 1 <= amount <= 999999999:
        raise CouponError("请输入正整数券额。")
    session = _Session(path)
    wallet = session.account(expected_mid).get("wallet")
    if not isinstance(wallet, dict) or wallet.get("mid") != expected_mid:
        raise CouponError("无法确认 B 币钱包所属账号。")
    coupons = _amount(wallet.get("coupon_balance"))
    total = _amount(wallet.get("bcoin_balance"))
    if coupons is None or total is None:
        raise CouponError("无法确认可用券额，请刷新后再试。")
    if coupons < amount:
        raise CouponError("B 币券不足，已停止。")
    if total != coupons:
        raise CouponError("钱包并非全额 B 币券，已停止。")
    quote = session.read(f"{REVENUE}/wallet/bp2Gold?bp={amount}&t={int(time.time() * 1000)}", origin=LIVE)
    # Both common_bp and gold are expressed in thousandths of a B-coin.
    # The PC client displays 100 gold units as one battery.
    units = amount * 1000
    if (quote.get("gold") != units or quote.get("common_bp") != units or quote.get("ios_bp") != 0):
        raise CouponError("电池报价不符或涉及 iOS 余额，已停止。")
    return {"mid": expected_mid, "amount": amount, "batteries": units // 100, "balance": str(coupons)}
