"""盤中 VWAP 與標準差通道、開盤區間。

* VWAP：每一盤（日盤、夜盤分開）從開盤起累計 Σ(典型價×量)/Σ量，典型價＝(高+低+收)/3。
* 通道：以成交量加權的標準差，畫 VWAP ± band × σ。
* 開盤區間（Opening Range）：開盤後前 or_minutes 分鐘的最高、最低。

（VWAP 標準差通道與開盤區間突破的用法參考 lin-r0987765/mnq-backtest 的
ICT Combined 策略；程式為本專案自行撰寫，並改用台指期日盤／夜盤切段）
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import timedelta

from ..models import Bar
from ..sessions import session_of
from .shapes import Box, Polyline, Shape


def sessions(bars: Sequence[Bar]) -> list[list[Bar]]:
    groups: list[list[Bar]] = []
    last = object()
    for b in bars:
        win = session_of(b.time)
        start = win.start if win else None
        if start != last:
            groups.append([])
            last = start
        groups[-1].append(b)
    return groups


def vwap_series(group: Sequence[Bar]) -> list[tuple[float, float]]:
    """回傳每根 K 收完時的 (VWAP, σ)。沒有量的 K 以 1 計，避免除以 0。"""
    pv = pv2 = vol = 0.0
    out: list[tuple[float, float]] = []
    for b in group:
        tp = (b.high + b.low + b.close) / 3
        v = b.volume if b.volume > 0 else 1.0
        pv += tp * v
        pv2 += tp * tp * v
        vol += v
        mean = pv / vol
        out.append((mean, math.sqrt(max(pv2 / vol - mean * mean, 0.0))))
    return out


def shapes(
    bars: Sequence[Bar],
    max_sessions: int = 2,
    band1: float = 1.0,
    band2: float = 2.0,
    or_minutes: int = 30,
) -> list[Shape]:
    out: list[Shape] = []
    groups = sessions(bars)
    for group in groups[-max_sessions:]:
        if len(group) < 2:
            continue
        series = vwap_series(group)
        times = [b.time for b in group]
        out.append(Polyline([(t, round(m, 1)) for t, (m, _) in zip(times, series)], "vwap", "VWAP"))
        for k, style in ((band1, "vwap-band1"), (band2, "vwap-band2")):
            if k <= 0:
                continue
            for sign in (1, -1):
                pts = [(t, round(m + sign * k * s, 1)) for t, (m, s) in zip(times, series)]
                out.append(Polyline(pts, style, f"{'+' if sign > 0 else '-'}{k:g}σ", dashed=True))
        if or_minutes > 0:
            win = session_of(group[0].time)
            if win is None:
                continue
            cutoff = win.start + timedelta(minutes=or_minutes)
            first = [b for b in group if b.time < cutoff] or group[:1]
            hi, lo = max(b.high for b in first), min(b.low for b in first)
            end = None if group is groups[-1] else group[-1].time  # 目前這盤延伸到最右邊
            out.append(Box(group[0].time, end, hi, lo, "orb", "開盤區間"))
    return out
