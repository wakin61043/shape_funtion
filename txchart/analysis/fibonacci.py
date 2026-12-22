"""斐波那契回撤：在最近 lookback 根內找最高點與最低點，依先後決定波段方向。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..models import Bar
from .market import fmt, rnd
from .shapes import HLine, Polyline, Shape

RETRACEMENTS = (0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0)
EXTENSIONS = (1.272, 1.618)


@dataclass(slots=True)
class FibLeg:
    start: int  # 波段起點 index
    end: int  # 波段終點 index
    up: bool  # True = 上升波段（低點在前）
    levels: list[tuple[float, float]]  # (比例, 價格)


def levels(bars: Sequence[Bar], lookback: int = 120, extensions: bool = False) -> FibLeg | None:
    """上升波段：0 在高點、1 在低點，回撤往下算；下降波段相反。延伸位落在波段起點之外。"""
    window = list(bars[-lookback:])
    if len(window) < 3:
        return None
    offset = len(bars) - len(window)
    hi = max(range(len(window)), key=lambda i: window[i].high)
    lo = min(range(len(window)), key=lambda i: window[i].low)
    high, low = window[hi].high, window[lo].low
    span = high - low
    if hi == lo or span <= 0:
        return None
    up = lo < hi
    ratios = RETRACEMENTS + (EXTENSIONS if extensions else ())
    lv = [(r, high - r * span) if up else (r, low + r * span) for r in ratios]
    start, end = (lo, hi) if up else (hi, lo)
    return FibLeg(offset + start, offset + end, up, lv)


def shapes(bars: Sequence[Bar], lookback: int = 120, extensions: bool = False) -> list[Shape]:
    leg = levels(bars, lookback, extensions)
    if leg is None:
        return []
    s, e = bars[leg.start], bars[leg.end]
    t0 = s.time
    out: list[Shape] = [
        Polyline([(t0, s.low if leg.up else s.high), (e.time, e.high if leg.up else e.low)], "fib-leg", dashed=True)
    ]
    for r, price in leg.levels:
        style = "fib-key" if r in (0.5, 0.618) else "fib"
        out.append(HLine(t0, None, rnd(price), style, f"{r:g}  {fmt(price)}", dashed=r > 1))
    return out
