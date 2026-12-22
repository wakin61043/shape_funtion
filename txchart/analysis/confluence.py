"""背離組合：RSI 背離 ＋ 掃流動性 ＋ 關鍵價位 ＋ CHoCH 確認。

只用已收完的 K 棒，沒有未來資料：
* RSI：Wilder 平滑（與 web/rsi.js 相同算法），用收盤價。
* 背離：相鄰兩個價格轉折（左右各 swing 根），間隔 min_gap～max_gap 根。
    底背離：第二個低點更低、RSI 卻更高，且第一個 RSI 低點 < 50；頂背離鏡像。
    轉折要等右邊 swing 根收完才確認（confirm = p2 + swing）。
* 掃流動性：第二個低點刺破第一個低點，但那根收盤收回第一個低點之上（頂背離鏡像）。
* 關鍵價位：第二個低點那根的低點碰到（或刺破後收回）下列任一價位，容許 tolerance_atr × ATR：
    前一盤高低、前一個日盤高低、本盤開盤區間高低（區間收完後才算）、VWAP ±2σ（用前一根收完時的值）。
* CHoCH：確認後 choch_wait 根內，有 K 收盤站上「第二個低點到確認那根之間的最高價」
  （頂背離：收盤跌破這段的最低價）；之前若收盤跌破第二個低點（頂背離：站上第二個高點）就作廢。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta

from ..models import Bar
from .market import session_key, session_of
from .shapes import Marker, Shape
from .swings import atr, find_pivots
from .vwap import vwap_series


@dataclass(frozen=True, slots=True)
class Candidate:
    bull: bool
    p1: int
    p2: int
    confirm: int  # 背離確認那根（收完才知道）
    sweep: bool
    level: str | None  # 碰到的關鍵價位名稱
    choch: int | None  # CHoCH 確認那根（收完才知道）

    def ready_at(self, need_choch: bool) -> int | None:
        """訊號在哪一根收完時成立（下一根開盤才能進場）。"""
        return self.choch if need_choch else self.confirm


def rsi(closes: Sequence[float], period: int = 14) -> list[float | None]:
    n, out = period, [None] * len(closes)
    if len(closes) <= n:
        return out

    def val(g: float, l: float) -> float:
        return 50.0 if g == l == 0 else 100.0 if l == 0 else 100 - 100 / (1 + g / l)

    diffs = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    ag = sum(max(d, 0) for d in diffs[:n]) / n
    al = sum(max(-d, 0) for d in diffs[:n]) / n
    out[n] = val(ag, al)
    for i in range(n + 1, len(closes)):
        d = diffs[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
        out[i] = val(ag, al)
    return out


class _Levels:
    """每根 K 當下已知的關鍵價位（不含那根之後的資料）。"""

    def __init__(self, bars: Sequence[Bar], or_minutes: int = 30):
        self.bars = bars
        self.or_minutes = or_minutes
        self.sess: list[int] = []  # 每根 K 所屬盤別的序號
        self.groups: list[list[int]] = []
        self.is_day: list[bool] = []
        last = object()
        for i, b in enumerate(bars):
            win = session_of(b.time)
            start = session_key(b.time)
            if start != last:
                self.groups.append([])
                self.is_day.append(bool(win and win.start.hour < 12))
                last = start
            self.groups[-1].append(i)
            self.sess.append(len(self.groups) - 1)
        self.vwap: list[tuple[float, float] | None] = [None] * len(bars)
        for g in self.groups:
            for i, v in zip(g, vwap_series([bars[k] for k in g])):
                self.vwap[i] = v

    def _hl(self, g: int) -> tuple[float, float]:
        idx = self.groups[g]
        return max(self.bars[k].high for k in idx), min(self.bars[k].low for k in idx)

    def at(self, i: int) -> dict[str, float]:
        out: dict[str, float] = {}
        g = self.sess[i]
        if g >= 1:
            out["前一盤高"], out["前一盤低"] = self._hl(g - 1)
        prev_day = next((k for k in range(g - 1, -1, -1) if self.is_day[k]), None)
        if prev_day is not None:
            out["前日日盤高"], out["前日日盤低"] = self._hl(prev_day)
        idx = self.groups[g]
        start = session_of(self.bars[idx[0]].time)
        if start and self.or_minutes > 0:
            or_end = start.start + timedelta(minutes=self.or_minutes)
            in_or = [k for k in idx if self.bars[k].time < or_end]
            if in_or and in_or[-1] < i:  # 開盤區間已收完
                out["開盤區間高"] = max(self.bars[k].high for k in in_or)
                out["開盤區間低"] = min(self.bars[k].low for k in in_or)
        if i - 1 >= 0 and self.sess[i - 1] == g and self.vwap[i - 1]:
            mean, sd = self.vwap[i - 1]
            if sd > 0:
                out["VWAP+2σ"], out["VWAP−2σ"] = mean + 2 * sd, mean - 2 * sd
        return out


def detect(
    bars: Sequence[Bar],
    rsi_period: int = 14,
    swing: int = 3,
    min_gap: int = 5,
    max_gap: int = 60,
    tolerance_atr: float = 0.25,
    choch_wait: int = 6,
    or_minutes: int = 30,
) -> list[Candidate]:
    n = len(bars)
    if n < max(rsi_period, swing * 2) + 3:
        return []
    r = rsi([b.close for b in bars], rsi_period)
    a = atr(bars, 14)
    levels = _Levels(bars, or_minutes)
    piv = find_pivots(bars, swing, swing)
    out: list[Candidate] = []
    for bull in (True, False):
        pts = [p.index for p in piv if p.high != bull]
        for p1, p2 in zip(pts, pts[1:]):
            if not min_gap <= p2 - p1 <= max_gap or r[p1] is None or r[p2] is None:
                continue
            b1, b2 = bars[p1], bars[p2]
            if bull and not (b2.low < b1.low and r[p2] > r[p1] and r[p1] < 50):
                continue
            if not bull and not (b2.high > b1.high and r[p2] < r[p1] and r[p1] > 50):
                continue
            confirm = p2 + swing
            if confirm >= n:
                continue
            sweep = b2.close > b1.low if bull else b2.close < b1.high
            tol = tolerance_atr * a[p2]
            level = None
            for name, price in levels.at(p2).items():
                hit = (b2.low <= price + tol and b2.close >= price - tol) if bull else (b2.high >= price - tol and b2.close <= price + tol)
                if hit:
                    level = name
                    break
            # CHoCH：收盤突破第二個轉折之後的反彈高點（頂背離：回落低點）
            seg = bars[p2 : confirm + 1]
            trigger = max(b.high for b in seg) if bull else min(b.low for b in seg)
            choch = None
            for j in range(confirm + 1, min(confirm + choch_wait, n - 1) + 1):
                c = bars[j].close
                if (bull and c < b2.low) or (not bull and c > b2.high):
                    break
                if (bull and c > trigger) or (not bull and c < trigger):
                    choch = j
                    break
            out.append(Candidate(bull, p1, p2, confirm, sweep, level, choch))
    out.sort(key=lambda c: (c.confirm, c.p2))
    return out


def passes(c: Candidate, need_sweep: bool, need_level: bool, need_choch: bool) -> bool:
    return (not need_sweep or c.sweep) and (not need_level or c.level is not None) and (not need_choch or c.choch is not None)


def shapes(
    bars: Sequence[Bar],
    rsi_period: int = 14,
    swing: int = 3,
    tolerance_atr: float = 0.25,
    choch_wait: int = 6,
    need_sweep: bool = True,
    need_level: bool = True,
    need_choch: bool = True,
    max_signals: int = 8,
) -> list[Shape]:
    """在訊號成立那根 K 標出方向與符合的條件。"""
    found = [
        c for c in detect(bars, rsi_period, swing, tolerance_atr=tolerance_atr, choch_wait=choch_wait)
        if passes(c, need_sweep, need_level, need_choch)
    ][-max_signals:]
    out: list[Shape] = []
    for c in found:
        i = c.ready_at(need_choch)
        parts = ["底背離" if c.bull else "頂背離"]
        if c.sweep:
            parts.append("掃")
        if c.level:
            parts.append(SHORT.get(c.level, c.level))
        if c.choch is not None and need_choch:
            parts.append("CH")
        b = bars[i]
        out.append(Marker(b.time, b.low if c.bull else b.high, not c.bull, "conf-bull" if c.bull else "conf-bear", "・".join(parts)))
    return out


# 圖上標籤用的短名稱（CH＝CHoCH）
SHORT = {"前一盤高": "前盤高", "前一盤低": "前盤低", "前日日盤高": "昨高", "前日日盤低": "昨低",
         "開盤區間高": "開盤高", "開盤區間低": "開盤低"}
