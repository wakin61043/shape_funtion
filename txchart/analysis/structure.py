"""市場結構：BOS（結構突破）與 CHoCH（性質轉變），以及 HH/HL/LH/LL 標記。

定義（參考 Yousuf6273/smc-backtester 的「canonical definitions」與
Khaymat/pyvsmc 的無未來函數做法，程式為本專案自行撰寫）：

* 轉折點要等右側 swing 根 K 走完才「確認」，確認之前任何判斷都不會用到它。
* 收盤（或選擇影線）突破最近一個已確認的轉折高點 → 多方突破；跌破最近的轉折低點 → 空方突破。
* 突破方向與目前趨勢相同叫 BOS（延續），相反叫 CHoCH（趨勢轉變）；趨勢尚未建立前的第一次突破算 CHoCH。
* 每個轉折點只能被突破一次，下一次突破要等新的轉折點。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from ..models import Bar
from .shapes import HLine, Shape, Text
from .swings import Pivot, find_pivots


@dataclass(slots=True)
class Break:
    index: int  # 突破發生的 K
    swing: Pivot  # 被突破的轉折點
    bullish: bool
    choch: bool  # True = CHoCH，False = BOS

    @property
    def kind(self) -> str:
        return "CHoCH" if self.choch else "BOS"


@dataclass(slots=True)
class Structure:
    swing: int
    pivots: list[Pivot] = field(default_factory=list)  # 依確認順序
    breaks: list[Break] = field(default_factory=list)
    trend: int = 0  # 1 多頭、-1 空頭、0 未定

    def confirmed_at(self, p: Pivot) -> int:
        return p.index + self.swing


def analyze(bars: Sequence[Bar], swing: int = 5, close_break: bool = True) -> Structure:
    st = Structure(swing)
    by_confirm: dict[int, list[Pivot]] = {}
    for p in find_pivots(bars, swing, swing):
        by_confirm.setdefault(p.index + swing, []).append(p)

    last_high: Pivot | None = None
    last_low: Pivot | None = None
    used: set[int] = set()  # 已被突破的轉折（以 id 記）
    for k, bar in enumerate(bars):
        for p in by_confirm.get(k, []):
            st.pivots.append(p)
            if p.high:
                last_high = p
            else:
                last_low = p
        up = bar.close if close_break else bar.high
        dn = bar.close if close_break else bar.low
        if last_high is not None and id(last_high) not in used and up > last_high.price:
            used.add(id(last_high))
            st.breaks.append(Break(k, last_high, True, st.trend != 1))
            st.trend = 1
        if last_low is not None and id(last_low) not in used and dn < last_low.price:
            used.add(id(last_low))
            st.breaks.append(Break(k, last_low, False, st.trend != -1))
            st.trend = -1
    return st


def swing_labels(pivots: Sequence[Pivot]) -> list[tuple[Pivot, str]]:
    """每個轉折和前一個同類轉折比較：HH/LH（高點）、HL/LL（低點）。第一個不標。"""
    out: list[tuple[Pivot, str]] = []
    prev_h: Pivot | None = None
    prev_l: Pivot | None = None
    for p in pivots:
        if p.high:
            if prev_h is not None:
                out.append((p, "HH" if p.price > prev_h.price else "LH"))
            prev_h = p
        else:
            if prev_l is not None:
                out.append((p, "HL" if p.price > prev_l.price else "LL"))
            prev_l = p
    return out


def shapes(
    bars: Sequence[Bar],
    swing: int = 5,
    max_events: int = 6,
    close_break: bool = True,
    show_swings: bool = True,
) -> list[Shape]:
    st = analyze(bars, swing, close_break)
    out: list[Shape] = []
    for b in st.breaks[-max_events:]:
        style = ("ms-choch-" if b.choch else "ms-bos-") + ("bull" if b.bullish else "bear")
        out.append(HLine(b.swing.time, bars[b.index].time, b.swing.price, style, b.kind, dashed=not b.choch))
    if show_swings and st.breaks:
        first = st.breaks[-max_events:][0].swing.index
        for p, lab in swing_labels(st.pivots):
            if p.index >= first:
                out.append(Text(p.time, p.price, lab, "ms-swing", above=p.high))
    if st.trend:
        last = bars[-1]
        out.append(Text(last.time, last.high if st.trend == 1 else last.low,
                        "結構：多" if st.trend == 1 else "結構：空",
                        "ms-trend-bull" if st.trend == 1 else "ms-trend-bear", above=st.trend == 1))
    return out
