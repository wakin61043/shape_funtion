"""支撐壓力區：把轉折點依價格聚類，觸及次數越多的區間越重要。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..models import Bar
from .market import rnd
from .shapes import Box, Shape
from .swings import atr, find_pivots


@dataclass(slots=True)
class Zone:
    top: float
    bottom: float
    touches: int
    first_index: int
    last_index: int

    @property
    def mid(self) -> float:
        return (self.top + self.bottom) / 2


def detect(
    bars: Sequence[Bar],
    swing: int = 5,
    lookback: int = 400,
    tolerance_atr: float = 0.6,
    min_touches: int = 2,
    max_zones: int = 5,
) -> list[Zone]:
    window = list(bars[-lookback:])
    if len(window) < swing * 2 + 2:
        return []
    offset = len(bars) - len(window)
    tol = atr(window)[-1] * tolerance_atr
    pivots = sorted(find_pivots(window, swing, swing), key=lambda p: p.price)

    clusters: list[list] = []
    for p in pivots:
        # 以群內平均價比較，避免一路串接把整段價格都併成一區
        if clusters and abs(p.price - sum(x.price for x in clusters[-1]) / len(clusters[-1])) <= tol:
            clusters[-1].append(p)
        else:
            clusters.append([p])

    zones: list[Zone] = []
    for c in clusters:
        if len(c) < min_touches:
            continue
        top, bottom = max(p.price for p in c), min(p.price for p in c)
        pad = max(0.0, tol / 2 - (top - bottom) / 2)  # 區間至少有 tol 的厚度
        zones.append(
            Zone(top + pad, bottom - pad, len(c), offset + min(p.index for p in c), offset + max(p.index for p in c))
        )
    # 相鄰區間若重疊就合併
    zones.sort(key=lambda z: z.bottom)
    merged: list[Zone] = []
    for z in zones:
        if merged and z.bottom <= merged[-1].top:
            m = merged[-1]
            m.top = max(m.top, z.top)
            m.touches += z.touches
            m.first_index = min(m.first_index, z.first_index)
            m.last_index = max(m.last_index, z.last_index)
        else:
            merged.append(z)
    zones = merged
    # 先取觸及次數多的，同次數取離現價近的
    last = bars[-1].close
    zones.sort(key=lambda z: (-z.touches, abs(z.mid - last)))
    return sorted(zones[:max_zones], key=lambda z: z.mid)


def shapes(bars: Sequence[Bar], **params) -> list[Shape]:
    if not bars:
        return []
    last = bars[-1].close
    out: list[Shape] = []
    for z in detect(bars, **params):
        resistance = z.mid > last
        out.append(
            Box(
                start=bars[z.first_index].time,
                end=None,
                top=rnd(z.top),
                bottom=rnd(z.bottom),
                style="sr-res" if resistance else "sr-sup",
                label=f"{'壓力' if resistance else '支撐'} ×{z.touches}",
            )
        )
    return out
