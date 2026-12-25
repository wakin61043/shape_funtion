"""富果歷史日 K（台指期近月連續 1!）下載與本機快取。

富果限制單次查詢要小於一年，日盤日 K 從 2010 年起、夜盤從 2017-05-16 起。
第一次會分年下載（約 27 次查詢），之後存在 ~/.txchart/daily_history.json，
下次啟動只補最近兩週，避免每次開程式都重抓十幾年的資料；
之前因查詢太頻繁等原因漏掉的區間（相隔超過 15 天的洞）也會自動重抓補齊。
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from .config import user_dir
from .models import Bar
from .periods import day_time
from .sessions import TAIPEI, Session

log = logging.getLogger(__name__)

FIRST = {Session.DAY: date(2010, 1, 1), Session.NIGHT: date(2017, 5, 16)}
CHUNK_DAYS = 360  # 小於一年
REFRESH_DAYS = 14  # 每次啟動重抓最近這幾天，蓋掉可能不完整的資料
CONTINUOUS = "1!"


def cache_path() -> Path:
    return user_dir() / "daily_history.json"


def _read_cache(path: Path) -> dict[Session, dict[date, Bar]]:
    out: dict[Session, dict[date, Bar]] = {Session.DAY: {}, Session.NIGHT: {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    for sess in out:
        for d, v in (raw.get(sess.value) or {}).items():
            try:
                day = date.fromisoformat(d)
                out[sess][day] = Bar(day_time(day), *map(float, v[:5]))
            except (TypeError, ValueError):
                continue
    return out


def cached_daily_history(path: Path | None = None) -> tuple[dict, dict]:
    """只讀快取、不連網的日 K（日盤, 夜盤）。"""
    data = _read_cache(path or cache_path())
    return data[Session.DAY], data[Session.NIGHT]


def _write_cache(path: Path, data: dict[Session, dict[date, Bar]]) -> None:
    raw = {
        sess.value: {d.isoformat(): [b.open, b.high, b.low, b.close, b.volume] for d, b in sorted(bars.items())}
        for sess, bars in data.items()
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(raw), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        log.warning("日 K 快取寫入失敗：%s", path)


def _fetch(gw, session: Session, start: date, end: date, retries: int = 3) -> list[Bar]:
    for attempt in range(retries):
        try:
            return gw.historical_candles("TXF", CONTINUOUS, start, end, "D", session)
        except Exception as exc:  # noqa: BLE001（含查詢太頻繁）
            log.warning("歷史日 K %s %s~%s 下載失敗（%s），稍後重試", session.value, start, end, exc)
            time.sleep(2 * (attempt + 1))
    return []


GAP_DAYS = 15  # 台指期最長連假（春節）約 10 天；兩根日 K 相隔超過這麼久，視為之前下載失敗留下的洞


def missing_ranges(dates, first: date, today: date) -> list[tuple[date, date]]:
    """要向富果下載的區間：快取開頭之前、中間的洞、以及最近兩週（可能還不完整）。"""
    if not dates:
        return [(first, today)]
    days = sorted(dates)
    out: list[tuple[date, date]] = []
    if days[0] - first > timedelta(days=GAP_DAYS):
        out.append((first, days[0] - timedelta(days=1)))
    for a, b in zip(days, days[1:]):
        if b - a > timedelta(days=GAP_DAYS):
            out.append((a + timedelta(days=1), b - timedelta(days=1)))
    out.append((max(days[-1] - timedelta(days=REFRESH_DAYS), first), today))
    return out


def load_daily_history(gw, path: Path | None = None, today: date | None = None) -> tuple[dict, dict]:
    """回傳 (日盤日 K, 夜盤日 K)，各為 date → Bar。"""
    path = path or cache_path()
    today = today or datetime.now(TAIPEI).date()
    data = _read_cache(path)
    for sess, bars in data.items():
        for start, end in missing_ranges(bars.keys(), FIRST[sess], today):
            cur = start
            while cur <= end:
                stop = min(cur + timedelta(days=CHUNK_DAYS - 1), end)
                for b in _fetch(gw, sess, cur, stop):
                    d = b.time.date()
                    bars[d] = Bar(day_time(d), b.open, b.high, b.low, b.close, b.volume)
                cur = stop + timedelta(days=1)
        log.info("歷史日 K（%s）：%d 根", "日盤" if sess is Session.DAY else "夜盤", len(bars))
    _write_cache(path, data)
    return data[Session.DAY], data[Session.NIGHT]
