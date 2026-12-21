"""富果行情 API 的薄封裝：只負責呼叫與把回傳轉成 Bar。

文件：https://developer.fugle.tw/docs/data-futopt/
"""

from __future__ import annotations

import re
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


def _is_not_found(exc: Exception) -> bool:
    return getattr(exc, "status_code", None) == 404


class FugleGateway:
    """REST 呼叫集中在這裡，方便測試時替換。"""

    def __init__(self, api_key: str):
        from fugle_marketdata import RestClient

        self._api_key = api_key
        self._futopt = RestClient(api_key=api_key).futopt

    @property
    def api_key(self) -> str:
        return self._api_key

    def tickers(self, product: str = "TXF", session: Session = Session.DAY) -> list[dict]:
        resp = self._futopt.intraday.tickers(
            type="FUTURE",
            exchange="TAIFEX",
            session="AFTERHOURS" if session is Session.NIGHT else "REGULAR",
            product=product,
        )
        return list(resp.get("data") or [])

    def historical_candles(
        self,
        product: str,
        contract_month: str,
        start: date,
        end: date,
        timeframe: int | str = 1,
        session: Session = Session.DAY,
    ) -> list[Bar]:
        """歷史 K（BETA）。查無資料時富果回 404，這裡視為空陣列。"""
        from fugle_marketdata import FugleAPIError

        try:
            resp = self._futopt.historical.candles(
                product=product,
                contractMonth=contract_month,
                timeframe=str(timeframe),
                session="afterhours" if session is Session.NIGHT else "regular",
                fields="open,high,low,close,volume",
                sort="asc",
                **{"from": start.isoformat(), "to": end.isoformat()},
            )
        except FugleAPIError as exc:
            if _is_not_found(exc):
                return []
            raise
        bars = [candle_to_bar(x) for x in resp.get("data") or []]
        bars.sort(key=lambda b: b.time)
        return bars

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
        bars = [candle_to_bar(x) for x in resp.get("data") or []]
        bars.sort(key=lambda b: b.time)
        return bars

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
        out = []
        for it in resp.get("data") or []:
            if not it.get("price") or not it.get("size") or it.get("time") is None:
                continue
            out.append({
                "time": parse_epoch(it["time"]), "price": float(it["price"]), "size": float(it["size"]),
                "bid": float(it["bid"]) if it.get("bid") else None, "ask": float(it["ask"]) if it.get("ask") else None,
                "serial": it.get("serial"), "night": session is Session.NIGHT,
            })
        out.sort(key=lambda x: (x["time"], x["serial"] or 0))
        return out
