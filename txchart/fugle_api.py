"""富果行情 API 的薄封裝：只負責呼叫與把回傳轉成 Bar。

文件：https://developer.fugle.tw/docs/data-futopt/ 、 https://developer.fugle.tw/docs/data/
"""

from __future__ import annotations

import copy
import re
import threading
import time
from collections import deque
from datetime import date, datetime, timezone
from typing import Any

from .models import Bar
from .sessions import TAIPEI, Session

_FRACTION_RE = re.compile(r"\.(\d+)")


def parse_iso(text: str) -> datetime:
    """解析富果的 ISO 8601 時間（例：2026-09-10T08:45:00.000+08:00）。"""
    s = text.strip().replace("Z", "+00:00")
    # Python 3.10 的 fromisoformat 只吃 3 或 6 位小數，統一補成 6 位
    s = _FRACTION_RE.sub(lambda m: "." + m[1][:6].ljust(6, "0"), s, count=1)
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TAIPEI)
    return dt.astimezone(TAIPEI)


def parse_epoch(value: int | float) -> datetime:
    """解析成交訊息的 time 欄位。依位數判斷單位（秒／毫秒／微秒／奈秒）。"""
    v = float(value)
    if v > 1e17:
        v /= 1e9
    elif v > 1e14:
        v /= 1e6
    elif v > 1e11:
        v /= 1e3
    return datetime.fromtimestamp(v, tz=timezone.utc).astimezone(TAIPEI)


def candle_to_bar(item: dict[str, Any]) -> Bar:
    return Bar(
        time=parse_iso(item["date"]),
        open=float(item["open"]),
        high=float(item["high"]),
        low=float(item["low"]),
        close=float(item["close"]),
        volume=float(item.get("volume") or 0),
    )


def candles_to_bars(items: list[dict[str, Any]] | None) -> list[Bar]:
    """整批轉換並依時間排序。沒有成交的 K（價格為 null，冷門合約常見）略過。"""
    out = []
    for it in items or []:
        if it.get("open") is None or it.get("close") is None:
            continue
        o, c = it["open"], it["close"]
        hi, lo = it.get("high"), it.get("low")
        out.append(candle_to_bar({**it, "high": max(o, c) if hi is None else hi, "low": min(o, c) if lo is None else lo}))
    out.sort(key=lambda b: b.time)
    return out


class Cancelled(Exception):
    """商品已經切走，背景下載不用繼續。"""


class RateLimiter:
    """富果歷史行情每分鐘 60 次（進階用戶也一樣），所有商品共用。

    背景下載（兩年分 K、歷年日 K）只能用到 background 次，留一些給「剛切換商品、等著看圖」的查詢。
    """

    def __init__(self, limit: int = 57, background: int = 42, window: float = 60.0,
                 clock=time.monotonic, sleep=time.sleep):
        self.limit, self.background, self.window = limit, background, window
        self._clock, self._sleep = clock, sleep
        self._calls: deque[float] = deque()
        self._lock = threading.Lock()

    def acquire(self, background: bool = False, cancelled: threading.Event | None = None) -> None:
        cap = self.background if background else self.limit
        while True:
            if cancelled is not None and cancelled.is_set():
                raise Cancelled()
            with self._lock:
                now = self._clock()
                while self._calls and now - self._calls[0] >= self.window:
                    self._calls.popleft()
                if len(self._calls) < cap:
                    self._calls.append(now)
                    return
                wait = self._calls[len(self._calls) - cap] + self.window - now
            self._sleep(min(max(wait, 0.05), 1.0))


def explain_error(exc: Exception) -> str:
    """給使用者看的錯誤說明。"""
    code = getattr(exc, "status_code", None)
    if code in (401, 403):
        return "你的富果方案沒有這個商品的行情權限"
    if code == 404:
        return "富果查不到這個商品（可能已下市或到期）"
    if code == 429:
        return "富果查詢太頻繁，稍後自動重試"
    if type(exc) is LookupError:  # 不含 KeyError 等程式錯誤
        return str(exc.args[0]) if exc.args else "找不到可交易的合約"
    return "連不上富果，稍後自動重試"


def _trade_rows(items: list[dict] | None, night: bool) -> list[dict]:
    out = []
    for it in items or []:
        if not it.get("price") or not it.get("size") or it.get("time") is None:
            continue
        out.append({
            "time": parse_epoch(it["time"]), "price": float(it["price"]), "size": float(it["size"]),
            "bid": float(it["bid"]) if it.get("bid") else None, "ask": float(it["ask"]) if it.get("ask") else None,
            "serial": it.get("serial"), "night": night,
        })
    out.sort(key=lambda x: (x["time"], x["serial"] or 0))
    return out


def _is_not_found(exc: Exception) -> bool:
    return getattr(exc, "status_code", None) == 404


class FugleGateway:
    """REST 呼叫集中在這裡，方便測試時替換。"""

    def __init__(self, api_key: str):
        from fugle_marketdata import RestClient

        self._api_key = api_key
        client = RestClient(api_key=api_key)
        self._futopt = client.futopt
        self._stock = client.stock
        self._limiter = RateLimiter()
        self._background = False
        self._cancelled: threading.Event | None = None

    def background(self, cancelled: threading.Event | None = None) -> "FugleGateway":
        """背景下載用的同一個連線：歷史查詢讓路給前景，cancelled 設定後丟 Cancelled。"""
        gw = copy.copy(self)
        gw._background = True
        gw._cancelled = cancelled
        return gw

    def _throttle(self) -> None:
        self._limiter.acquire(self._background, self._cancelled)

    @property
    def api_key(self) -> str:
        return self._api_key

    def tickers(self, product: str | None = "TXF", session: Session = Session.DAY, type_: str = "FUTURE") -> list[dict]:
        """可交易的合約。product 為 None 時回傳全部商品。查無資料回空陣列。"""
        params = {"product": product} if product else {}
        return self._list(
            self._futopt.intraday.tickers,
            type=type_,
            exchange="TAIFEX",
            session="AFTERHOURS" if session is Session.NIGHT else "REGULAR",
            **params,
        )

    @staticmethod
    def _list(call, **params) -> list[dict]:
        from fugle_marketdata import FugleAPIError

        try:
            return list(call(**params).get("data") or [])
        except FugleAPIError as exc:
            if _is_not_found(exc):
                return []
            raise

    def products(self, type_: str = "FUTURE") -> list[dict]:
        """期貨／選擇權的商品清單（TXF 臺股期貨、CDF 台積電期貨…）。"""
        return self._list(self._futopt.intraday.products, type=type_, exchange="TAIFEX")

    # ---- 股票類（股票、ETF、指數、權證） ------------------------------------
    def stock_tickers(self, type_: str, **filters: str) -> list[dict]:
        return self._list(self._stock.intraday.tickers, type=type_, **filters)

    def stock_ticker(self, symbol: str) -> dict:
        """基本資料：名稱、市場別、參考價。代碼不存在時丟出 404。"""
        return self._stock.intraday.ticker(symbol=symbol)

    def stock_historical(self, symbol: str, start: date, end: date, timeframe: int | str,
                         volume_field: str = "volume") -> list[Bar]:
        """歷史 K。volume_field：日 K 可改用 turnover（成交金額，指數用）。"""
        self._throttle()
        items = self._list(
            self._stock.historical.candles,
            symbol=symbol,
            timeframe=str(timeframe),
            fields=f"open,high,low,close,{volume_field}",
            sort="asc",
            **{"from": start.isoformat(), "to": end.isoformat()},
        )
        return candles_to_bars([{**it, "volume": it.get(volume_field)} for it in items])

    def stock_intraday(self, symbol: str) -> list[Bar]:
        """今天的 1 分 K。"""
        return candles_to_bars(self._list(self._stock.intraday.candles, symbol=symbol, timeframe="1"))

    def stock_trades(self, symbol: str, limit: int = 100) -> list[dict]:
        """今天最近的逐筆成交（舊→新）。"""
        return _trade_rows(self._list(self._stock.intraday.trades, symbol=symbol, limit=limit), night=False)

    def historical_candles(
        self,
        product: str,
        contract_month: str,
        start: date,
        end: date,
        timeframe: int | str = 1,
        session: Session = Session.DAY,
        strike: float | None = None,
        call_put: str | None = None,
    ) -> list[Bar]:
        """歷史 K（BETA）。查無資料時富果回 404，這裡視為空陣列。選擇權要給履約價與 CALL／PUT。"""
        from fugle_marketdata import FugleAPIError

        extra: dict[str, Any] = {"from": start.isoformat(), "to": end.isoformat()}
        if strike is not None:
            extra.update(strikePrice=f"{strike:g}", callPut=call_put)
        self._throttle()
        try:
            resp = self._futopt.historical.candles(
                product=product,
                contractMonth=contract_month,
                timeframe=str(timeframe),
                session="afterhours" if session is Session.NIGHT else "regular",
                fields="open,high,low,close,volume",
                sort="asc",
                **extra,
            )
        except FugleAPIError as exc:
            if _is_not_found(exc):
                return []
            raise
        return candles_to_bars(resp.get("data"))

    def intraday_candles(self, symbol: str, session: Session = Session.DAY, timeframe: int = 1) -> list[Bar]:
        from fugle_marketdata import FugleAPIError

        params: dict[str, Any] = {"symbol": symbol, "timeframe": str(timeframe)}
        if session is Session.NIGHT:
            params["session"] = "afterhours"
        try:
            resp = self._futopt.intraday.candles(**params)
        except FugleAPIError as exc:
            if _is_not_found(exc):
                return []
            raise
        return candles_to_bars(resp.get("data"))

    def intraday_trades(self, symbol: str, session: Session = Session.DAY, limit: int = 100) -> list[dict]:
        """最近的逐筆成交（舊→新），給成交明細一開始就有內容。查無資料回空陣列。"""
        from fugle_marketdata import FugleAPIError

        params: dict[str, Any] = {"symbol": symbol, "limit": limit}
        if session is Session.NIGHT:
            params["session"] = "afterhours"
        try:
            resp = self._futopt.intraday.trades(**params)
        except FugleAPIError as exc:
            if _is_not_found(exc):
                return []
            raise
        return _trade_rows(resp.get("data"), night=session is Session.NIGHT)
