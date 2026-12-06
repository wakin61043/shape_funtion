"""多週期 K 線倉庫：保存 1 分 K，並即時維護 5/10/15/60 分 K 與日／週／月 K。

即時成交只需呼叫 apply_trade；完成的 1 分 K（例如 API 回補）用 upsert_minute。
每次有 K 棒變動都會通知監聽者 (timeframe, bar, is_new)，讓圖表只更新最後一根。
"""

from __future__ import annotations

import bisect
import threading
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta

from .aggregate import resample
from .models import Bar
from .periods import aggregate, build_daily, combine_history, count_day, day_time, minutes_to_daily, period_key
from .sessions import PERIODS, TIMEFRAMES, bucket_start, to_taipei

Listener = Callable[[int | str, Bar, bool], None]


class CandleStore:
    def __init__(self, timeframes: Iterable[int] = TIMEFRAMES):
        tfs = sorted(set(timeframes) | {1})
        self.timeframes = tuple(tfs)
        self._bars: dict[int | str, list[Bar]] = {tf: [] for tf in (*self.timeframes, *PERIODS)}
        self.with_night = False  # 日週月 K 是否含夜盤
        self._hist_regular: dict = {}  # 富果歷史日 K（日盤），date → Bar
        self._hist_night: dict = {}  # 富果歷史日 K（夜盤），date → Bar
        self._listeners: list[Listener] = []
        self._reset_listeners: list[Callable[[], None]] = []
        self._period_reset_listeners: list[Callable[[], None]] = []
        self._lock = threading.RLock()

    # ---- 讀取 -------------------------------------------------------------
    def bars(self, timeframe: int | str) -> list[Bar]:
        with self._lock:
            return [b.copy() for b in self._bars[timeframe]]

    def last(self, timeframe: int | str) -> Bar | None:
        with self._lock:
            series = self._bars[timeframe]
            return series[-1].copy() if series else None

    def subscribe(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def subscribe_reset(self, listener: Callable[[], None]) -> None:
        """整批重載（啟動、換月）後呼叫，圖表應重新讀取 bars()。"""
        self._reset_listeners.append(listener)

    def subscribe_period_reset(self, listener: Callable[[], None]) -> None:
        """只有日週月 K 整批重算（歷史日 K 下載完成、切換含夜盤）時呼叫，分 K 不受影響。"""
        self._period_reset_listeners.append(listener)

    # ---- 寫入 -------------------------------------------------------------
    def load_minutes(self, minutes: Iterable[Bar]) -> None:
        """整批載入 1 分 K（會覆蓋現有資料），並重新合成各週期。"""
        ordered = sorted((b.copy() for b in minutes), key=lambda b: b.time)
        dedup: list[Bar] = []
        for b in ordered:
            if dedup and dedup[-1].time == b.time:
                dedup[-1] = b
            else:
                dedup.append(b)
        with self._lock:
            self._bars[1] = dedup
            for tf in self.timeframes:
                if tf != 1:
                    self._bars[tf] = resample(dedup, tf)
            self._rebuild_periods()
        self._fire_reset()

    def set_daily_history(self, regular: dict, night: dict) -> None:
        """放入富果歷史日 K（date → Bar，日盤與夜盤分開），重新合成日週月 K。"""
        with self._lock:
            self._hist_regular = dict(regular)
            self._hist_night = dict(night)
            self._rebuild_periods()
        self._fire_reset(periods_only=True)

    def set_daily_night(self, with_night: bool) -> None:
        """切換日週月 K 是否含夜盤。"""
        with_night = bool(with_night)
        with self._lock:
            if with_night == self.with_night:
                return
            self.with_night = with_night
            self._rebuild_periods()
        self._fire_reset(periods_only=True)

    def _fire_reset(self, periods_only: bool = False) -> None:
        for fn in list(self._period_reset_listeners if periods_only else self._reset_listeners):
            fn()

    def upsert_minute(self, bar: Bar) -> None:
        """新增或覆蓋一根 1 分 K（以 API 完成的 K 為準），並更新上層週期。"""
        bar = bar.copy()
        bar.time = to_taipei(bar.time)
        with self._lock:
            series = self._bars[1]
            times = [b.time for b in series]
            i = bisect.bisect_left(times, bar.time)
            if i < len(series) and series[i].time == bar.time:
                series[i] = bar
                is_new = False
            else:
                series.insert(i, bar)
                is_new = i == len(series) - 1
            self._emit(1, bar, is_new)
            for tf in self.timeframes:
                if tf != 1:
                    self._rebuild_bucket(tf, bar.time)
            self._rebuild_day(bar.time)

    def apply_trade(self, ts: datetime, price: float, size: float) -> bool:
        """套用一筆即時成交。非交易時段或過舊（早於最後一根 1 分 K）回傳 False。"""
        minute = bucket_start(ts, 1)
        if minute is None:
            return False
        with self._lock:
            series = self._bars[1]
            if series and minute < series[-1].time:
                return False
            if series and series[-1].time == minute:
                series[-1].apply_trade(price, size)
                self._emit(1, series[-1], False)
            else:
                series.append(Bar(minute, price, price, price, price, size))
                self._emit(1, series[-1], True)
            for tf in self.timeframes:
                if tf == 1:
                    continue
                self._apply_trade_tf(tf, ts, price, size)
            self._apply_trade_periods(ts, price, size)
        return True

    # ---- 內部 -------------------------------------------------------------
    def _apply_trade_tf(self, tf: int, ts: datetime, price: float, size: float) -> None:
        start = bucket_start(ts, tf)
        series = self._bars[tf]
        if series and series[-1].time == start:
            series[-1].apply_trade(price, size)
            self._emit(tf, series[-1], False)
        else:
            series.append(Bar(start, price, price, price, price, size))
            self._emit(tf, series[-1], True)

    def _rebuild_periods(self) -> None:
        hist = combine_history(self._hist_regular, self._hist_night, self.with_night)
        daily = build_daily(hist, minutes_to_daily(self._bars[1], self.with_night))
        self._bars["D"] = daily
        self._bars["W"] = aggregate(daily, "W")
        self._bars["M"] = aggregate(daily, "M")

    def _apply_trade_periods(self, ts: datetime, price: float, size: float) -> None:
        td = count_day(ts, self.with_night)
        if td is None:
            return
        for tf in PERIODS:
            start = day_time(period_key(td, tf))
            series = self._bars[tf]
            if series and series[-1].time == start:
                series[-1].apply_trade(price, size)
                self._emit(tf, series[-1], False)
            elif not series or start > series[-1].time:
                series.append(Bar(start, price, price, price, price, size))
                self._emit(tf, series[-1], True)

    def _rebuild_day(self, minute_time: datetime) -> None:
        """1 分 K 被修正（回補）後，重算它所屬交易日的日 K 與所在週、月。"""
        td = count_day(minute_time, self.with_night)
        if td is None:
            return
        series = self._bars["D"]
        # 富果歷史日 K 最後一天之前的日子以歷史為準，不用 1 分 K 覆蓋
        hist_dates = self._hist_regular.keys() | (self._hist_night.keys() if self.with_night else set())
        if hist_dates and td < max(hist_dates):
            return
        minutes = self._bars[1]
        times = [b.time for b in minutes]
        lo = bisect.bisect_left(times, day_time(td) - timedelta(days=4))  # 夜盤可能在好幾天前（連假）
        day = minutes_to_daily(minutes[lo:], self.with_night).get(td)
        if day is None:
            return
        self._replace(series, day, "D")
        for tf in ("W", "M"):
            start = day_time(period_key(td, tf))
            members = [b for b in series if day_time(period_key(b.time.date(), tf)) == start]
            self._replace(self._bars[tf], aggregate(members, tf)[0], tf)

    def _replace(self, series: list[Bar], bar: Bar, tf: int | str) -> None:
        stimes = [b.time for b in series]
        j = bisect.bisect_left(stimes, bar.time)
        if j < len(series) and series[j].time == bar.time:
            series[j] = bar
            is_new = False
        else:
            series.insert(j, bar)
            is_new = j == len(series) - 1
        self._emit(tf, bar, is_new)

    def _rebuild_bucket(self, tf: int, minute_time: datetime) -> None:
        start = bucket_start(minute_time, tf)
        if start is None:
            return
        minutes = self._bars[1]
        times = [b.time for b in minutes]
        lo = bisect.bisect_left(times, start)
        members = []
        for b in minutes[lo:]:
            if bucket_start(b.time, tf) != start:
                break
            members.append(b)
        if not members:
            return
        rebuilt = resample(members, tf)[0]
        series = self._bars[tf]
        stimes = [b.time for b in series]
        j = bisect.bisect_left(stimes, start)
        if j < len(series) and series[j].time == start:
            series[j] = rebuilt
            is_new = False
        else:
            series.insert(j, rebuilt)
            is_new = j == len(series) - 1
        self._emit(tf, rebuilt, is_new)

    def _emit(self, tf: int | str, bar: Bar, is_new: bool) -> None:
        snapshot = bar.copy()
        for fn in list(self._listeners):
            fn(tf, snapshot, is_new)
