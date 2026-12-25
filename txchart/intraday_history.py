"""富果歷史分 K（台指期近月連續 1!，日盤＋夜盤）：分月下載、本機快取。

看盤程式要顯示近兩年的 5／10／15／30／60／240 分 K。只下載 5 分 K（約 24 個月 × 2 盤別 ≈ 48 次查詢），
其他週期都由 5 分 K 合成：所有週期都是 5 的倍數、而且都以盤別開盤時間為錨點切段，合成結果與富果官方
各週期的 K 完全相同（`txchart verify` 已確認 5/10/60 分 K 一致）。富果沒有 240 分 K，只能合成。

已結束的月份存在 ~/.txchart/cache/TXF_5m_YYYY-MM.json（回測 `txchart backtest --tf 5` 共用同一份），
之後啟動只重抓本月與上個月；某個月下載失敗就不存快取，下次啟動自動重抓，不會留下永久的洞。
"""

from __future__ import annotations

import json
import logging
import time as _time
from datetime import date, datetime, timedelta
from pathlib import Path

from .config import user_dir
from .models import Bar
from .sessions import TAIPEI, Session

log = logging.getLogger(__name__)

HISTORY_DAYS = 731  # 近兩年
BASE_TF = 5  # 下載的週期；其他分 K 由它合成
FINAL_AFTER_DAYS = 3  # 月份結束超過這幾天才視為定案、寫入快取（富果當天資料約 17:30 後才有）
PAUSE = 0.4  # 每次查詢間隔，避免超過富果的速率限制
RETRY_WAITS = (5, 15, 45)  # 查詢失敗（含 429 查詢太頻繁）時的等待秒數


def cache_dir() -> Path:
    return user_dir() / "cache"


def month_cache_path(directory: Path, tf: int | str, month: date) -> Path:
    return directory / f"TXF_{tf}m_{month:%Y-%m}.json"


def _months(start: date, end: date):
    month = date(start.year, start.month, 1)
    while month <= end:
        nxt = (month + timedelta(days=32)).replace(day=1)
        yield month, nxt
        month = nxt


def months_between(start: date, end: date) -> list[date]:
    """涵蓋 start～end 的每個月份（當月 1 日）。"""
    return [month for month, _ in _months(start, end)]


def _read_month(path: Path) -> list[Bar] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [Bar(datetime.fromisoformat(x[0]).astimezone(TAIPEI), *map(float, x[1:6])) for x in raw]
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, IndexError):
        log.warning("快取檔損毀，重新下載：%s", path)
        return None


def _write_month(path: Path, bars: list[Bar]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps([[b.time.isoformat(), b.open, b.high, b.low, b.close, b.volume] for b in bars]),
            encoding="utf-8",
        )
        tmp.replace(path)
    except OSError:
        log.warning("分 K 快取寫入失敗：%s", path)


def fetch_range(gw, start: date, end: date, tf: int | str, pause: float = PAUSE,
                waits: tuple[float, ...] = RETRY_WAITS, sleep=_time.sleep) -> list[Bar]:
    """下載一段期間的日盤＋夜盤 K（不含快取）。重試後仍失敗就丟出例外，呼叫端不要存快取。"""
    bars: list[Bar] = []
    for session in (Session.DAY, Session.NIGHT):
        for attempt in range(len(waits) + 1):
            try:
                bars += gw.historical_candles("TXF", "1!", start, end, tf, session)
                break
            except Exception as exc:  # noqa: BLE001
                if attempt == len(waits):
                    raise
                log.warning("歷史 %s 分 K %s %s～%s 下載失敗（%s），%g 秒後重試",
                            tf, session.value, start, end, exc, waits[attempt])
                sleep(waits[attempt])
        sleep(pause)
    return bars


def _is_final(month: date, today: date) -> bool:
    nxt = (month + timedelta(days=32)).replace(day=1)
    return today >= nxt + timedelta(days=FINAL_AFTER_DAYS)


def cached_month(month: date, tf: int | str, directory: Path | None, today: date) -> list[Bar] | None:
    """已定案月份的快取；沒有快取或月份還沒定案回傳 None。"""
    return _read_month(month_cache_path(directory, tf, month)) if directory and _is_final(month, today) else None


def load_month(gw, month: date, tf: int | str = BASE_TF, directory: Path | None = None, today: date | None = None,
               pause: float = PAUSE, sleep=_time.sleep, waits: tuple[float, ...] = RETRY_WAITS) -> list[Bar]:
    """一個月的日盤＋夜盤 K：已定案的月份讀快取，否則下載（定案的存快取）。下載失敗丟出例外、不存快取。"""
    today = today or datetime.now(TAIPEI).date()
    bars = cached_month(month, tf, directory, today)
    if bars is None:
        last = (month + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        bars = fetch_range(gw, month, last, tf, pause=pause, waits=waits, sleep=sleep)
        if directory and _is_final(month, today):
            _write_month(month_cache_path(directory, tf, month), bars)
        log.info("下載 %s 分 K %s：%d 根", tf, f"{month:%Y-%m}", len(bars))
    return bars


def load_bars(
    gw,
    start: date,
    end: date,
    tf: int | str = BASE_TF,
    directory: Path | None = None,
    today: date | None = None,
    pause: float = PAUSE,
    sleep=_time.sleep,
    progress=None,
) -> list[Bar]:
    """start～end（含）的分 K，依時間排序。已定案的月份讀快取，其餘向富果下載。

    某個月重試後仍失敗會跳過（記 log、不存快取）；之後的月份也不再下載（多半是查詢太頻繁或權限問題，
    繼續硬抓只會一直等待重試），只讀快取。缺的月份下次啟動會自動補。
    """
    today = today or datetime.now(TAIPEI).date()
    merged: dict[datetime, Bar] = {}
    months = months_between(start, end)
    failed = 0
    for i, month in enumerate(months, 1):
        bars = cached_month(month, tf, directory, today)
        if bars is None:
            if failed:
                failed += 1
                continue
            try:
                bars = load_month(gw, month, tf, directory, today, pause=pause, sleep=sleep)
            except Exception:  # noqa: BLE001
                log.exception("歷史 %s 分 K %s 下載失敗，下次啟動再補", tf, f"{month:%Y-%m}")
                failed += 1
                continue
        if progress:
            progress(i, len(months), month, len(bars))
        for b in bars:
            merged[b.time] = b
    lo = datetime.combine(start, datetime.min.time(), TAIPEI) - timedelta(hours=9)  # 含前一晚夜盤
    hi = datetime.combine(end + timedelta(days=1), datetime.min.time(), TAIPEI) + timedelta(hours=5)
    out = [merged[t] for t in sorted(merged) if lo <= t < hi]
    if failed:
        log.warning("歷史 %s 分 K 有 %d 個月沒下載成功", tf, failed)
    return out


def load_intraday_history(gw, days: int = HISTORY_DAYS, today: date | None = None,
                          directory: Path | None = None, **kw) -> list[Bar]:
    """近 days 天的 5 分 K（給 CandleStore.set_intraday_history）。"""
    today = today or datetime.now(TAIPEI).date()
    bars = load_bars(gw, today - timedelta(days=days), today, BASE_TF,
                     directory=directory or cache_dir(), today=today, **kw)
    if bars:
        log.info("歷史 5 分 K：%d 根（%s ～ %s）", len(bars), bars[0].time.date(), bars[-1].time.date())
    return bars
