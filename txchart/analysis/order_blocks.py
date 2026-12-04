"""訂單塊（Order Block）。

多方訂單塊：收盤突破前一個已確認的轉折高點（結構突破 BOS）時，
在「前一個轉折低點到突破這根」之間，取最低的那根陰線，它的高低點就是訂單塊。
之後若有收盤跌破訂單塊低點即視為失效。空方訂單塊完全對稱。

改良（參考 Yousuf6273/smc-backtester、jwaang/auto-ict、Khaymat/pyvsmc 的定義，程式為本專案自行撰寫）：
* 位移過濾：從訂單塊到突破這段必須至少有一根實體 ≥ displacement_atr × ATR 的同向大 K，
  沒有「位移」的突破不算（設 0 關閉）。
* FVG 共振：這段推升若留下同向 FVG，標成「OB+FVG」。
* 破壞塊（Breaker Block）：訂單塊被收盤穿越後角色互換（多方 OB 變壓力、空方 OB 變支撐），
  直到收盤再穿回另一側為止。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..models import Bar
from .shapes import Box, Shape
from .swings import atr, find_pivots


@dataclass(slots=True)
class OrderBlock:
    bullish: bool
    index: int  # 訂單塊那根 K 的位置
    bos_index: int  # 突破發生的位置
    top: float
    bottom: float
    broken_index: int | None = None
    touched: bool = False
    fvg: bool = False  # 推升段有同向 FVG
    breaker_dead_index: int | None = None  # 破壞塊失效的位置


def _has_displacement(bars: Sequence[Bar], a: list[float], start: int, end: int, up: bool, mult: float) -> bool:
    if mult <= 0:
        return True
    for i in range(start, end + 1):
        body = bars[i].close - bars[i].open
        if (body if up else -body) >= mult * a[i]:
            return True
    return False


def _has_fvg(bars: Sequence[Bar], start: int, end: int, up: bool) -> bool:
    for i in range(max(start + 2, 2), end + 1):
        if up and bars[i].low > bars[i - 2].high:
            return True
        if not up and bars[i].high < bars[i - 2].low:
            return True
    return False


def detect(bars: Sequence[Bar], swing: int = 5, displacement_atr: float = 0.0) -> list[OrderBlock]:
    a = atr(bars)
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
                # 破壞塊：收盤再穿回另一側就失效
                if ob.breaker_dead_index is None and ob.broken_index < k:
                    if (ob.bullish and bar.close > ob.top) or (not ob.bullish and bar.close < ob.bottom):
                        ob.breaker_dead_index = k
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
            if ob is not None and _has_displacement(bars, a, ob + 1, k, True, displacement_atr):
                blocks.append(OrderBlock(True, ob, k, bars[ob].high, bars[ob].low, fvg=_has_fvg(bars, ob, k, True)))

        if last_low is not None and last_low is not used_low and bar.close < last_low.price:
            used_low = last_low
            start = last_high.index if last_high is not None and last_high.index < k else last_low.index
            ob = _pick(bars, start, k, bearish_candle=False)
            if ob is not None and _has_displacement(bars, a, ob + 1, k, False, displacement_atr):
                blocks.append(OrderBlock(False, ob, k, bars[ob].high, bars[ob].low, fvg=_has_fvg(bars, ob, k, False)))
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


def shapes(
    bars: Sequence[Bar],
    swing: int = 5,
    max_each: int = 4,
    show_broken: bool = False,
    displacement_atr: float = 1.0,
    show_breaker: bool = True,
) -> list[Shape]:
    out: list[Shape] = []
    blocks = detect(bars, swing, displacement_atr)
    for bullish in (True, False):
        side = [b for b in blocks if b.bullish == bullish and (show_broken or b.broken_index is None)]
        for ob in side[-max_each:]:
            broken = ob.broken_index is not None
            name = ("多方OB" if bullish else "空方OB") + ("+FVG" if ob.fvg else "")
            out.append(
                Box(
                    start=bars[ob.index].time,
                    end=bars[ob.broken_index].time if broken else None,
                    top=ob.top,
                    bottom=ob.bottom,
                    style="ob-bull" if bullish else "ob-bear",
                    label=name + ("（已測試）" if ob.touched and not broken else ""),
                    faded=broken,
                )
            )
    if show_breaker:
        for was_bull in (True, False):
            live = [b for b in blocks if b.bullish == was_bull and b.broken_index is not None and b.breaker_dead_index is None]
            for ob in live[-min(max_each, 2):]:  # 破壞塊每邊最多 2 個，避免畫面太亂
                # 多方 OB 被跌破 → 空方破壞塊（壓力）
                out.append(Box(bars[ob.broken_index].time, None, ob.top, ob.bottom,
                               "bb-bear" if was_bull else "bb-bull",
                               "破壞塊 壓力" if was_bull else "破壞塊 支撐"))
    return out
