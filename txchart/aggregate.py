"""1 分 K → N 分 K 合成。"""

from __future__ import annotations

from collections.abc import Iterable

from .models import Bar
from .sessions import TX_SCHEDULE, Schedule, bucket_start


def resample(bars: Iterable[Bar], timeframe: int, sched: Schedule = TX_SCHEDULE) -> list[Bar]:
    """把依時間排序的 1 分 K 合成為 timeframe 分 K（依盤別開盤時間切段）。

    非交易時段的 K 棒會被丟棄。
    """
    out: list[Bar] = []
    for bar in bars:
        start = bucket_start(bar.time, timeframe, sched)
        if start is None:
            continue
        if out and out[-1].time == start:
            out[-1].merge(bar)
        elif out and start < out[-1].time:
            raise ValueError(f"K 棒未依時間排序：{bar.time} 早於 {out[-1].time}")
        else:
            agg = bar.copy()
            agg.time = start
            out.append(agg)
    return out
