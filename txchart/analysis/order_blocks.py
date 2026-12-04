"""訂單塊（Order Block）。

多方訂單塊：收盤突破前一個已確認的轉折高點（結構突破 BOS）時，
在「前一個轉折低點到突破這根」之間，取最低的那根陰線，它的高低點就是訂單塊。
之後若有收盤跌破訂單塊低點即視為失效。空方訂單塊完全對稱。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..models import Bar
from .shapes import Box, Shape
from .swings import find_pivots


@dataclass(slots=True)
class OrderBlock:
    bullish: bool
    index: int  # 訂單塊那根 K 的位置
    bos_index: int  # 突破發生的位置
    top: float
    bottom: float
    broken_index: int | None = None
    touched: bool = False


def detect(bars: Sequence[Bar], swing: int = 5) -> list[OrderBlock]:
    pivots = find_pivots(bars, swing, swing)
    by_confirm: dict[int, list] = {}
    for p in pivots:
        by_confirm.setdefault(p.index + swing, []).append(p)

    blocks: list[OrderBlock] = []
    last_high = last_low = None  # 最近一個已確認的轉折高／低點
    used_high = used_low = None  # 已觸發過突破的轉折（每個轉折只觸發一次）

    for k, bar in enumerate(bars):
        for p in by_confirm.get(k, []):
            if p.high:
                last_high = p
            else:
                last_low = p

        # 更新既有訂單塊的狀態（不含本根剛產生的）
        for ob in blocks:
            if ob.broken_index is not None:
                continue
            if ob.bullish:
                if bar.close < ob.bottom:
                    ob.broken_index = k
                elif bar.low <= ob.top:
                    ob.touched = True
            else:
                if bar.close > ob.top:
                    ob.broken_index = k
                elif bar.high >= ob.bottom:
                    ob.touched = True

        if last_high is not None and last_high is not used_high and bar.close > last_high.price:
            used_high = last_high
            start = last_low.index if last_low is not None and last_low.index < k else last_high.index
            ob = _pick(bars, start, k, bearish_candle=True)
            if ob is not None:
                blocks.append(OrderBlock(True, ob, k, bars[ob].high, bars[ob].low))

        if last_low is not None and last_low is not used_low and bar.close < last_low.price:
            used_low = last_low
            start = last_high.index if last_high is not None and last_high.index < k else last_low.index
            ob = _pick(bars, start, k, bearish_candle=False)
            if ob is not None:
                blocks.append(OrderBlock(False, ob, k, bars[ob].high, bars[ob].low))
    return blocks


def _pick(bars: Sequence[Bar], start: int, end: int, bearish_candle: bool) -> int | None:
    """多方取區間內最低的陰線；空方取最高的陽線。找不到就用區間極值那根。"""
    rng = range(start, end + 1)
    if bearish_candle:
        cands = [i for i in rng if bars[i].close < bars[i].open]
        pool = cands or list(rng)
        return min(pool, key=lambda i: bars[i].low) if pool else None
    cands = [i for i in rng if bars[i].close > bars[i].open]
    pool = cands or list(rng)
    return max(pool, key=lambda i: bars[i].high) if pool else None


def shapes(bars: Sequence[Bar], swing: int = 5, max_each: int = 4, show_broken: bool = False) -> list[Shape]:
    out: list[Shape] = []
    blocks = detect(bars, swing)
    for bullish in (True, False):
        side = [b for b in blocks if b.bullish == bullish and (show_broken or b.broken_index is None)]
        for ob in side[-max_each:]:
            broken = ob.broken_index is not None
            out.append(
                Box(
                    start=bars[ob.index].time,
                    end=bars[ob.broken_index].time if broken else None,
                    top=ob.top,
                    bottom=ob.bottom,
                    style="ob-bull" if bullish else "ob-bear",
                    label=("多方OB" if bullish else "空方OB") + ("（已測試）" if ob.touched and not broken else ""),
                    faded=broken,
                )
            )
    return out
