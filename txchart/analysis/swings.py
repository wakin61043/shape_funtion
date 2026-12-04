"""轉折點與 ATR：其他分析模組的基礎。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from ..models import Bar


@dataclass(frozen=True, slots=True)
class Pivot:
    index: int
    time: datetime
    price: float
    high: bool  # True = 轉折高點，False = 轉折低點

    @property
    def confirmed_at(self) -> int:  # 由呼叫端加上 right 參數使用
        return self.index


def atr(bars: Sequence[Bar], period: int = 14) -> list[float]:
    """簡單平均的 ATR；前 period-1 根用已有資料的平均。"""
    out: list[float] = []
    trs: list[float] = []
    for i, b in enumerate(bars):
        if i == 0:
            tr = b.high - b.low
        else:
            pc = bars[i - 1].close
            tr = max(b.high - b.low, abs(b.high - pc), abs(b.low - pc))
        trs.append(tr)
        window = trs[-period:]
        out.append(sum(window) / len(window))
    return out


def find_pivots(bars: Sequence[Bar], left: int = 5, right: int = 5) -> list[Pivot]:
    """左右各 left/right 根都比它低（高）的高點（低點）。需要右側 right 根才算確認。

    同價時以左邊較早出現者為準（左側嚴格大於、右側大於等於）。
    """
    pivots: list[Pivot] = []
    n = len(bars)
    for i in range(left, n - right):
        h, l = bars[i].high, bars[i].low
        if all(h > bars[j].high for j in range(i - left, i)) and all(h >= bars[j].high for j in range(i + 1, i + right + 1)):
            pivots.append(Pivot(i, bars[i].time, h, True))
        if all(l < bars[j].low for j in range(i - left, i)) and all(l <= bars[j].low for j in range(i + 1, i + right + 1)):
            pivots.append(Pivot(i, bars[i].time, l, False))
    pivots.sort(key=lambda p: (p.index, not p.high))
    return pivots


def alternate(pivots: Sequence[Pivot]) -> list[Pivot]:
    """整理成高低交錯的序列：連續同向的轉折只留最極端的那個。"""
    out: list[Pivot] = []
    for p in pivots:
        if out and out[-1].high == p.high:
            if (p.high and p.price > out[-1].price) or (not p.high and p.price < out[-1].price):
                out[-1] = p
        else:
            out.append(p)
    return out
