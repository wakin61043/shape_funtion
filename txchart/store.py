"""多週期 K 線倉庫：保存 1 分 K，並即時維護 5/10/60 分 K。

即時成交只需呼叫 apply_trade；完成的 1 分 K（例如 API 回補）用 upsert_minute。
每次有 K 棒變動都會通知監聽者 (timeframe, bar, is_new)，讓圖表只更新最後一根。
"""

from __future__ import annotations

import bisect
import threading
from collections.abc import Callable, Iterable
from datetime import datetime

from .aggregate import resample
from .models import Bar
from .sessions import TIMEFRAMES, bucket_start, to_taipei

Listener = Callable[[int, Bar, bool], None]


class CandleStore:
    def __init__(self, timeframes: Iterable[int] = TIMEFRAMES):
        tfs = sorted(set(timeframes) | {1})
        self.timeframes = tuple(tfs)
        self._bars: dict[int, list[Bar]] = {tf: [] for tf in self.timeframes}
        self._listeners: list[Listener] = []
        self._reset_listeners: list[Callable[[], None]] = []
        self._lock = threading.RLock()

    # ---- 讀取 -------------------------------------------------------------
    def bars(self, timeframe: int) -> list[Bar]:
        with self._lock:
            return [b.copy() for b in self._bars[timeframe]]

    def last(self, timeframe: int) -> Bar | None:
        with self._lock:
            series = self._bars[timeframe]
            return series[-1].copy() if series else None

    def subscribe(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def subscribe_reset(self, listener: Callable[[], None]) -> None:
        """整批重載（啟動、換月）後呼叫，圖表應重新讀取 bars()。"""
        self._reset_listeners.append(listener)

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
        for fn in list(self._reset_listeners):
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

    def _emit(self, tf: int, bar: Bar, is_new: bool) -> None:
        snapshot = bar.copy()
        for fn in list(self._listeners):
            fn(tf, snapshot, is_new)
