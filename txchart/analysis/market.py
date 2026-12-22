"""分析當下的商品資訊（交易時段、價格小數位）。

分析模組的介面是 shapes(bars, **params)，不帶商品；多數模組也不需要。需要切盤別或顯示價格的模組
從這裡取得目前商品的設定，analysis.run(..., market=...) 會在計算期間套用。沒有套用時就是台指期。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime

from ..sessions import TX_SCHEDULE, Schedule, SessionWindow


@dataclass(frozen=True, slots=True)
class Market:
    schedule: Schedule = TX_SCHEDULE
    decimals: int = 0  # 報價的小數位


_current: ContextVar[Market] = ContextVar("market", default=Market())


@contextmanager
def use(market: Market | None) -> Iterator[None]:
    token = _current.set(market or Market())
    try:
        yield
    finally:
        _current.reset(token)


def session_of(dt: datetime) -> SessionWindow | None:
    return _current.get().schedule.session_of(dt)


def session_key(dt: datetime) -> datetime:
    """同一盤的 K 棒有相同的鍵（該盤開盤時間）；不在交易時段的（日週月 K 標在 00:00）各自一組。"""
    win = session_of(dt)
    return win.start if win else dt


def rnd(price: float) -> float:
    """計算出來的價位（均價、比例）四捨五入到比報價多一位小數。"""
    return round(price, _current.get().decimals + 1)


def fmt(price: float) -> str:
    return f"{price:,.{_current.get().decimals}f}"
