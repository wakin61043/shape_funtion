"""日 K／週 K／月 K。

- 日 K 以「交易日」為單位（與富果相同：夜盤歸下一個營業日，週五夜盤歸週一）。
  預設只含日盤（一般交易時段，與期交所、富果的日 K 相同）；設定「日週月 K 含夜盤」時，
  前一晚的夜盤併入隔天那根日 K（開盤價＝夜盤開盤價）。
- 週 K 的時間是該週週一、月 K 是當月 1 日，都由日 K 合成（富果也是這樣標日期）。
- 較早的日子用富果歷史日 K（近月連續 1!，換月沒有做價差調整，換月日可能有跳空），
  富果最後一個交易日（含）之後改用 1 分 K 合成，盤中即時更新。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime, time, timedelta

from .models import Bar
from .sessions import TAIPEI, TX_SCHEDULE, Schedule, Session, session_of, trading_day


def day_time(d: date) -> datetime:
    """日週月 K 的 K 棒時間：該日 00:00（台北）。"""
    return datetime.combine(d, time(0), TAIPEI)


def period_key(d: date, tf: str) -> date:
    if tf == "W":
        return d - timedelta(days=d.weekday())
    if tf == "M":
        return d.replace(day=1)
    return d


def count_day(ts: datetime, with_night: bool, sched: Schedule = TX_SCHEDULE) -> date | None:
    """這個時間的成交算在哪個交易日的日 K；不算（休市、或不含夜盤時的夜盤）回傳 None。"""
    win = session_of(ts, sched)
    if win is None or (not with_night and win.session is Session.NIGHT):
        return None
    return trading_day(ts, sched)


def minutes_to_daily(minutes: Iterable[Bar], with_night: bool, sched: Schedule = TX_SCHEDULE) -> dict[date, Bar]:
    """依時間排序的 1 分 K → 每個交易日一根日 K。"""
    out: dict[date, Bar] = {}
    for b in minutes:
        td = count_day(b.time, with_night, sched)
        if td is None:
            continue
        cur = out.get(td)
        if cur is None:
            nb = b.copy()
            nb.time = day_time(td)
            out[td] = nb
        else:
            cur.merge(b)
    return out


def combine_history(regular: Mapping[date, Bar], night: Mapping[date, Bar], with_night: bool) -> dict[date, Bar]:
    """富果歷史日 K（日盤、夜盤分開）→ 依設定合成的日 K。"""
    if not with_night:
        return {d: _at(b, d) for d, b in regular.items()}
    out: dict[date, Bar] = {}
    for d in sorted(set(regular) | set(night)):
        n, r = night.get(d), regular.get(d)
        if n is not None and r is not None:
            bar = _at(n, d)
            bar.merge(r)
        else:
            bar = _at(n or r, d)
        out[d] = bar
    return out


def _at(bar: Bar, d: date) -> Bar:
    b = bar.copy()
    b.time = day_time(d)
    return b


def build_daily(history: Mapping[date, Bar], from_minutes: Mapping[date, Bar]) -> list[Bar]:
    """歷史日 K 與 1 分 K 合成的日 K 合併：歷史最後一天（含）之後以 1 分 K 為準。"""
    cutoff = max(history) if history else None
    merged = dict(history)
    for d, b in from_minutes.items():
        if cutoff is None or d >= cutoff or d not in merged:
            merged[d] = b
    return [merged[d].copy() for d in sorted(merged)]


def aggregate(daily: Iterable[Bar], tf: str) -> list[Bar]:
    """日 K → 週 K／月 K。"""
    out: list[Bar] = []
    for b in daily:
        t = day_time(period_key(b.time.date(), tf))
        if out and out[-1].time == t:
            out[-1].merge(b)
        else:
            nb = b.copy()
            nb.time = t
            out.append(nb)
    return out
