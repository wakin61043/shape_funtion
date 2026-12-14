"""下單匣：00631L（元大台灣50正2）先買後賣的三個數字。只計算，不會下單。

1. 總金額：張數 × 價格的成交金額，加上買賣兩邊手續費與證交稅（以同價賣出估算）
2. 停利價：扣掉手續費與證交稅後，淨賺達到成交金額 2% 的最低價格
3. 停損價：連同手續費與證交稅，虧損剛好不超過成交金額 1% 的最低價格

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


def net(entry: int, exit_: int, lots: int) -> int:
    """先買後賣一趟的淨損益（元），已扣手續費與證交稅。"""
    buy, sell = entry * 10 * lots, exit_ * 10 * lots
    return sell - buy - fee(buy) - fee(sell) - tax(sell)


def quote(price: float, lots: int) -> dict:
    entry = round(float(price) * 100)
    lots = int(lots)
    if not 0 < entry < 1_000_000 or not 1 <= lots <= MAX_LOTS:
        raise ValueError("請輸入正確的價格與張數")
    amount = entry * 10 * lots
    costs = fee(amount) * 2 + tax(amount)

    goal = amount * TP_PCT / 100
    tp = entry
    while net(entry, tp, lots) < goal:
        tp = next_up(tp)

    limit = amount * SL_PCT / 100
    sl = entry
    while sl > 1 and -net(entry, next_down(sl), lots) <= limit:
        sl = next_down(sl)

    return {
        "total": amount + costs,
        "amount": amount,
        "costs": costs,
        "tp": tp / 100,
        "tp_net": net(entry, tp, lots),
        "sl": sl / 100,
        "sl_loss": -net(entry, sl, lots),
    }
