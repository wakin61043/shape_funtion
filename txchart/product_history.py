"""台指期以外各商品的歷史 K：查詢方式、單位換算與本機快取。

（台指期近月連續沿用 history.py、daily_history.py、intraday_history.py。）

- 期貨、選擇權：以「商品＋到期月份」查，日盤、夜盤分開；選擇權另給履約價與買賣權。
- 股票、ETF、權證、指數：直接用代碼查，只有日盤。
- 單位：股票、ETF、權證統一成「張」（富果分 K 是張、日 K 是股），興櫃是股，指數是成交金額（億元）。
- 權證：富果沒有歷史 K（一律 404），只有當天。
- 收盤集合競價那一分鐘（股票 13:30）併入最後一根，與即時成交的算法相同。

富果歷史行情每分鐘只能查 60 次，所以由新往舊抓，抓到上市之前（連續沒有資料）就停；
日 K 快取記下「查到哪一天」，之後只補最近兩週。股票價格沒有還原除權息。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path

from .aggregate import resample
from .config import user_dir
from .fugle_api import Cancelled
from .history import _date_chunks
from .instruments import Instrument
from .intraday_history import BASE_TF, FINAL_AFTER_DAYS, HISTORY_DAYS, _months, _read_month, _write_month
from .models import Bar
from .periods import day_time
from .sessions import TAIPEI, Schedule, Session

log = logging.getLogger(__name__)

# 富果各類資料的最早日期
FIRST_DAILY = {"index": date(2015, 1, 1)}
FIRST_DAILY_DEFAULT = date(2010, 1, 1)
FIRST_NIGHT = date(2017, 5, 16)
FIRST_MINUTE_STOCK = date(2023, 5, 23)
FIRST_MINUTE_FUTOPT = date(2017, 6, 1)
DAILY_CHUNK = 360  # 單次查詢要小於一年
REFRESH_DAYS = 14
NO_HISTORY = ("warrant",)  # 富果沒有歷史 K 的種類
EMPTY_MONTHS = 2  # 連續幾個月沒有分 K 就當作已經抓到上市之前


def cache_file(inst: Instrument, name: str) -> Path:
    return user_dir() / "cache" / f"{inst.id.replace(':', '_')}_{name}.json"


class ProductHistory:
    def __init__(self, gw, inst: Instrument, sched: Schedule, emerging: bool = False):
        self.gw = gw
        self.inst = inst
        self.sched = sched
        self.emerging = emerging
        self._strike: float | None = None  # 確定下來的履約價

    # ---- 單次查詢 -----------------------------------------------------------
    def fetch(self, start: date, end: date, tf: int | str, session: Session = Session.DAY, gw=None) -> list[Bar]:
        gw = gw or self.gw
        if self.inst.kind == "option":
            return self._fetch_option(gw, start, end, tf, session)
        if self.inst.derivative:
            return gw.historical_candles(self.inst.product, self.inst.contract_month, start, end, tf, session)
        daily = isinstance(tf, str)
        if self.inst.kind == "index":
            # 指數日 K 的 volume 是股數、分 K 是金額：日 K 改取成交金額，兩者才一致
            return self.scale(gw.stock_historical(self.inst.symbol, start, end, tf, "turnover" if daily else "volume"))
        bars = gw.stock_historical(self.inst.symbol, start, end, tf)
        return _times(bars, 1e-3) if daily and not self.emerging else bars

    def _fetch_option(self, gw, start, end, tf, session) -> list[Bar]:
        """履約價以合約名稱為準；名稱裡沒有時，依代碼的五位數推測小數點位置，第一次依序試出來。"""
        for strike in (self._strike,) if self._strike is not None else self.inst.strikes:
            bars = gw.historical_candles(self.inst.product, self.inst.contract_month, start, end, tf, session,
                                         strike=strike, call_put=self.inst.call_put)
            if bars:
                self._strike = strike
                return bars
        return []

    def scale(self, bars: list[Bar]) -> list[Bar]:
        """指數成交金額：元 → 億元。"""
        return _times(bars, 1e-8) if self.inst.kind == "index" else bars

    # ---- 近期 1 分 K --------------------------------------------------------
    def today(self, live_symbol: str) -> list[Bar]:
        merged: dict[datetime, Bar] = {}
        if self.inst.derivative:
            for session in reversed(self.sched.sessions):
                for b in self.gw.intraday_candles(live_symbol, session, 1):
                    merged[b.time] = b
        else:
            merged = {b.time: b for b in self.scale(self.gw.stock_intraday(live_symbol))}
        return self.normalize(merged, 1)

    def recent(self, live_symbol: str, days: int, today: date | None = None) -> list[Bar]:
        """最近 days 天的 1 分 K（歷史＋今天）。"""
        today = today or datetime.now(TAIPEI).date()
        if self.inst.kind in NO_HISTORY:
            return self.today(live_symbol)
        merged: dict[datetime, Bar] = {}
        for s, e in _date_chunks(today - timedelta(days=days), today, 7 if self.inst.derivative else 90):
            for session in self.sched.sessions:
                for b in self.fetch(s, e, 1, session):
                    merged[b.time] = b
        out = {b.time: b for b in self.normalize(merged, 1)}
        out.update({b.time: b for b in self.today(live_symbol)})
        return [out[t] for t in sorted(out)]

    def normalize(self, bars, tf: int) -> list[Bar]:
        """依時間排序、丟掉盤外資料，收盤集合競價併入最後一根。"""
        items = [bars[t] for t in sorted(bars)] if isinstance(bars, dict) else sorted(bars, key=lambda b: b.time)
        return resample(items, tf, self.sched)

    # ---- 日 K --------------------------------------------------------------
    def daily(self, gw=None, path: Path | None = None, today: date | None = None) -> tuple[dict, dict]:
        """(日盤日 K, 夜盤日 K)，各為 date → Bar。中途失敗就用已經抓到的，下次再補。"""
        if self.inst.kind in NO_HISTORY:
            return {}, {}
        gw = gw or self.gw
        path = path or cache_file(self.inst, "daily")
        today = today or datetime.now(TAIPEI).date()
        raw = _read_json(path)
        out = []
        for session in (Session.DAY, Session.NIGHT):
            if session not in self.sched.sessions:
                out.append({})
                continue
            part = raw.setdefault(session.value, {})
            bars = _parse_daily(part.get("bars"))
            checked = _parse_date(part.get("checked"))  # 到這天為止都查過了
            first = FIRST_NIGHT if session is Session.NIGHT else FIRST_DAILY.get(self.inst.kind, FIRST_DAILY_DEFAULT)
            if self.inst.start:
                first = max(first, self.inst.start)
                bars = {d: b for d, b in bars.items() if d >= first}  # 代碼會重複使用，丟掉以前同代碼合約的
            if checked:
                first = max(first, checked - timedelta(days=REFRESH_DAYS))
            end = today
            complete = True
            while end >= first:
                start = max(first, end - timedelta(days=DAILY_CHUNK - 1))
                try:
                    got = self.fetch(start, end, "D", session, gw)
                except Cancelled:
                    raise
                except Exception:  # noqa: BLE001
                    log.warning("%s 歷史日 K %s～%s 下載失敗，先用已下載的部分", self.inst.symbol, start, end, exc_info=True)
                    complete = False
                    break
                for b in got:
                    d = b.time.date()
                    bars[d] = Bar(day_time(d), b.open, b.high, b.low, b.close, b.volume)
                if not got and bars and not checked:
                    break  # 整整一年沒有資料：已經比上市日更早
                end = start - timedelta(days=1)
            part["bars"] = {d.isoformat(): [b.open, b.high, b.low, b.close, b.volume] for d, b in sorted(bars.items())}
            if complete:
                part["checked"] = today.isoformat()
            out.append(bars)
        _write_json(path, raw)
        log.info("%s 歷史日 K：日盤 %d 根、夜盤 %d 根", self.inst.symbol, len(out[0]), len(out[1]))
        return out[0], out[1]

    # ---- 近兩年 5 分 K ------------------------------------------------------
    def intraday(self, gw=None, days: int = HISTORY_DAYS, today: date | None = None,
                 path_for: Callable[[date], Path] | None = None) -> list[Bar]:
        """已結束的月份存快取。中途失敗就用已經抓到的，下次再補。"""
        if self.inst.kind in NO_HISTORY:
            return []
        gw = gw or self.gw
        today = today or datetime.now(TAIPEI).date()
        path_for = path_for or (lambda m: cache_file(self.inst, f"5m_{m:%Y-%m}"))
        first = max(today - timedelta(days=days), FIRST_MINUTE_FUTOPT if self.inst.derivative else FIRST_MINUTE_STOCK)
        if self.inst.start:
            first = max(first, self.inst.start)
        merged: dict[datetime, Bar] = {}
        empty = 0
        for month, nxt in reversed(list(_months(first, today))):
            path = path_for(month)
            final = today >= nxt + timedelta(days=FINAL_AFTER_DAYS)
            bars = _read_month(path) if final else None
            if bars is None:
                try:
                    bars = []
                    for session in self.sched.sessions:
                        bars += self.fetch(month, min(nxt - timedelta(days=1), today), BASE_TF, session, gw)
                except Cancelled:
                    raise
                except Exception:  # noqa: BLE001
                    log.warning("%s 歷史分 K %s 下載失敗，先用已下載的部分", self.inst.symbol, f"{month:%Y-%m}", exc_info=True)
                    break
                if final:
                    _write_month(path, bars)
            for b in bars:
                merged[b.time] = b
            empty = 0 if bars else empty + 1
            if empty >= EMPTY_MONTHS and merged:
                break
        out = self.normalize(merged, BASE_TF)
        log.info("%s 歷史 5 分 K：%d 根", self.inst.symbol, len(out))
        return out


def _times(bars: list[Bar], factor: float) -> list[Bar]:
    for b in bars:
        b.volume = round(b.volume * factor, 3)
    return bars


def _parse_date(text) -> date | None:
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def _parse_daily(raw) -> dict[date, Bar]:
    out: dict[date, Bar] = {}
    for d, v in (raw if isinstance(raw, dict) else {}).items():
        try:
            day = date.fromisoformat(d)
            out[day] = Bar(day_time(day), *map(float, v[:5]))
        except (TypeError, ValueError):
            continue
    return out


def _read_json(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        log.warning("快取寫入失敗：%s", path)
