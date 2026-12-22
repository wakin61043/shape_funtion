"""交易時段與 K 棒時間切段。預設是台指期；其他商品（股票、外匯期貨…）用各自的 Schedule。

日盤 08:45–13:45，夜盤 15:00–翌日 05:00（台北時間）。
多分鐘 K 一律以「所屬盤別的開盤時間」為錨點切段，例如 60 分 K 日盤為
08:45、09:45 … 12:45，夜盤為 15:00、16:00 … 04:00；240 分 K 日盤為 08:45、12:45，
夜盤為 15:00、19:00、23:00、03:00（每盤最後一根較短）。收盤那一刻
（13:45:00、05:00:00）的成交（收盤集合競價）併入最後一根。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo("Asia/Taipei")

DAY_OPEN = time(8, 45)
DAY_CLOSE = time(13, 45)
NIGHT_OPEN = time(15, 0)
NIGHT_CLOSE = time(5, 0)

TIMEFRAMES = (1, 5, 10, 15, 30, 60, 240)  # 分 K（近期由 1 分 K 合成，更早的由富果歷史 5 分 K 合成）
PERIODS = ("D", "W", "M")  # 日 K、週 K、月 K（歷史用富果日 K，當天由 1 分 K 即時更新）
ALL_TIMEFRAMES: tuple[int | str, ...] = (*TIMEFRAMES, *PERIODS)


def parse_tf(value) -> int | str:
    """把網址參數／設定值轉成週期：分 K 為整數，日週月為 "D"/"W"/"M"。不認得就丟 ValueError。"""
    text = str(value).strip().upper()
    if text in PERIODS:
        return text
    tf = int(text)
    if tf not in TIMEFRAMES:
        raise ValueError(f"不支援的週期：{value}")
    return tf


class Session(str, Enum):
    DAY = "day"
    NIGHT = "night"


@dataclass(frozen=True, slots=True)
class SessionWindow:
    session: Session
    start: datetime
    end: datetime

    @property
    def minutes(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)


def to_taipei(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=TAIPEI)
    return dt.astimezone(TAIPEI)


@dataclass(frozen=True, slots=True)
class Schedule:
    """一個商品的交易時段。沒有夜盤的商品 night_open／night_close 為 None。

    grace：收盤後幾分鐘內的資料仍併入最後一根（股票收盤集合競價可能延後到 13:33，指數收盤值也較晚）。
    """

    day_open: time = DAY_OPEN
    day_close: time = DAY_CLOSE
    night_open: time | None = NIGHT_OPEN
    night_close: time | None = NIGHT_CLOSE
    grace: int = 0

    @property
    def has_night(self) -> bool:
        return self.night_open is not None and self.night_close is not None

    @property
    def sessions(self) -> tuple[Session, ...]:
        return (Session.DAY, Session.NIGHT) if self.has_night else (Session.DAY,)

    def session_of(self, dt: datetime) -> SessionWindow | None:
        """回傳 dt 所屬的盤別時段；不在交易時段（含收盤瞬間以外的休息時間）回傳 None。

        收盤瞬間（台指期 13:45:00、05:00:00）視為仍屬該盤，以便收盤集合競價併入最後一根。
        """
        dt = to_taipei(dt)
        d = dt.date()
        t = dt.timetz().replace(tzinfo=None)

        start = datetime.combine(d, self.day_open, TAIPEI)
        end = datetime.combine(d, self.day_close, TAIPEI)
        if start <= dt <= end + timedelta(minutes=self.grace):
            return SessionWindow(Session.DAY, start, end)
        if not self.has_night:
            return None
        if t >= self.night_open:
            start = datetime.combine(d, self.night_open, TAIPEI)
            return SessionWindow(Session.NIGHT, start, datetime.combine(d + timedelta(days=1), self.night_close, TAIPEI))
        if t <= self.night_close:
            start = datetime.combine(d - timedelta(days=1), self.night_open, TAIPEI)
            return SessionWindow(Session.NIGHT, start, datetime.combine(d, self.night_close, TAIPEI))
        return None

    def to_json(self) -> dict[str, list[int] | None]:
        """給前端：各盤開收盤時間（當天 00:00 起的秒數）。"""
        sec = lambda t: t.hour * 3600 + t.minute * 60  # noqa: E731
        return {
            "day": [sec(self.day_open), sec(self.day_close)],
            "night": [sec(self.night_open), sec(self.night_close)] if self.has_night else None,
        }


TX_SCHEDULE = Schedule()  # 台指期
STOCK_SCHEDULE = Schedule(time(9, 0), time(13, 30), None, None, grace=5)  # 上市櫃股票、ETF、權證、指數
EMERGING_SCHEDULE = Schedule(time(9, 0), time(15, 0), None, None, grace=1)  # 興櫃


def session_of(dt: datetime, sched: Schedule = TX_SCHEDULE) -> SessionWindow | None:
    return sched.session_of(dt)


def bucket_start(dt: datetime, timeframe: int, sched: Schedule = TX_SCHEDULE) -> datetime | None:
    """dt 所屬的 timeframe 分 K 起始時間；非交易時段回傳 None。"""
    win = sched.session_of(dt)
    if win is None:
        return None
    dt = to_taipei(dt)
    offset_min = int((dt - win.start).total_seconds() // 60)
    last_index = (win.minutes - 1) // timeframe
    index = min(offset_min // timeframe, last_index)
    return win.start + timedelta(minutes=index * timeframe)


def trading_day(dt: datetime, sched: Schedule = TX_SCHEDULE) -> date | None:
    """富果歷史 API 的「交易日」：夜盤歸屬下一個營業日（週五夜盤歸週一）。

    只處理週末，國定假日不在此判斷（查無資料時 API 回 404，呼叫端視為空）。
    """
    win = sched.session_of(dt)
    if win is None:
        return None
    if win.session is Session.DAY:
        return win.start.date()
    d = win.start.date() + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def current_session(now: datetime | None = None, sched: Schedule = TX_SCHEDULE) -> Session | None:
    now = to_taipei(now or datetime.now(TAIPEI))
    win = sched.session_of(now)
    return win.session if win else None
