"""即時成交：富果 WebSocket trades／books 頻道（指數為 indices），斷線自動重連。"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from .fugle_api import parse_epoch
from .sessions import TAIPEI, TX_SCHEDULE, Schedule, current_session, session_of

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
    if msg.get("event") == "data" and msg.get("channel") == "indices":
        return _parse_index(msg.get("data") or {})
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
    # 期貨、選擇權一則訊息有多筆（trades 陣列）；股票一則一筆，價量直接放在外層
    for t in data.get("trades") or ([data] if "price" in data else []):
        price, size = t.get("price"), t.get("size")
        if not price or not size:
            continue
        bid, ask = t.get("bid"), t.get("ask")
        out.append(Trade(ts, float(price), float(size), symbol, serial, night,
                         float(bid) if bid else None, float(ask) if ask else None))
    return out


def _parse_index(data: dict) -> list[Trade]:
    """指數沒有成交量，用量為 0 的「成交」更新 K 棒。"""
    if not data.get("index") or data.get("time") is None:
        return []
    return [Trade(parse_epoch(data["time"]), float(data["index"]), 0.0, data.get("symbol", ""))]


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

    def __init__(self, schedule: Schedule = TX_SCHEDULE):
        self.schedule = schedule
        self._last: dict[tuple[str, datetime | None], int] = {}

    def accept(self, trade: Trade) -> bool:
        if trade.serial is None:
            return True
        win = session_of(trade.time, self.schedule)
        key = (trade.symbol, win.start if win else None)
        last = self._last.get(key)
        if last is not None and trade.serial <= last:
            return False
        self._last[key] = trade.serial
        return True

    def reset(self) -> None:
        self._last.clear()


# 盤中超過這麼久沒收到任何訊息（成交或五檔），視為連線已經「假活著」，主動重連
STALE_SECONDS = 30.0
# 其他商品可能好幾分鐘沒有成交，沒訊息不代表斷線：改成定時 ping（富果會回 pong），連 pong 都沒有才重連
QUIET_STALE_SECONDS = 90.0
# 連線加登入最多等這麼久
CONNECT_SECONDS = 20.0
PING_SECONDS = 25.0


def connect_client(client, stop: threading.Event, timeout: float = CONNECT_SECONDS) -> None:
    """連線並登入，失敗或逾時丟例外。

    富果套件的 connect() 用空迴圈等登入結果；網路不通、連線根本沒建立時永遠等不到，會卡住不返回，
    之後就再也不會重連。所以放到另一個執行緒跑，連不上時替它填入失敗結果，讓它結束。
    """
    from fugle_marketdata.websocket.client import AuthenticationState

    closed, done = threading.Event(), threading.Event()
    errors: list[Exception] = []
    client.on("disconnect", lambda *a: closed.set())

    def run() -> None:
        try:
            client.connect()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            done.set()

    threading.Thread(target=run, name="fugle-connect", daemon=True).start()
    deadline = time.monotonic() + timeout
    reason = None
    while not done.wait(0.05):
        if reason is None:
            reason = ("已停止" if stop.is_set() else "連線沒有建立" if closed.is_set()
                      else "連線逾時" if time.monotonic() > deadline else None)
        if reason is not None:
            client.error = ConnectionError(reason)
            client.auth_status = AuthenticationState.UNAUTHENTICATED
    if reason is None and not errors:
        return
    try:
        client.disconnect()  # 放棄的當下可能剛好連上了；富果限制同時連線數，一定要關掉
    except Exception:  # noqa: BLE001
        pass
    raise ConnectionError(reason) if reason is not None else errors[0]


class LiveFeed:
    """背景執行緒維持 WebSocket 連線；每筆成交呼叫 on_trade。

    on_connected 在每次（重新）連線並訂閱完成後呼叫，用來回補斷線期間的資料。
    盤中若連線沒斷、卻超過 STALE_SECONDS 沒有任何訊息（例如日盤轉夜盤後富果沒再推送），
    會主動斷線重連並重新訂閱，重連後的 on_connected 會把漏掉的 K 棒補回來。
    """

    def __init__(
        self,
        api_key: str,
        symbol: str,
        on_trade: Callable[[Trade], None],
        on_connected: Callable[[], None] | None = None,
        max_backoff: float = 30.0,
        on_book: Callable[[Book], None] | None = None,
        market: str = "futopt",
        subscriptions: list[dict] | None = None,
        schedule: Schedule = TX_SCHEDULE,
        quiet: bool = False,
    ):
        """market：futopt（期貨、選擇權）或 stock；subscriptions 沒給就是日盤＋夜盤的 trades、books。

        quiet：成交可能很冷清的商品，用 ping 確認連線，不因為沒成交就重連。
        """
        self.api_key = api_key
        self.symbol = symbol
        self.on_trade = on_trade
        self.on_connected = on_connected
        self.on_book = on_book
        self.max_backoff = max_backoff
        self._stop = threading.Event()
        self._disconnected = threading.Event()
        self._thread: threading.Thread | None = None
        self._client = None  # 已經連上的連線
        self._current = None  # 目前這條連線（含正在連的），用來分辨是誰斷線
        self.market = market
        self.schedule = schedule
        self.quiet = quiet
        self._subscriptions = subscriptions
        self._dedup = SerialDeduper(schedule)
        self.connected = False
        self.stale_seconds = QUIET_STALE_SECONDS if quiet else STALE_SECONDS
        self._last_message = time.monotonic()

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
        self._last_message = time.monotonic()
        try:
            msg = json.loads(raw) if isinstance(raw, (str, bytes, bytearray)) else raw
            if msg.get("channel") == "books":
                book = parse_books_message(msg)
                if book and self.on_book:
                    self.on_book(book)
                return
            if msg.get("event") == "error":
                log.warning("富果 WebSocket 回報錯誤（%s）：%s", self.symbol, msg.get("data"))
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

        client = getattr(WebSocketClient(api_key=self.api_key), self.market)
        client.on("message", self._handle_message)
        # 只理會目前這條連線的斷線事件；主動丟掉的舊連線晚到的斷線通知不能把新連線一起判死
        client.on("disconnect", lambda *a: self._handle_disconnect(*a) if self._current is client else None)
        client.on("error", lambda err: log.warning("WebSocket 錯誤：%s", err))
        self._current = client
        self._disconnected.clear()
        self._last_message = time.monotonic()
        connect_client(client, self._stop)
        self._client = client
        if self._stop.is_set():  # 連線途中商品就切走了：_run 會把這條連線關掉
            return
        for sub in self._subs():
            client.subscribe(sub)
        log.info("已訂閱 %s 即時行情", self.symbol)
        self.connected = True
        if self.on_connected:
            self.on_connected()

    def _subs(self) -> list[dict]:
        if self._subscriptions is not None:
            return self._subscriptions
        channels = ("trades", "books") if self.on_book else ("trades",)
        nights = (False, True) if self.schedule.has_night else (False,)
        return [{"channel": c, "symbol": self.symbol, "afterHours": ah} for ah in nights for c in channels]

    def _session_start(self) -> datetime | None:
        win = session_of(datetime.now(TAIPEI), self.schedule)
        return win.start if win else None

    def is_stale(self, now: float | None = None) -> bool:
        """盤中且太久沒收到訊息。休市時本來就不會有訊息，不算。"""
        if current_session(None, self.schedule) is None:
            return False
        now = time.monotonic() if now is None else now
        return now - self._last_message > self.stale_seconds

    def _wait_until_dead(self, poll: float = 5.0) -> None:
        """等到斷線；盤中太久沒訊息時主動斷線，讓外層重連。

        quiet 的商品換盤（例如隔天開盤、日盤轉夜盤）時也重連一次，確保訂閱在新的一盤有效。
        """
        opened = self._session_start() if self.quiet else None
        last_ping = time.monotonic()
        while not self._disconnected.wait(poll):
            if self._stop.is_set():
                return
            new_session = False
            if self.quiet:
                start = self._session_start()
                new_session, opened = start is not None and start != opened, start or opened
                if time.monotonic() - last_ping >= PING_SECONDS and self._client is not None:
                    last_ping = time.monotonic()
                    try:
                        self._client.ping("")
                    except Exception:  # noqa: BLE001（連線已經壞了，等逾時重連）
                        log.debug("ping 失敗", exc_info=True)
            if new_session or self.is_stale():
                if new_session:
                    log.info("%s 開盤，重新連線並重新訂閱", self.symbol)
                else:
                    log.warning("盤中已 %.0f 秒沒收到 %s 的任何訊息，重新連線並重新訂閱",
                                time.monotonic() - self._last_message, self.symbol)
                self.connected = False
                client = self._client
                self._client = None
                try:
                    if client is not None:
                        client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
                return

    def _run(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            try:
                self._connect_once()
                backoff = 1.0
                self._wait_until_dead()
            except ConnectionError as exc:  # 網路不通：一直重試，不用每次印出整串錯誤
                log.warning("WebSocket 連線失敗：%s", exc)
            except Exception:  # noqa: BLE001
                log.exception("WebSocket 連線失敗")
            self._close_client()  # 沒連成或已斷的那條要關乾淨，富果限制同時連線數
            if self._stop.is_set():
                break
            log.info("%.0f 秒後重新連線", backoff)
            self._stop.wait(backoff)
            backoff = min(backoff * 2, self.max_backoff)

    def _close_client(self) -> None:
        self.connected = False
        client, self._client = self._client, None
        try:
            if client is not None:
                client.disconnect()
        except Exception:  # noqa: BLE001
            pass
