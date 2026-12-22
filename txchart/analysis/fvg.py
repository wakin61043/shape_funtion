"""公平價值缺口 FVG（Fair Value Gap）與反轉缺口 IFVG。

三根 K：第三根低點高於第一根高點 → 多方缺口 [K1 高, K3 低]；
第三根高點低於第一根低點 → 空方缺口 [K3 高, K1 低]。第三根收盤才知道。

之後的狀態（概念整理自 joshyattridge/smart-money-concepts、Khaymat/pyvsmc、
Yousuf6273/smc-backtester、jwaang/auto-ict、cayao2012/ICT-bot，程式為本專案自行撰寫）：

* 影線進入缺口 → 部分回補，剩餘未補的部分縮小顯示。
* 影線穿過整個缺口、但收盤沒有 → 完全回補，缺口消失。
* 收盤穿過整個缺口 → 反轉成 IFVG：多方缺口變壓力、空方缺口變支撐。
  IFVG 之後若收盤再穿回另一側就失效。
* CE（Consequent Encroachment）＝缺口 50% 位置。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..models import Bar
from .market import rnd
from .shapes import Box, HLine, Shape
from .swings import atr


@dataclass(slots=True)
class Gap:
    bullish: bool
    index: int  # 第三根（形成缺口、可確認）的位置
    top: float
    bottom: float
    remaining: float  # 未回補部分的邊界（多方缺口＝剩餘上緣，空方＝剩餘下緣）
    filled_index: int | None = None
    inverted_index: int | None = None  # 轉成 IFVG 的位置
    dead_index: int | None = None  # IFVG 失效的位置

    @property
    def ce(self) -> float:
        return (self.top + self.bottom) / 2


def detect(bars: Sequence[Bar], min_size_atr: float = 0.0, merge: bool = False) -> list[Gap]:
    a = atr(bars)
    gaps: list[Gap] = []
    for k in range(2, len(bars)):
        bar = bars[k]
        # 先更新既有缺口
        for g in gaps:
            if g.dead_index is not None or g.filled_index is not None:
                continue
            if g.inverted_index is None:
                if g.bullish:
                    if bar.close < g.bottom:
                        g.inverted_index = k
                    elif bar.low <= g.bottom:
                        g.filled_index = k
                    elif bar.low < g.remaining:
                        g.remaining = bar.low
                else:
                    if bar.close > g.top:
                        g.inverted_index = k
                    elif bar.high >= g.top:
                        g.filled_index = k
                    elif bar.high > g.remaining:
                        g.remaining = bar.high
            else:  # IFVG：方向相反，收盤再穿回去就失效
                if g.bullish and bar.close > g.top:
                    g.dead_index = k
                elif not g.bullish and bar.close < g.bottom:
                    g.dead_index = k

        b1 = bars[k - 2]
        min_size = a[k] * min_size_atr
        new: Gap | None = None
        if bar.low > b1.high and bar.low - b1.high >= min_size:
            new = Gap(True, k, bar.low, b1.high, bar.low)
        elif bar.high < b1.low and b1.low - bar.high >= min_size:
            new = Gap(False, k, b1.low, bar.high, bar.high)
        if new is None:
            continue
        prev = gaps[-1] if gaps else None
        if (merge and prev is not None and prev.index == k - 1 and prev.bullish == new.bullish
                and prev.filled_index is None and prev.inverted_index is None):
            prev.index = k
            prev.top = max(prev.top, new.top)
            prev.bottom = min(prev.bottom, new.bottom)
            prev.remaining = prev.top if prev.bullish else prev.bottom
            continue
        gaps.append(new)
    return gaps


def shapes(
    bars: Sequence[Bar],
    min_size_atr: float = 0.3,
    max_each: int = 3,
    show_ce: bool = True,
    show_ifvg: bool = True,
    merge: bool = True,
) -> list[Shape]:
    gaps = detect(bars, min_size_atr, merge)
    out: list[Shape] = []
    for bullish in (True, False):
        active = [g for g in gaps if g.bullish == bullish and g.filled_index is None and g.inverted_index is None]
        for g in active[-max_each:]:
            start = bars[g.index - 1].time  # 從中間那根（位移 K）開始畫
            top, bottom = (g.remaining, g.bottom) if bullish else (g.top, g.remaining)
            partial = (top - bottom) < (g.top - g.bottom) - 1e-9
            out.append(Box(start, None, top, bottom, "fvg-bull" if bullish else "fvg-bear",
                           ("多方FVG" if bullish else "空方FVG") + ("（部分回補）" if partial else "")))
            if show_ce:
                out.append(HLine(start, None, rnd(g.ce), "fvg-ce", "", dashed=True))
    if show_ifvg:
        for was_bull in (True, False):
            inv = [g for g in gaps if g.bullish == was_bull and g.inverted_index is not None and g.dead_index is None]
            for g in inv[-max_each:]:
                # 多方缺口被跌破 → 空方 IFVG（壓力）
                out.append(Box(bars[g.inverted_index].time, None, g.top, g.bottom,
                               "ifvg-bear" if was_bull else "ifvg-bull",
                               "IFVG 壓力" if was_bull else "IFVG 支撐"))
    return out
