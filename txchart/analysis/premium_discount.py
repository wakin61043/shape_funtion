"""溢價／折價區與 OTE（最佳進場區）。

交易區間（dealing range）＝最近一段已確認的波段：最後一個已確認的轉折高點與轉折低點。
若之後價格已經超出（例如創新高還沒形成新轉折），就以目前極值延伸區間。

* 區間上半部＝溢價區（偏空看），下半部＝折價區（偏多看），50% 為平衡價（EQ）。
* OTE：波段回撤 61.8%～78.6%，70.5% 為甜蜜點。上升波段看回落到 OTE，下降波段看反彈到 OTE。

（概念整理自 Khaymat/pyvsmc 的 zones、Yousuf6273/smc-backtester 的 premium/discount 與 OTE、
MoAbdullahi/smc-backtest 與 jwaang/auto-ict 的 OTE 62–79%；程式為本專案自行撰寫）
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..models import Bar
from .market import fmt, rnd
from .shapes import Box, HLine, Shape
from .swings import alternate, find_pivots


@dataclass(slots=True)
class DealingRange:
    start: int  # 波段起點 index
    end: int  # 波段終點（極值）index
    up: bool  # True = 上升波段（低點→高點）
    high: float
    low: float

    def retrace(self, r: float) -> float:
        """回撤比例 r 對應的價格（上升波段從高點往下算）。"""
        span = self.high - self.low
        return self.high - r * span if self.up else self.low + r * span


def dealing_range(bars: Sequence[Bar], swing: int = 5) -> DealingRange | None:
    n = len(bars)
    pivots = [p for p in find_pivots(bars, swing, swing) if p.index + swing < n]  # 只用已確認的
    seq = alternate(pivots)
    if len(seq) < 2:
        return None
    a, b = seq[-2], seq[-1]
    up = b.high  # 最後一個轉折是高點 → 低→高的上升波段
    lo_p, hi_p = (a, b) if up else (b, a)
    high, low = hi_p.price, lo_p.price
    start, end = a.index, b.index
    # 之後若已突破波段終點，延伸到目前極值；若反向跌破（漲破）波段起點，改成從終點起算的反向波段
    for i in range(b.index + 1, n):
        bar = bars[i]
        if up:
            if bar.high > high:
                high, end = bar.high, i
            elif bar.low < low:
                up, start, low, end = False, end, bar.low, i
        else:
            if bar.low < low:
                low, end = bar.low, i
            elif bar.high > high:
                up, start, high, end = True, end, bar.high, i
    if high <= low:
        return None
    return DealingRange(start, end, up, high, low)


def shapes(bars: Sequence[Bar], swing: int = 5, show_pd: bool = True, show_ote: bool = True) -> list[Shape]:
    dr = dealing_range(bars, swing)
    if dr is None:
        return []
    out: list[Shape] = []
    t0 = bars[dr.start].time
    eq = (dr.high + dr.low) / 2
    if show_pd:
        out.append(Box(t0, None, dr.high, eq, "pd-premium", "溢價區"))
        out.append(Box(t0, None, eq, dr.low, "pd-discount", "折價區"))
        out.append(HLine(t0, None, rnd(eq), "pd-eq", f"EQ {fmt(eq)}", dashed=True))
    if show_ote:
        a, b = dr.retrace(0.618), dr.retrace(0.786)
        out.append(Box(bars[dr.end].time, None, max(a, b), min(a, b), "pd-ote",
                       "OTE 多（回落買區）" if dr.up else "OTE 空（反彈賣區）"))
        sweet = dr.retrace(0.705)
        out.append(HLine(bars[dr.end].time, None, rnd(sweet), "pd-ote-line", f"0.705  {fmt(sweet)}", dashed=True))
    return out
