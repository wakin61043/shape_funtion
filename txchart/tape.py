"""最佳五檔與成交明細：保存最新一筆委託簿與最近的逐筆成交，給右側欄位顯示。

資料來源：富果 WebSocket books 頻道（五檔）與 trades 頻道（成交，含當下的買一／賣一價）。
程式剛開時用 REST intraday/trades 補最近的成交，五檔則等第一則 books 訊息。
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .sessions import TAIPEI, TX_SCHEDULE, Schedule, session_of

MAX_TRADES = 200  # 伺服器保留的筆數；前端最多顯示 100 筆

Listener = Callable[[str, Any], None]


def _hms(ts: datetime) -> str:
    return ts.astimezone(TAIPEI).strftime("%H:%M:%S")


def trade_side(price: float, bid: float | None, ask: float | None) -> int:
    """外盤（成交在賣價，主動買）= 1；內盤（成交在買價，主動賣）= -1；無法判斷 = 0。"""
    if ask and price >= ask:
        return 1
    if bid and price <= bid:
        return -1
    return 0


def _levels(raw: Any) -> list[list[float]]:
    out = []
    for lv in raw or []:
        try:
            price, size = float(lv.get("price") or 0), float(lv.get("size") or 0)
        except (AttributeError, TypeError, ValueError):
            continue
        if price and size:
            out.append([price, size])
    return out[:5]


@dataclass(frozen=True, slots=True)
class Quote:
    """最新一筆可成交的五檔，給模擬下單撮合。"""

    time: datetime
    bids: list[list[float]]
    asks: list[list[float]]
    received: float  # 收到時的 time.monotonic()，判斷是不是太舊


class MarketTape:
    def __init__(self, max_trades: int = MAX_TRADES, schedule: Schedule = TX_SCHEDULE):
        self.schedule = schedule
        self._lock = threading.Lock()
        self._book: dict[str, Any] | None = None
        self._quote: Quote | None = None
        self._trades: deque[dict[str, Any]] = deque(maxlen=max_trades)
        self._seen: deque[tuple] = deque(maxlen=max_trades * 2)
        self._listeners: list[Listener] = []

    def subscribe(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def _emit(self, kind: str, payload: Any) -> None:
        for fn in self._listeners:
            fn(kind, payload)

    # ---- 寫入 ---------------------------------------------------------------
    def set_book(self, ts: datetime, bids: Any, asks: Any, trial: bool = False) -> None:
        book = {"t": _hms(ts), "bids": _levels(bids), "asks": _levels(asks), "trial": bool(trial)}
        with self._lock:
            self._book = book
            self._quote = None if trial else Quote(ts, book["bids"], book["asks"], time.monotonic())
        self._emit("book", book)

    def _make(self, ts, price, size, bid, ask, serial, night) -> tuple[tuple | None, dict]:
        key = None
        if serial is not None:
            win = session_of(ts, self.schedule)
            key = (win.start if win else None, bool(night), int(serial))
        row = {"t": _hms(ts), "p": float(price), "q": float(size), "s": trade_side(float(price), bid, ask)}
        return key, row

    def add_trade(self, ts: datetime, price: float, size: float, bid: float | None = None,
                  ask: float | None = None, serial: int | None = None, night: bool = False) -> None:
        key, row = self._make(ts, price, size, bid, ask, serial, night)
        with self._lock:
            if key is not None:
                if key in self._seen:
                    return
                self._seen.append(key)
            self._trades.append(row)
        self._emit("trade", row)

    def backfill(self, items: list[dict[str, Any]]) -> int:
        """補入 REST 抓回的成交（舊→新）。只在還沒收到任何即時成交時整批放入，避免順序錯亂。"""
        with self._lock:
            if self._trades:
                return 0
            for it in items:
                key, row = self._make(it["time"], it["price"], it["size"], it.get("bid"), it.get("ask"),
                                      it.get("serial"), it.get("night", False))
                if key is not None:
                    if key in self._seen:
                        continue
                    self._seen.append(key)
                self._trades.append(row)
            n = len(self._trades)
        if n:
            self._emit("reset", None)
        return n

    # ---- 讀取 ---------------------------------------------------------------
    def quote(self) -> Quote | None:
        """最新五檔；還沒收到或正在試撮時為 None。"""
        with self._lock:
            return self._quote

    def snapshot(self, limit: int = 100) -> dict[str, Any]:
        with self._lock:
            trades = list(self._trades)[-limit:]
            return {"book": self._book, "trades": trades[::-1]}  # 新的在前
