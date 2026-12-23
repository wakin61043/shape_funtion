"""多週期 K 線倉庫：保存 1 分 K，並即時維護 5/10/15/30/60/240 分 K 與日／週／月 K。

分 K 的近期（1 分 K 涵蓋的那幾天）由 1 分 K 合成；更早的部分用富果歷史 5 分 K 合成
（set_intraday_history，約兩年），兩段在「1 分 K 第一個完整盤別的開盤時間」接起來。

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
from .sessions import PERIODS, TIMEFRAMES, TX_SCHEDULE, Schedule, bucket_start, session_of, to_taipei

Listener = Callable[[int | str, Bar, bool], None]


def _time_of(bar: Bar) -> datetime:
    return bar.time


class CandleStore:
    def __init__(self, timeframes: Iterable[int] = TIMEFRAMES, schedule: Schedule = TX_SCHEDULE):
        self.schedule = schedule
        tfs = sorted(set(timeframes) | {1})
        self.timeframes = tuple(tfs)
        self._bars: dict[int | str, list[Bar]] = {tf: [] for tf in (*self.timeframes, *PERIODS)}
        self.with_night = False  # 日週月 K 是否含夜盤
        self._hist_regular: dict = {}  # 富果歷史日 K（日盤），date → Bar
        self._hist_night: dict = {}  # 富果歷史日 K（夜盤），date → Bar
        self._hist_intraday: dict[int, list[Bar]] = {}  # 富果歷史 5 分 K 合成的各週期分 K
        self._listeners: list[Listener] = []
        self._reset_listeners: list[Callable[[], None]] = []
        self._partial_reset_listeners: list[Callable[[tuple], None]] = []
        self._trade_listeners: list[Callable[[datetime, float], None]] = []
        self._lock = threading.RLock()

    # ---- 讀取 -------------------------------------------------------------
    def bars(self, timeframe: int | str) -> list[Bar]:
        with self._lock:
            return [b.copy() for b in self._bars[timeframe]]

    def page(self, timeframe: int | str, limit: int, before: datetime | None = None) -> tuple[list[Bar], bool]:
        """time 早於 before（沒給就是全部）的最後 limit 根，以及更早是否還有 K 棒。給圖表分批載入用。"""
        with self._lock:
            series = self._bars[timeframe]
            hi = len(series) if before is None else bisect.bisect_left(series, before, key=_time_of)
            lo = max(0, hi - max(1, limit))
            return [b.copy() for b in series[lo:hi]], lo > 0

    def tail(self, timeframe: int | str, limit: int, until: datetime | None = None) -> list[Bar]:
        """time 不晚於 until（沒給就是全部）的最後 limit 根。"""
        with self._lock:
            series = self._bars[timeframe]
            hi = len(series) if until is None else bisect.bisect_right(series, until, key=_time_of)
            return [b.copy() for b in series[max(0, hi - limit):hi]]

    def locate(self, timeframe: int | str, ref: datetime, times: Iterable[datetime]) -> list[tuple[int, datetime, datetime | None] | None]:
        """繪圖用：每個時間落在哪一根 K（time 不晚於它的最後一根），回傳
        (相對 ref 那根的根數差, 那根的時間, 下一根的時間)；比最早一根還早回傳 None。
        前端只載入最近幾千根，畫在更早的圖形靠這個算出正確位置。"""
        with self._lock:
            series = self._bars[timeframe]
            base = bisect.bisect_left(series, ref, key=_time_of)
            out: list[tuple[int, datetime, datetime | None] | None] = []
            for t in times:
                i = bisect.bisect_right(series, t, key=_time_of) - 1
                if i < 0:
                    out.append(None)
                    continue
                nxt = series[i + 1].time if i + 1 < len(series) else None
                out.append((i - base, series[i].time, nxt))
            return out

    def last(self, timeframe: int | str) -> Bar | None:
        with self._lock:
            series = self._bars[timeframe]
            return series[-1].copy() if series else None

    def subscribe(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def subscribe_trade(self, listener: Callable[[datetime, float], None]) -> None:
        """每筆即時成交套用到 K 棒之後呼叫 (時間, 價格)。斷線重連時，會等漏掉的 K 棒補完才接著送。"""
        self._trade_listeners.append(listener)

    def subscribe_reset(self, listener: Callable[[], None]) -> None:
        """整批重載（啟動、換月）後呼叫，圖表應重新讀取 bars()。"""
        self._reset_listeners.append(listener)

    def subscribe_partial_reset(self, listener: Callable[[tuple], None]) -> None:
        """只有部分週期整批重算時呼叫，參數為那些週期：日週月 K（歷史日 K 下載完成、切換含夜盤），
        或 5 分以上的分 K（歷史分 K 下載完成）。其他週期不受影響。"""
        self._partial_reset_listeners.append(listener)

    def subscribe_period_reset(self, listener: Callable[[], None]) -> None:
        """只在日週月 K 整批重算時呼叫。"""
        self._partial_reset_listeners.append(lambda tfs: listener() if set(tfs) & set(PERIODS) else None)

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
                    self._bars[tf] = self._compose(tf, dedup)
            self._rebuild_periods()
        self._fire_reset()

    def set_intraday_history(self, bars5: Iterable[Bar]) -> None:
        """放入富果歷史 5 分 K（約兩年），合成 5 分以上各週期較早的部分；近期仍以 1 分 K 為準。"""
        ordered = sorted((b.copy() for b in bars5), key=_time_of)
        base: list[Bar] = []
        for b in ordered:
            b.time = to_taipei(b.time)
            if base and base[-1].time == b.time:
                base[-1] = b
            else:
                base.append(b)
        tfs = tuple(tf for tf in self.timeframes if tf != 1 and tf % 5 == 0)
        hist = {tf: base if tf == 5 else resample(base, tf, self.schedule) for tf in tfs}
        with self._lock:
            self._hist_intraday = hist
            for tf in tfs:
                self._bars[tf] = self._compose(tf, self._bars[1])
        self._fire_partial_reset(tfs)

    def set_daily_history(self, regular: dict, night: dict) -> None:
        """放入富果歷史日 K（date → Bar，日盤與夜盤分開），重新合成日週月 K。"""
        with self._lock:
            self._hist_regular = dict(regular)
            self._hist_night = dict(night)
            self._rebuild_periods()
        self._fire_partial_reset(PERIODS)

    def set_daily_night(self, with_night: bool) -> None:
        """切換日週月 K 是否含夜盤。"""
        with_night = bool(with_night)
        with self._lock:
            if with_night == self.with_night:
                return
            self.with_night = with_night
            self._rebuild_periods()
        self._fire_partial_reset(PERIODS)

    def _fire_reset(self) -> None:
        for fn in list(self._reset_listeners):
            fn()

    def _fire_partial_reset(self, tfs: tuple) -> None:
        for fn in list(self._partial_reset_listeners):
            fn(tuple(tfs))

    def upsert_minute(self, bar: Bar) -> None:
        """新增或覆蓋一根 1 分 K（以 API 完成的 K 為準），並更新上層週期。"""
        bar = bar.copy()
        bar.time = to_taipei(bar.time)
        with self._lock:
            series = self._bars[1]
            i = bisect.bisect_left(series, bar.time, key=_time_of)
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
        minute = bucket_start(ts, 1, self.schedule)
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
        for fn in self._trade_listeners:  # 不在鎖裡呼叫，監聽者可以再讀 K 棒
            fn(ts, price)
        return True

    # ---- 內部 -------------------------------------------------------------
    def _compose(self, tf: int, minutes: list[Bar]) -> list[Bar]:
        """歷史分 K（較早）＋ 1 分 K 合成（近期）。"""
        derived = resample(minutes, tf, self.schedule)
        hist = self._hist_intraday.get(tf)
        if not hist:
            return derived
        if not minutes:
            return [b.copy() for b in hist]
        cutoff = minutes[0].time
        win = session_of(cutoff, self.schedule)
        if win is not None:
            cutoff = win.start
            if minutes[0].time != win.start:
                # 1 分 K 從盤中才開始：這一盤若歷史有資料就用歷史的，1 分 K 從下一盤接手
                i = bisect.bisect_left(hist, win.start, key=_time_of)
                if i < len(hist) and hist[i].time < win.end:
                    cutoff = win.end
        head = hist[: bisect.bisect_left(hist, cutoff, key=_time_of)]
        return [b.copy() for b in head] + [b for b in derived if b.time >= cutoff]

    def _apply_trade_tf(self, tf: int, ts: datetime, price: float, size: float) -> None:
        start = bucket_start(ts, tf, self.schedule)
        series = self._bars[tf]
        if series and series[-1].time == start:
            series[-1].apply_trade(price, size)
            self._emit(tf, series[-1], False)
        else:
            series.append(Bar(start, price, price, price, price, size))
            self._emit(tf, series[-1], True)

    def _rebuild_periods(self) -> None:
        hist = combine_history(self._hist_regular, self._hist_night, self.with_night)
        daily = build_daily(hist, minutes_to_daily(self._bars[1], self.with_night, self.schedule))
        self._bars["D"] = daily
        self._bars["W"] = aggregate(daily, "W")
        self._bars["M"] = aggregate(daily, "M")

    def _apply_trade_periods(self, ts: datetime, price: float, size: float) -> None:
        td = count_day(ts, self.with_night, self.schedule)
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
        td = count_day(minute_time, self.with_night, self.schedule)
        if td is None:
            return
        series = self._bars["D"]
        # 富果歷史日 K 最後一天之前的日子以歷史為準，不用 1 分 K 覆蓋
        hist_dates = self._hist_regular.keys() | (self._hist_night.keys() if self.with_night else set())
        if hist_dates and td < max(hist_dates):
            return
        minutes = self._bars[1]
        lo = bisect.bisect_left(minutes, day_time(td) - timedelta(days=4), key=_time_of)  # 夜盤可能在好幾天前（連假）
        day = minutes_to_daily(minutes[lo:], self.with_night, self.schedule).get(td)
        if day is None:
            return
        self._replace(series, day, "D")
        for tf in ("W", "M"):
            start = day_time(period_key(td, tf))
            members = [b for b in series if day_time(period_key(b.time.date(), tf)) == start]
            self._replace(self._bars[tf], aggregate(members, tf)[0], tf)

    def _replace(self, series: list[Bar], bar: Bar, tf: int | str) -> None:
        j = bisect.bisect_left(series, bar.time, key=_time_of)
        if j < len(series) and series[j].time == bar.time:
            series[j] = bar
            is_new = False
        else:
            series.insert(j, bar)
            is_new = j == len(series) - 1
        self._emit(tf, bar, is_new)

    def _rebuild_bucket(self, tf: int, minute_time: datetime) -> None:
        start = bucket_start(minute_time, tf, self.schedule)
        if start is None:
            return
        minutes = self._bars[1]
        lo = bisect.bisect_left(minutes, start, key=_time_of)
        members = []
        for b in minutes[lo:]:
            if bucket_start(b.time, tf, self.schedule) != start:
                break
            members.append(b)
        if not members:
            return
        rebuilt = resample(members, tf, self.schedule)[0]
        series = self._bars[tf]
        j = bisect.bisect_left(series, start, key=_time_of)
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
