"""流動性：等高／等低（EQH/EQL）、流動性掃蕩、前一盤高低點。

* 等高／等低：已確認的轉折高（低）點彼此相差不到 tolerance_atr × ATR，就歸成一組，
  代表上方（下方）堆積停損單。之後有 K 棒影線超過這組的最高（最低）價即「被掃」。
  （分組方式參考 joshyattridge/smart-money-concepts 的 liquidity()，
  ATR 容許差參考 Yousuf6273/smc-backtester；程式為本專案自行撰寫）
* 掃蕩：影線穿過最近一個已確認轉折點，收盤卻回到原本那一側（假突破）。
  每個轉折點只算一次。（定義同 Khaymat/pyvsmc、Yousuf6273/smc-backtester）
* 前一盤高低：台指期日盤、夜盤各算一盤，畫出上一盤的最高與最低價。
  （對應 joshyattridge 的 previous_high_low，改成依台指期盤別切）
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from ..models import Bar
from ..sessions import session_of
from .shapes import HLine, Marker, Shape
from .swings import Pivot, atr, find_pivots


@dataclass(slots=True)
class Pool:
    high: bool  # True = 等高（買方流動性在上），False = 等低
    members: list[Pivot] = field(default_factory=list)
    confirmed: int = 0  # 第二個成員被確認的位置（這組成立的時間）
    swept_index: int | None = None

    @property
    def level(self) -> float:
        prices = [p.price for p in self.members]
        return max(prices) if self.high else min(prices)


@dataclass(slots=True)
class Sweep:
    index: int
    swing: Pivot
    high: bool  # True = 掃高點


def detect(bars: Sequence[Bar], swing: int = 3, tolerance_atr: float = 0.25) -> tuple[list[Pool], list[Sweep]]:
    a = atr(bars)
    by_confirm: dict[int, list[Pivot]] = {}
    for p in find_pivots(bars, swing, swing):
        by_confirm.setdefault(p.index + swing, []).append(p)

    pools: list[Pool] = []
    open_pivots: dict[bool, list[Pivot]] = {True: [], False: []}  # 尚未被觸及的轉折
    sweeps: list[Sweep] = []
    last: dict[bool, Pivot | None] = {True: None, False: None}
    swept_ids: set[int] = set()

    for k, bar in enumerate(bars):
        # 1. 既有的等高／等低被掃
        for pool in pools:
            if pool.swept_index is None and k > pool.confirmed:
                if (pool.high and bar.high > pool.level) or (not pool.high and bar.low < pool.level):
                    pool.swept_index = k
        # 2. 單一轉折被掃（影線過、收盤回來）
        for hi in (True, False):
            p = last[hi]
            if p is None or id(p) in swept_ids:
                continue
            if hi and bar.high > p.price:
                swept_ids.add(id(p))
                if bar.close < p.price:
                    sweeps.append(Sweep(k, p, True))
            elif not hi and bar.low < p.price:
                swept_ids.add(id(p))
                if bar.close > p.price:
                    sweeps.append(Sweep(k, p, False))
        # 已被價格明顯越過（超過容許差）的轉折不能再組成等高／等低
        tol = a[k] * tolerance_atr
        open_pivots[True] = [p for p in open_pivots[True] if bar.high <= p.price + tol]
        open_pivots[False] = [p for p in open_pivots[False] if bar.low >= p.price - tol]
        # 3. 新確認的轉折：找價位相近、尚未失效的組或轉折
        for p in by_confirm.get(k, []):
            last[p.high] = p
            joined = False
            for pool in reversed(pools):
                if pool.high == p.high and pool.swept_index is None and abs(pool.level - p.price) <= tol:
                    pool.members.append(p)
                    joined = True
                    break
            if not joined:
                for q in reversed(open_pivots[p.high]):
                    if abs(q.price - p.price) <= tol:
                        pools.append(Pool(p.high, [q, p], k))
                        open_pivots[p.high].remove(q)
                        joined = True
                        break
            if not joined:
                open_pivots[p.high].append(p)
    return pools, sweeps


def session_levels(bars: Sequence[Bar]) -> tuple[Bar, float, float] | None:
    """回傳（本盤第一根, 上一盤最高, 上一盤最低）。"""
    groups: list[list[Bar]] = []
    last_start = None
    for b in bars:
        win = session_of(b.time)
        start = win.start if win else None
        if not groups or start != last_start:
            groups.append([])
            last_start = start
        groups[-1].append(b)
    if len(groups) < 2:
        return None
    prev, cur = groups[-2], groups[-1]
    return cur[0], max(b.high for b in prev), min(b.low for b in prev)


def shapes(
    bars: Sequence[Bar],
    swing: int = 3,
    tolerance_atr: float = 0.25,
    max_levels: int = 4,
    show_sweeps: bool = True,
    show_session: bool = True,
) -> list[Shape]:
    out: list[Shape] = []
    if not bars:
        return out
    pools, sweeps = detect(bars, swing, tolerance_atr)
    for hi in (True, False):
        side = [p for p in pools if p.high == hi]
        live = [p for p in side if p.swept_index is None][-max_levels:]
        for p in live:
            out.append(HLine(p.members[0].time, None, p.level, "liq-eqh" if hi else "liq-eql",
                             f"{'等高 EQH' if hi else '等低 EQL'} ×{len(p.members)}", dashed=True))
        taken = [p for p in side if p.swept_index is not None][-2:]
        for p in taken:
            out.append(HLine(p.members[0].time, bars[p.swept_index].time, p.level,
                             "liq-taken", "已掃" + ("EQH" if hi else "EQL"), dashed=True))
    if show_sweeps:
        for s in sweeps[-8:]:
            b = bars[s.index]
            out.append(Marker(b.time, b.high if s.high else b.low, s.high, "liq-sweep-high" if s.high else "liq-sweep-low",
                              "掃高" if s.high else "掃低"))
    if show_session:
        lv = session_levels(bars)
        if lv is not None:
            first, hi_p, lo_p = lv
            out.append(HLine(first.time, None, hi_p, "liq-session", f"前盤高 {hi_p:,.0f}"))
            out.append(HLine(first.time, None, lo_p, "liq-session", f"前盤低 {lo_p:,.0f}"))
    return out
