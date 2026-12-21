"""下單匣：00631L（元大台灣50正2）當沖的三個數字，做多（先買後賣）與做空（先賣後買）皆可。只計算，不會下單。

1. 總金額：張數 × 價格的成交金額，加上買賣兩邊手續費與證交稅（以同價沖銷估算）
2. 停利價：扣掉手續費與證交稅後，淨賺達到成交金額 2% 的價格（做多取最低、做空取最高）
3. 停損價：連同手續費與證交稅，虧損不超過成交金額 1% 的價格（離進場價最遠的那一檔）

價格一律以「分」為單位的整數（30.15 元 → 3015），金額以元為單位的整數，避免浮點誤差。
費率依 2026-11 制度：手續費 0.1425% × 2.8 折（買賣各收、無條件捨去、單筆最低 20 元）；
00631L 屬槓反 ETF，賣出證交稅 0.1%；ETF 跳動單位 50 元以下 0.01、以上 0.05。
"""

from __future__ import annotations

import math

FEE_RATE = 0.001425
DISCOUNT = 0.28  # 手續費 2.8 折
MIN_FEE = 20
TAX_RATE_PER_MILLE = 1  # 證交稅 0.1%
TP_PCT = 2.0
SL_PCT = 1.0
MAX_LOTS = 999


def tick(cents: int) -> int:
    return 1 if cents < 5000 else 5


def next_up(cents: int) -> int:
    t = tick(cents)
    return (cents // t + 1) * t


def next_down(cents: int) -> int:
    v = cents - 1
    t = tick(v)
    return v // t * t


def fee(amount: int) -> int:
    return max(MIN_FEE, math.floor(amount * FEE_RATE * DISCOUNT + 1e-9))


def tax(sell_amount: int) -> int:
    return sell_amount * TAX_RATE_PER_MILLE // 1000


def net(entry: int, exit_: int, lots: int, side: str = "long") -> int:
    """一趟當沖的淨損益（元），已扣手續費與證交稅。做多先買後賣、做空先賣後買，證交稅都在賣出那邊。"""
    buy, sell = (entry, exit_) if side == "long" else (exit_, entry)
    buy, sell = buy * 10 * lots, sell * 10 * lots
    return sell - buy - fee(buy) - fee(sell) - tax(sell)


def quote(price: float, lots: int, side: str = "long") -> dict:
    entry = round(float(price) * 100)
    lots = int(lots)
    if side not in ("long", "short"):
        raise ValueError("方向只能是做多或做空")
    if not 0 < entry < 1_000_000 or not 1 <= lots <= MAX_LOTS:
        raise ValueError("請輸入正確的價格與張數")
    amount = entry * 10 * lots
    costs = fee(amount) * 2 + tax(amount)
    # 做多：停利往上、停損往下；做空相反
    better, worse = (next_up, next_down) if side == "long" else (next_down, next_up)

    goal = amount * TP_PCT / 100
    tp = entry
    while net(entry, tp, lots, side) < goal:
        tp = better(tp)
        if tp <= 0:
            raise ValueError("價格太低，算不出停利價")

    limit = amount * SL_PCT / 100
    sl = entry
    while worse(sl) > 0 and -net(entry, worse(sl), lots, side) <= limit:
        sl = worse(sl)

    return {
        "side": side,
        "total": amount + costs,
        "amount": amount,
        "costs": costs,
        "tp": tp / 100,
        "tp_net": net(entry, tp, lots, side),
        "sl": sl / 100,
        "sl_loss": -net(entry, sl, lots, side),
    }
