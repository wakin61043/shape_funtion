"""K 線資料結構。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime


@dataclass(slots=True)
class Bar:
    """一根 K 棒。time 為該根 K 的起始時間（台北時區、tz-aware）。"""

    time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    def copy(self) -> "Bar":
        return replace(self)

    def merge(self, other: "Bar") -> None:
        """把時間較晚的 other 併進來（other 不早於自己）。"""
        self.high = max(self.high, other.high)
        self.low = min(self.low, other.low)
        self.close = other.close
        self.volume += other.volume

    def apply_trade(self, price: float, size: float) -> None:
        self.high = max(self.high, price)
        self.low = min(self.low, price)
        self.close = price
        self.volume += size
