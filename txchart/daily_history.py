"""富果歷史日 K（台指期近月連續 1!）下載與本機快取。

富果限制單次查詢要小於一年，日盤日 K 從 2010 年起、夜盤從 2017-05-16 起。
第一次會分年下載（約 27 次查詢），之後存在 ~/.txchart/daily_history.json，
下次啟動只補最近兩週，避免每次開程式都重抓十幾年的資料。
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


def load_daily_history(gw, path: Path | None = None, today: date | None = None) -> tuple[dict, dict]:
    """回傳 (日盤日 K, 夜盤日 K)，各為 date → Bar。"""
    path = path or cache_path()
    today = today or datetime.now(TAIPEI).date()
    data = _read_cache(path)
    for sess, bars in data.items():
        start = max(max(bars) - timedelta(days=REFRESH_DAYS), FIRST[sess]) if bars else FIRST[sess]
        cur = start
        while cur <= today:
            stop = min(cur + timedelta(days=CHUNK_DAYS - 1), today)
            for b in _fetch(gw, sess, cur, stop):
                d = b.time.date()
                bars[d] = Bar(day_time(d), b.open, b.high, b.low, b.close, b.volume)
            cur = stop + timedelta(days=1)
        log.info("歷史日 K（%s）：%d 根", "日盤" if sess is Session.DAY else "夜盤", len(bars))
    _write_cache(path, data)
    return data[Session.DAY], data[Session.NIGHT]
