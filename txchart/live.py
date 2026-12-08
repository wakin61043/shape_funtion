"""即時成交：富果 WebSocket trades 頻道（日盤＋夜盤同時訂閱），斷線自動重連。"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from .fugle_api import parse_epoch
from .sessions import session_of

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Trade:
    time: datetime
    price: float
    size: float
    symbol: str
    serial: int | None = None
    night: bool = False
    bid: float | None = None  # 成交當下的買一價／賣一價（判斷內外盤用）
    ask: float | None = None


def parse_trades_message(raw: str | bytes | dict) -> list[Trade]:
    """把 trades 頻道訊息轉成 Trade；非成交訊息或試撮訊息回傳空陣列。"""
    msg = json.loads(raw) if isinstance(raw, (str, bytes, bytearray)) else raw
    if msg.get("event") != "data" or msg.get("channel") != "trades":
        return []
    data = msg.get("data") or {}
    if data.get("isTrial"):
        return []
    ts_raw = data.get("time")
    if ts_raw is None:
        return []
    ts = parse_epoch(ts_raw)
    symbol = data.get("symbol", "")
    serial = data.get("serial")
    night = str(data.get("type", "")).endswith("_AH")
    out = []
    for t in data.get("trades") or []:
        price, size = t.get("price"), t.get("size")
        if not price or not size:
            continue
        bid, ask = t.get("bid"), t.get("ask")
        out.append(Trade(ts, float(price), float(size), symbol, serial, night,
                         float(bid) if bid else None, float(ask) if ask else None))
    return out


@dataclass(frozen=True, slots=True)
class Book:
    time: datetime
    bids: list  # [{"price":…, "size":…}, …] 最佳在前
    asks: list
    trial: bool = False


def parse_books_message(raw: str | bytes | dict) -> Book | None:
    """books 頻道（最佳五檔）。非五檔訊息回傳 None。"""
    msg = json.loads(raw) if isinstance(raw, (str, bytes, bytearray)) else raw
    if msg.get("event") != "data" or msg.get("channel") != "books":
        return None
    data = msg.get("data") or {}
    ts_raw = data.get("time")
    if ts_raw is None:
        return None
    return Book(parse_epoch(ts_raw), list(data.get("bids") or []), list(data.get("asks") or []), bool(data.get("isTrial")))


class SerialDeduper:
    """重連後可能重送舊訊息，依 (合約, 所屬盤別開盤時間, serial) 去重。

    serial 每一盤重新起算，所以用盤別開盤時間區隔。
    """

    def __init__(self):
        self._last: dict[tuple[str, datetime | None], int] = {}

    def accept(self, trade: Trade) -> bool:
        if trade.serial is None:
            return True
        win = session_of(trade.time)
        key = (trade.symbol, win.start if win else None)
        last = self._last.get(key)
        if last is not None and trade.serial <= last:
            return False
        self._last[key] = trade.serial
        return True

    def reset(self) -> None:
        self._last.clear()


class LiveFeed:
    """背景執行緒維持 WebSocket 連線；每筆成交呼叫 on_trade。

    on_connected 在每次（重新）連線並訂閱完成後呼叫，用來回補斷線期間的資料。
    """

    def __init__(
        self,
        api_key: str,
        symbol: str,
        on_trade: Callable[[Trade], None],
        on_connected: Callable[[], None] | None = None,
        max_backoff: float = 30.0,
        on_book: Callable[[Book], None] | None = None,
    ):
        self.api_key = api_key
        self.symbol = symbol
        self.on_trade = on_trade
        self.on_connected = on_connected
        self.on_book = on_book
        self.max_backoff = max_backoff
        self._stop = threading.Event()
        self._disconnected = threading.Event()
        self._thread: threading.Thread | None = None
        self._client = None
        self._dedup = SerialDeduper()
        self.connected = False

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="fugle-live", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._disconnected.set()
        if self._client is not None:
            try:
                self._client.disconnect()
            except Exception:  # noqa: BLE001
                pass

    # ---- 內部 -------------------------------------------------------------
    def _handle_message(self, raw) -> None:
        try:
            msg = json.loads(raw) if isinstance(raw, (str, bytes, bytearray)) else raw
            if msg.get("channel") == "books":
                book = parse_books_message(msg)
                if book and self.on_book:
                    self.on_book(book)
                return
            trades = parse_trades_message(msg)
        except Exception:  # noqa: BLE001
            log.exception("無法解析訊息：%r", raw)
            return
        for t in trades:
            if self._dedup.accept(t):
                self.on_trade(t)

    def _handle_disconnect(self, *args) -> None:
        log.warning("WebSocket 斷線：%s", args)
        self.connected = False
        self._disconnected.set()

    def _connect_once(self) -> None:
        from fugle_marketdata import WebSocketClient

        client = WebSocketClient(api_key=self.api_key).futopt
        client.on("message", self._handle_message)
        client.on("disconnect", self._handle_disconnect)
        client.on("error", lambda err: log.warning("WebSocket 錯誤：%s", err))
        self._disconnected.clear()
        client.connect()
        self._client = client
        for after_hours in (False, True):
            client.subscribe({"channel": "trades", "symbol": self.symbol, "afterHours": after_hours})
            if self.on_book:
                client.subscribe({"channel": "books", "symbol": self.symbol, "afterHours": after_hours})
        log.info("已訂閱 %s 即時成交與最佳五檔（日盤＋夜盤）", self.symbol)
        self.connected = True
        if self.on_connected:
            self.on_connected()

    def _run(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            try:
                self._connect_once()
                backoff = 1.0
                self._disconnected.wait()
            except Exception:  # noqa: BLE001
                log.exception("WebSocket 連線失敗")
            if self._stop.is_set():
                break
            log.info("%.0f 秒後重新連線", backoff)
            time.sleep(backoff)
            backoff = min(backoff * 2, self.max_backoff)
