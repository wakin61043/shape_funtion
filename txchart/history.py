"""歷史 1 分 K 下載：歷史 API（過去交易日）＋盤中 API（今天尚未入歷史庫的部分）。"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from .contracts import NEAR_MONTH, Contract
from .fugle_api import FugleGateway
from .models import Bar
from .sessions import TAIPEI, Session

log = logging.getLogger(__name__)

# 富果限制單次查詢需小於一年；分 K 資料量大，保守地每 7 天一段
CHUNK_DAYS = 7


def _date_chunks(start: date, end: date, days: int = CHUNK_DAYS):
    cur = start
    while cur <= end:
        stop = min(cur + timedelta(days=days - 1), end)
        yield cur, stop
        cur = stop + timedelta(days=1)


def fetch_history(
    gw: FugleGateway,
    days: int = 20,
    timeframe: int | str = 1,
    product: str = "TXF",
    today: date | None = None,
    contract_month: str = NEAR_MONTH,
) -> list[Bar]:
    """抓最近 days 個日曆天的歷史 K（日盤＋夜盤），依時間排序。

    預設 contract_month=1!（近月連續，即 FITXN*1）：跨過結算日時，
    結算前用舊近月、結算後用新近月，不會在換月後把次月的冷清行情當成歷史。
    """
    today = today or datetime.now(TAIPEI).date()
    start = today - timedelta(days=days)
    merged: dict[datetime, Bar] = {}
    for s, e in _date_chunks(start, today):
        for session in (Session.DAY, Session.NIGHT):
            bars = gw.historical_candles(product, contract_month, s, e, timeframe, session)
            log.debug("歷史 %s %s %s~%s %s：%d 根", product, contract_month, s, e, session.value, len(bars))
            for b in bars:
                merged[b.time] = b
    return [merged[t] for t in sorted(merged)]


def fetch_today(gw: FugleGateway, contract: Contract) -> list[Bar]:
    """盤中 API 的今日 1 分 K（日盤＋最近一次夜盤）。"""
    merged: dict[datetime, Bar] = {}
    for session in (Session.NIGHT, Session.DAY):
        for b in gw.intraday_candles(contract.symbol, session, 1):
            merged[b.time] = b
    return [merged[t] for t in sorted(merged)]


def load_minutes(gw: FugleGateway, contract: Contract, days: int = 20) -> list[Bar]:
    merged = {b.time: b for b in fetch_history(gw, days)}
    for b in fetch_today(gw, contract):
        merged[b.time] = b  # 盤中資料較新，覆蓋同時間的歷史資料
    return [merged[t] for t in sorted(merged)]
