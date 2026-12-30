"""資料服務：組合近月判斷、歷史回補、即時成交與 K 線倉庫，並處理換月。

MarketDataService 是台指期近月；其他商品用 ProductService（同一套流程，換掉交易時段、歷史查法與訂閱頻道）。

看盤程式（步驟二）只需要：
    svc = MarketDataService(api_key)
    svc.store.subscribe(lambda tf, bar, is_new: ...)
    svc.start()
"""

from __future__ import annotations

import logging
import threading
from collections import Counter
from concurrent.futures import Future
from datetime import date, datetime, time, timedelta

from .contracts import DISPLAY_SYMBOL, SETTLEMENT_CUTOFF, Contract, pick_front_month
from .fugle_api import Cancelled, FugleGateway, explain_error, parse_iso
from .daily_history import load_daily_history
from .intraday_history import load_intraday_history
from .history import fetch_today, load_minutes
from .instruments import KIND_LABELS, TXF, Instrument, with_details
from .live import Book, LiveFeed, Trade
from .product_history import NO_HISTORY, ProductHistory
from .sessions import (
    EMERGING_SCHEDULE, STOCK_SCHEDULE, TAIPEI, TIMEFRAMES, TX_SCHEDULE, Schedule, Session, bucket_start, current_session,
    session_of,
)
from .store import CandleStore
from .tape import MarketTape

log = logging.getLogger(__name__)


FETCH_SECONDS = 20.0  # 盤中補資料最多等這麼久
FETCH_RETRY_SECONDS = (2.0, 5.0)  # 重連後補資料失敗，隔這麼久再試


def with_timeout(call, seconds: float = FETCH_SECONDS):
    """富果套件的查詢沒有逾時；網路剛斷、剛恢復時可能永遠等不到回應，不能讓即時行情跟著卡住。"""
    result: Future = Future()

    def run() -> None:
        try:
            result.set_result(call())
        except Exception as exc:  # noqa: BLE001
            result.set_exception(exc)

    threading.Thread(target=run, name="fetch", daemon=True).start()
    return result.result(seconds)


NO_EXPIRY = date.max  # 股票、指數等沒有到期日的商品


def session_label(schedule: Schedule = TX_SCHEDULE) -> str:
    sess = current_session(None, schedule)
    return sess.value if sess else "closed"


def resolve_front_month(gw: FugleGateway, now: datetime | None = None) -> Contract:
    tickers = gw.tickers("TXF", Session.DAY)
    if not tickers:
        tickers = gw.tickers("TXF", Session.NIGHT)
    return pick_front_month(tickers, now)


def describe(inst: Instrument, schedule: Schedule, decimals: int) -> dict:
    """狀態裡的商品資訊，前端據此切換標題、小數位、交易時段。"""
    return {
        "id": inst.id,
        "name": inst.name,
        "kind": inst.kind,
        "kind_label": KIND_LABELS[inst.kind],
        "decimals": decimals,
        "schedule": schedule.to_json(),
        "depth": inst.kind != "index",  # 有沒有最佳五檔與成交明細
        "note": "富果沒有提供權證的歷史 K 線，開盤後有成交才會畫出當天走勢" if inst.kind in NO_HISTORY else None,
    }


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
        self._backfilled = False  # 第一次回補完成了沒
        self._partial_minute: datetime | None = None  # 連線當下那一分鐘：連線前的成交沒收到，走完後用 API 的 K 補正
        self.roll_cutoff = SETTLEMENT_CUTOFF  # 結算日這個時間之後改看下一個月份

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
            **describe(TXF, self.store.schedule, 0),
        }

    # ---- 內部 -------------------------------------------------------------
    def _load_contract(self) -> None:
        contract = self._resolve()
        log.info("合約：%s%s", contract.symbol, "" if contract.end_date == NO_EXPIRY else f"（到期 {contract.end_date}）")
        if self._feed:
            self._feed.stop()
        self.contract = contract
        with self._lock:
            self._buffer = []  # 回補完成前先暫存即時成交
        self._feed = self._make_feed(contract)
        self._feed.start()
        self._backfill_tape(contract)
        minutes = self._fetch_minutes(contract)
        self._finish_backfill(minutes, replace_all=True)

    # 台指期以外的商品（ProductService）換掉下面這幾個
    def _resolve(self) -> Contract:
        return resolve_front_month(self.gw)

    def _make_feed(self, contract: Contract) -> LiveFeed:
        return LiveFeed(self.api_key, contract.symbol, self._on_trade, self._on_connected, on_book=self._on_book)

    def _fetch_minutes(self, contract: Contract) -> list:
        return load_minutes(self.gw, contract, self.history_days)

    def _fetch_today(self, contract: Contract) -> list:
        return fetch_today(self.gw, contract)

    def _backfill_tape(self, contract: Contract) -> None:
        """成交明細先補最近 100 筆（失敗不影響看盤）。"""
        sess = current_session(None, self.store.schedule) or Session.DAY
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
        if self.contract is None or not self._backfilled:
            return
        with self._lock:
            if self._buffer is not None:
                return
            self._buffer = []
        minutes = []
        for delay in (*FETCH_RETRY_SECONDS, None):
            try:
                minutes = with_timeout(lambda: self._fetch_today(self.contract))
                break
            except Exception:  # noqa: BLE001
                log.warning("重連回補失敗", exc_info=True)
            if delay is None or self._stop.wait(delay):
                break
        self._finish_backfill(minutes, replace_all=False)

    def _finish_backfill(self, minutes, replace_all: bool) -> None:
        now = datetime.now(TAIPEI)
        win = session_of(now, self.store.schedule)
        now_minute = None if win is None or now >= win.end else bucket_start(now, 1, self.store.schedule)
        # 進行中的這一分鐘交給即時成交重建，避免與暫存成交重複計量
        completed = [b for b in minutes if now_minute is None or b.time < now_minute]
        if replace_all:
            self.store.load_minutes(completed)
        else:
            for b in completed:
                self.store.upsert_minute(b)
        with self._lock:
            pending, self._buffer = self._buffer or [], None
            self._backfilled = True
            self._partial_minute = now_minute
        if now_minute is None and completed:
            # 已收盤：最後一根（含收盤集合競價）API 都有了，暫存的收盤成交不要再算一次
            pending = [t for t in pending if (bucket_start(t.time, 1, self.store.schedule) or t.time) > completed[-1].time]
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

    def _fix_partial_minute(self, now: datetime) -> None:
        """連線當下那一分鐘走完後，用 API 完成的 1 分 K 覆蓋（開盤價、高低、量才完整）。"""
        minute = self._partial_minute
        if minute is None or self.contract is None or now < minute + timedelta(seconds=75):  # 多等 15 秒讓 API 更新
            return
        if now > minute + timedelta(minutes=5) or session_of(now, self.store.schedule) is None:
            self._partial_minute = None  # 一直拿不到，或已收盤（最後一根要含集合競價，不能只用單一根覆蓋）
            return
        bar = next((b for b in with_timeout(lambda: self._fetch_today(self.contract)) if b.time == minute), None)
        if bar is None:
            return
        self.store.upsert_minute(bar)
        if self._partial_minute == minute:  # 期間沒有重新連線
            self._partial_minute = None

    def _watch_roll(self) -> None:
        while not self._stop.wait(30):
            c = self.contract
            if c is None:
                continue
            now = datetime.now(TAIPEI)
            try:
                self._fix_partial_minute(now)
            except Exception:  # noqa: BLE001
                log.warning("連線那一分鐘補正失敗，稍後再試", exc_info=True)
            if now.date() > c.end_date or (
                now.date() == c.end_date and now.timetz().replace(tzinfo=None) >= self.roll_cutoff
            ):
                log.info("%s 已結算，切換到下一個近月合約", c.symbol)
                try:
                    self._load_contract()
                except Exception:  # noqa: BLE001
                    log.exception("換月失敗，稍後重試")


def derive_schedule(day: list[dict], night: list[dict]) -> Schedule:
    """從富果合約清單的開收盤時間得到交易時段（各商品不同：台指期 15:00 開夜盤、股票期貨 17:25、匯率期貨日盤到 16:15…）。

    最後交易日的合約會提早收盤，所以取多數合約的時間。
    """

    def common(items: list[dict]) -> tuple[time, time] | None:
        spans = Counter()
        for it in items:
            if it.get("openDatetime") and it.get("closeDatetime"):
                spans[(parse_iso(it["openDatetime"]).time(), parse_iso(it["closeDatetime"]).time())] += 1
        return spans.most_common(1)[0][0] if spans else None

    d = common(day) or (TX_SCHEDULE.day_open, TX_SCHEDULE.day_close)
    n = common(night) or (None, None)
    return Schedule(d[0], d[1], n[0], n[1])


def _decimals(*prices) -> int:
    """這些價格用到幾位小數（最多 4 位）。"""
    out = 0
    for p in prices:
        if p is None:
            continue
        text = f"{float(p):.4f}".rstrip("0")
        out = max(out, len(text) - text.index(".") - 1)
    return out


class ProductService(MarketDataService):
    """台指期以外的商品：股票、ETF、指數、權證、其他期貨、選擇權。"""

    def __init__(self, api_key: str, inst: Instrument, history_days: int = 10, gateway: FugleGateway | None = None):
        super().__init__(api_key, history_days, gateway)
        self.inst = inst
        self.error: str | None = None
        self.loaded = False
        self.decimals = 2
        self.reference: float | None = None  # 股票類：今天的參考價（漲跌以它計算）
        self._reference_day: date | None = None
        self._apply_schedule(STOCK_SCHEDULE if not inst.derivative else TX_SCHEDULE)
        self.history = ProductHistory(self.gw, inst, self.store.schedule)

    def start_async(self) -> None:
        """背景載入；暫時失敗會自動重試，沒有權限或查無此商品就停在錯誤狀態。"""
        threading.Thread(target=self._start_loop, name=f"load-{self.inst.symbol}", daemon=True).start()

    def _start_loop(self) -> None:
        delay = 5.0
        while not self._stop.is_set():
            try:
                self.start()
                self.error = None
                self.loaded = True
                return
            except Exception as exc:  # noqa: BLE001
                self.error = explain_error(exc)
                log.warning("%s 載入失敗：%s", self.inst.id, exc)
                if getattr(exc, "status_code", None) in (400, 401, 403, 404) or type(exc) is LookupError:
                    return
            self._stop.wait(delay)
            delay = min(delay * 2, 60)

    def status(self) -> dict:
        connected = bool(self._feed and self._feed.connected)
        state = "error" if self.error else "loading" if not self.loaded else "live" if connected else "connecting"
        return {
            "symbol": self.inst.symbol,
            "contract": self.contract.symbol if self.contract and self.inst.continuous else None,
            "state": state,
            "message": self.error,
            "session": session_label(self.store.schedule),
            "reference": self.reference,
            **describe(self.inst, self.store.schedule, self.decimals),
        }

    # ---- 換掉的部分 ---------------------------------------------------------
    def _apply_schedule(self, sched: Schedule) -> None:
        self.store.schedule = sched
        self.tape.schedule = sched

    def _resolve(self) -> Contract:
        contract = self._resolve_futopt() if self.inst.derivative else self._resolve_stock()
        emerging = self.store.schedule is EMERGING_SCHEDULE
        self.history = ProductHistory(self.gw, self.inst, self.store.schedule, emerging)
        return contract

    def _resolve_stock(self) -> Contract:
        self._load_reference()
        return Contract(self.inst.symbol, NO_EXPIRY)

    def _load_reference(self) -> None:
        info = self.gw.stock_ticker(self.inst.symbol)
        self.inst = self.inst.renamed(info.get("name") or "")
        if info.get("market") == "ESB":
            self._apply_schedule(EMERGING_SCHEDULE)
        self.reference = info.get("referencePrice") or info.get("previousClose")
        self._reference_day = datetime.now(TAIPEI).date()

    def _resolve_futopt(self) -> Contract:
        type_ = "OPTION" if self.inst.kind == "option" else "FUTURE"
        day = night = []
        for product in dict.fromkeys((self.inst.product, self.inst.root)):  # 週合約可能掛在主商品或自己的代碼底下
            day, night = (self.gw.tickers(product, s, type_) for s in (Session.DAY, Session.NIGHT))
            if self.inst.continuous or any(it.get("symbol") == self.inst.symbol for it in (*day, *night)):
                break
        self._apply_schedule(derive_schedule(day, night))
        items = {it.get("symbol"): it for it in (*night, *day)}
        if self.inst.continuous:
            # 台灣指數與股票期貨 13:30 結算，其他（匯率、黃金、原油）交易到日盤收盤
            local = next(iter(items.values()), {}).get("contractType") in ("I", "S")
            self.roll_cutoff = SETTLEMENT_CUTOFF if local else self.store.schedule.day_close
            contract = pick_front_month(list(items.values()), root=self.inst.root, cutoff=self.roll_cutoff)
            mine = items[contract.symbol]
        else:
            mine = items.get(self.inst.symbol)
            if mine is None:
                raise LookupError("富果查不到這個合約（可能已到期）")
            end = mine.get("endDate") or mine.get("settlementDate")
            contract = Contract(self.inst.symbol, date.fromisoformat(end[:10]) if end else NO_EXPIRY)
            self.inst = with_details(self.inst, mine)
        name = str(mine.get("name") or "")
        if self.inst.continuous:
            name = name.rstrip("0123456789") or self.inst.name  # 「台積電期貨017」→「台積電期貨」
        self.inst = self.inst.renamed(name)
        # 股票期貨、選擇權的檔位隨價格變，固定兩位；其他依參考價、漲跌停價判斷，載入 K 棒後再確認一次
        fixed = self.inst.kind == "option" or mine.get("contractType") == "S"
        self.decimals = 2 if fixed else _decimals(*(mine.get(k) for k in ("referencePrice", "limitUpPrice", "limitDownPrice")))
        return contract

    def _make_feed(self, contract: Contract) -> LiveFeed:
        subs = None
        if self.inst.kind == "index":
            subs = [{"channel": "indices", "symbol": contract.symbol}]
        elif not self.inst.derivative:
            subs = [{"channel": c, "symbol": contract.symbol} for c in ("trades", "books")]
        return LiveFeed(
            self.api_key, contract.symbol, self._on_trade, self._on_connected, on_book=self._on_book,
            market="futopt" if self.inst.derivative else "stock", subscriptions=subs,
            schedule=self.store.schedule, quiet=True,
        )

    def _fetch_minutes(self, contract: Contract) -> list:
        bars = self.history.recent(contract.symbol, self.history_days)
        seen = [p for b in bars[-300:] for p in (b.open, b.high, b.low, b.close)]
        self.decimals = max(self.decimals, _decimals(*seen))
        return bars

    def _fetch_today(self, contract: Contract) -> list:
        return self.history.today(contract.symbol)

    def _backfill_tape(self, contract: Contract) -> None:
        if self.inst.derivative:
            super()._backfill_tape(contract)
        elif self.inst.kind != "index":
            try:
                self.tape.backfill(self.gw.stock_trades(contract.symbol))
            except Exception:  # noqa: BLE001
                log.warning("成交明細回補失敗", exc_info=True)

    def _load_history(self) -> None:
        gw = self.gw.background(self._stop) if hasattr(self.gw, "background") else self.gw
        try:
            regular, night = self.history.daily(gw)
            if regular or night:
                self.store.set_daily_history(regular, night)
            bars = self.history.intraday(gw)
            if bars:
                self.store.set_intraday_history(bars)
        except Cancelled:
            log.info("%s 已切走，停止下載歷史資料", self.inst.id)
        except Exception:  # noqa: BLE001
            log.exception("%s 歷史資料下載失敗，只顯示近期", self.inst.id)

    def _on_trade(self, trade: Trade) -> None:
        if self.inst.kind != "index":
            return super()._on_trade(trade)
        # 指數沒有成交明細，只更新 K 棒
        with self._lock:
            if self._buffer is not None:
                self._buffer.append(trade)
                return
        self.store.apply_trade(trade.time, trade.price, trade.size)

    def _watch_roll(self) -> None:
        if self.inst.continuous:
            return super()._watch_roll()
        while not self._stop.wait(30):
            try:
                now = datetime.now(TAIPEI)
                self._fix_partial_minute(now)
                if not self.inst.derivative:
                    self._refresh_stock(now)
            except Exception:  # noqa: BLE001
                log.warning("%s 定時更新失敗", self.inst.symbol, exc_info=True)
        return None

    def _refresh_stock(self, now: datetime) -> None:
        # 換日後（開盤前）更新參考價，漲跌才會以今天的參考價計算
        if now.date() != self._reference_day and now.weekday() < 5 and now.time() >= time(8, 50):
            self._load_reference()
        # 指數的即時推送沒有成交金額，用盤中 1 分 K 補上剛完成的那幾分鐘
        if self.inst.kind == "index" and self.contract and session_of(now, self.store.schedule):
            current = bucket_start(now, 1, self.store.schedule)
            closed = now >= session_of(now, self.store.schedule).end
            have = {b.time: b for b in self.store.tail(1, 5)}
            for b in with_timeout(lambda: self._fetch_today(self.contract))[-4:]:
                if (b.time < current or closed) and have.get(b.time) != b:
                    self.store.upsert_minute(b)
