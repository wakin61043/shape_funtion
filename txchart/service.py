"""資料服務：組合近月判斷、歷史回補、即時成交與 K 線倉庫，並處理換月。

看盤程式（步驟二）只需要：
    svc = MarketDataService(api_key)
    svc.store.subscribe(lambda tf, bar, is_new: ...)
    svc.start()
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime

from .contracts import DISPLAY_SYMBOL, SETTLEMENT_CUTOFF, Contract, pick_front_month
from .fugle_api import FugleGateway
from .daily_history import load_daily_history
from .intraday_history import load_intraday_history
from .history import fetch_today, load_minutes
from .live import Book, LiveFeed, Trade
from .sessions import TAIPEI, TIMEFRAMES, Session, bucket_start, current_session
from .store import CandleStore
from .tape import MarketTape

log = logging.getLogger(__name__)


def session_label() -> str:
    sess = current_session()
    return sess.value if sess else "closed"


def resolve_front_month(gw: FugleGateway, now: datetime | None = None) -> Contract:
    tickers = gw.tickers("TXF", Session.DAY)
    if not tickers:
        tickers = gw.tickers("TXF", Session.NIGHT)
    return pick_front_month(tickers, now)


class MarketDataService:
    def __init__(self, api_key: str, history_days: int = 20, gateway: FugleGateway | None = None):
        self.api_key = api_key
        self.history_days = history_days
        self.gw = gateway or FugleGateway(api_key)
        self.store = CandleStore(TIMEFRAMES)
        self.tape = MarketTape()  # 最佳五檔與成交明細
        self.contract: Contract | None = None
        self._feed: LiveFeed | None = None
        self._lock = threading.Lock()
        self._buffer: list[Trade] | None = None
        self._stop = threading.Event()
        self._roll_thread: threading.Thread | None = None
        self._daily_thread: threading.Thread | None = None

    # ---- 生命週期 ---------------------------------------------------------
    def start(self) -> None:
        self._load_contract()
        if self._daily_thread is None:
            # 日週月 K 與近兩年分 K 的歷史資料量大，背景依序下載（避免同時查詢太頻繁），不耽誤近期分 K 先顯示
            self._daily_thread = threading.Thread(target=self._load_history, name="history", daemon=True)
            self._daily_thread.start()
        if self._roll_thread is not None:  # 失敗重試時不要重複開執行緒
            return
        self._roll_thread = threading.Thread(target=self._watch_roll, name="roll-watch", daemon=True)
        self._roll_thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._feed:
            self._feed.stop()

    def status(self) -> dict:
        connected = bool(self._feed and self._feed.connected)
        return {
            "symbol": DISPLAY_SYMBOL,
            "contract": self.contract.symbol if self.contract else None,
            "state": "live" if connected else "connecting",
            "session": session_label(),
        }

    # ---- 內部 -------------------------------------------------------------
    def _load_contract(self) -> None:
        contract = resolve_front_month(self.gw)
        log.info("近月合約：%s（到期 %s）", contract.symbol, contract.end_date)
        if self._feed:
            self._feed.stop()
        self.contract = contract
        with self._lock:
            self._buffer = []  # 回補完成前先暫存即時成交
        self._feed = LiveFeed(self.api_key, contract.symbol, self._on_trade, self._on_connected, on_book=self._on_book)
        self._feed.start()
        self._backfill_tape(contract)
        minutes = load_minutes(self.gw, contract, self.history_days)
        self._finish_backfill(minutes, replace_all=True)

    def _backfill_tape(self, contract: Contract) -> None:
        """成交明細先補最近 100 筆（失敗不影響看盤）。"""
        sess = current_session() or Session.DAY
        try:
            items = self.gw.intraday_trades(contract.symbol, sess, 100)
            if not items and sess is Session.DAY:  # 日盤還沒開：補前一晚夜盤
                items = self.gw.intraday_trades(contract.symbol, Session.NIGHT, 100)
            self.tape.backfill(items)
        except Exception:  # noqa: BLE001
            log.warning("成交明細回補失敗", exc_info=True)

    def _on_book(self, book: Book) -> None:
        self.tape.set_book(book.time, book.bids, book.asks, book.trial)

    def _load_history(self) -> None:
        self._load_daily()
        self._load_intraday()

    def _load_daily(self) -> None:
        try:
            regular, night = load_daily_history(self.gw)
        except Exception:  # noqa: BLE001
            log.exception("歷史日 K 下載失敗，日週月 K 只顯示近期（由 1 分 K 合成）")
            return
        self.store.set_daily_history(regular, night)

    def _load_intraday(self) -> None:
        """近兩年的 5 分 K（合成 5～240 分 K 的較早部分）。第一次約需兩分鐘，之後讀快取。"""
        try:
            bars = load_intraday_history(self.gw)
        except Exception:  # noqa: BLE001
            log.exception("歷史分 K 下載失敗，分 K 只顯示近期（由 1 分 K 合成）")
            return
        if bars:
            self.store.set_intraday_history(bars)

    def _on_connected(self) -> None:
        """重新連線時回補今天的 1 分 K（首次連線由 _load_contract 處理）。"""
        if self.contract is None or self.store.last(1) is None:
            return
        with self._lock:
            if self._buffer is not None:
                return
            self._buffer = []
        try:
            minutes = fetch_today(self.gw, self.contract)
        except Exception:  # noqa: BLE001
            log.exception("重連回補失敗")
            minutes = []
        self._finish_backfill(minutes, replace_all=False)

    def _finish_backfill(self, minutes, replace_all: bool) -> None:
        now_minute = bucket_start(datetime.now(TAIPEI), 1)
        # 進行中的這一分鐘交給即時成交重建，避免與暫存成交重複計量
        completed = [b for b in minutes if now_minute is None or b.time < now_minute]
        if replace_all:
            self.store.load_minutes(completed)
        else:
            for b in completed:
                self.store.upsert_minute(b)
        with self._lock:
            pending, self._buffer = self._buffer or [], None
        for t in pending:
            self.store.apply_trade(t.time, t.price, t.size)
        log.info("回補完成：%d 根 1 分 K，補入暫存成交 %d 筆", len(completed), len(pending))

    def _on_trade(self, trade: Trade) -> None:
        self.tape.add_trade(trade.time, trade.price, trade.size, trade.bid, trade.ask, trade.serial, trade.night)
        with self._lock:
            if self._buffer is not None:
                self._buffer.append(trade)
                return
        self.store.apply_trade(trade.time, trade.price, trade.size)

    def _watch_roll(self) -> None:
        while not self._stop.wait(30):
            c = self.contract
            if c is None:
                continue
            now = datetime.now(TAIPEI)
            if now.date() > c.end_date or (
                now.date() == c.end_date and now.timetz().replace(tzinfo=None) >= SETTLEMENT_CUTOFF
            ):
                log.info("%s 已結算，切換到下一個近月合約", c.symbol)
                try:
                    self._load_contract()
                except Exception:  # noqa: BLE001
                    log.exception("換月失敗，稍後重試")
