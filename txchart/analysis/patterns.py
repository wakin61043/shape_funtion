"""經典型態：雙頂／雙底、頭肩頂／頭肩底。

以高低交錯的轉折序列為基礎，價格容許誤差用 ATR 倍數表示。
跌破（突破）頸線才算「成立」，之前標示為「成形中」。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..models import Bar
from .market import rnd
from .shapes import HLine, Marker, Polyline, Shape
from .swings import Pivot, alternate, atr, find_pivots


@dataclass(slots=True)
class Pattern:
    name: str
    bullish: bool
    points: list[Pivot]  # 型態的轉折點（依時間）
    neckline: tuple[Pivot, Pivot] | Pivot  # 雙頂底為單一點，頭肩為兩點
    confirmed_index: int | None


def _neck_price(neck, index: int) -> float:
    if isinstance(neck, Pivot):
        return neck.price
    a, b = neck
    if b.index == a.index:
        return a.price
    return a.price + (b.price - a.price) * (index - a.index) / (b.index - a.index)


def _confirm(bars: Sequence[Bar], neck, after: int, bullish: bool, max_wait: int) -> int | None:
    for j in range(after + 1, min(len(bars), after + 1 + max_wait)):
        level = _neck_price(neck, j)
        if (bullish and bars[j].close > level) or (not bullish and bars[j].close < level):
            return j
    return None


def detect(
    bars: Sequence[Bar],
    swing: int = 4,
    tolerance_atr: float = 0.8,
    min_depth_atr: float = 1.5,
    max_wait: int = 60,
) -> list[Pattern]:
    if len(bars) < swing * 2 + 5:
        return []
    a = atr(bars)
    seq = alternate(find_pivots(bars, swing, swing))
    found: list[Pattern] = []

    for i in range(len(seq) - 2):
        p1, mid, p2 = seq[i], seq[i + 1], seq[i + 2]
        unit = a[p2.index]
        tol, depth = unit * tolerance_atr, unit * min_depth_atr
        if abs(p1.price - p2.price) > tol or p2.index - p1.index < 5:
            continue
        if p1.high and min(p1.price, p2.price) - mid.price >= depth:
            c = _confirm(bars, mid, p2.index, False, max_wait)
            found.append(Pattern("雙頂", False, [p1, mid, p2], mid, c))
        elif not p1.high and mid.price - max(p1.price, p2.price) >= depth:
            c = _confirm(bars, mid, p2.index, True, max_wait)
            found.append(Pattern("雙底", True, [p1, mid, p2], mid, c))

    for i in range(len(seq) - 4):
        l_s, n1, head, n2, r_s = seq[i : i + 5]
        unit = a[r_s.index]
        tol = unit * tolerance_atr * 1.5
        if abs(l_s.price - r_s.price) > tol:
            continue
        if l_s.high:
            if head.price - max(l_s.price, r_s.price) < unit * 0.5:
                continue
            if min(l_s.price, r_s.price) - max(n1.price, n2.price) < unit * min_depth_atr * 0.5:
                continue
            c = _confirm(bars, (n1, n2), r_s.index, False, max_wait)
            found.append(Pattern("頭肩頂", False, [l_s, n1, head, n2, r_s], (n1, n2), c))
        else:
            if min(l_s.price, r_s.price) - head.price < unit * 0.5:
                continue
            if min(n1.price, n2.price) - max(l_s.price, r_s.price) < unit * min_depth_atr * 0.5:
                continue
            c = _confirm(bars, (n1, n2), r_s.index, True, max_wait)
            found.append(Pattern("頭肩底", True, [l_s, n1, head, n2, r_s], (n1, n2), c))

    return _non_overlapping(found)


def _non_overlapping(found: list[Pattern]) -> list[Pattern]:
    """同一段走勢只保留一個型態：越新的越優先，同時結束時頭肩優先於雙頂底。"""
    ranked = sorted(found, key=lambda p: (-p.points[-1].index, -len(p.points)))
    kept: list[Pattern] = []
    for p in ranked:
        a, b = p.points[0].index, p.points[-1].index
        if all(b < k.points[0].index or a > k.points[-1].index for k in kept):
            kept.append(p)
    kept.sort(key=lambda p: p.points[-1].index)
    return kept


def shapes(bars: Sequence[Bar], max_patterns: int = 4, **params) -> list[Shape]:
    out: list[Shape] = []
    for p in detect(bars, **params)[-max_patterns:]:
        style = "pat-bull" if p.bullish else "pat-bear"
        done = p.confirmed_index is not None
        out.append(Polyline([(x.time, x.price) for x in p.points], style, dashed=not done))
        last = p.points[-1]
        end_i = p.confirmed_index if done else min(len(bars) - 1, last.index + 20)
        if isinstance(p.neckline, Pivot):
            out.append(HLine(p.points[0].time, bars[end_i].time, p.neckline.price, style, "頸線", dashed=True))
        else:
            a, _ = p.neckline
            out.append(
                Polyline([(a.time, a.price), (bars[end_i].time, rnd(_neck_price(p.neckline, end_i)))], style, "頸線", dashed=True)
            )
        top = max(x.price for x in p.points)
        bottom = min(x.price for x in p.points)
        out.append(
            Marker(
                time=last.time,
                price=top if not p.bullish else bottom,
                above=not p.bullish,
                style=style,
                text=f"{p.name}{'成立' if done else '成形中'}",
            )
        )
    return out
