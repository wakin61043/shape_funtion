"""用手工設計的價格路徑檢查各分析模組。"""

from datetime import timedelta

from txchart.analysis import MODULES, run
from txchart.analysis import fibonacci, order_blocks, patterns, sr_zones
from txchart.analysis.swings import alternate, atr, find_pivots
from txchart.models import Bar
from tests.conftest import tp

T0 = tp("2026-12-03 08:45")


def path_bars(closes, spread=2.0):
    """依收盤價路徑產生 5 分 K：開盤＝前一根收盤，高低各多 spread。"""
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        o = prev
        out.append(Bar(T0 + timedelta(minutes=5 * i), o, max(o, c) + spread, min(o, c) - spread, c, 100))
        prev = c
    return out


def ramp(a, b, n):
    return [a + (b - a) * (i + 1) / n for i in range(n)]


def test_atr_constant_range():
    bars = path_bars([100] * 20)
    assert abs(atr(bars)[-1] - 4.0) < 1e-9


def test_find_pivots_simple_peak_and_trough():
    closes = ramp(100, 110, 6) + ramp(110, 100, 6) + ramp(100, 108, 6)
    piv = find_pivots(path_bars(closes), 3, 3)
    highs = [p for p in piv if p.high]
    lows = [p for p in piv if not p.high]
    assert [p.index for p in highs] == [5]
    assert [p.index for p in lows] == [11]


def test_alternate_keeps_extremes():
    from txchart.analysis.swings import Pivot

    ps = [Pivot(1, T0, 10, True), Pivot(2, T0, 12, True), Pivot(3, T0, 5, False), Pivot(4, T0, 4, False)]
    assert [(p.index, p.price) for p in alternate(ps)] == [(2, 12), (4, 4)]


def test_bullish_order_block_on_break_of_structure():
    # 上漲到 120 → 回落到 105（最後一根陰線是 OB）→ 大漲突破 120
    closes = [100] * 6 + ramp(100, 120, 8) + ramp(120, 105, 6) + [104] + ramp(104, 130, 8) + [130] * 6
    bars = path_bars(closes)
    blocks = [b for b in order_blocks.detect(bars, swing=3) if b.bullish]
    assert blocks, "應偵測到多方訂單塊"
    ob = blocks[-1]
    assert bars[ob.index].close < bars[ob.index].open  # 陰線
    assert ob.bottom == min(b.low for b in bars[14:22])  # 回落段最低那根
    assert ob.broken_index is None
    assert bars[ob.bos_index].close > 120


def test_order_block_broken_when_close_below():
    closes = [100] * 6 + ramp(100, 120, 8) + ramp(120, 105, 6) + ramp(105, 130, 8) + ramp(130, 90, 10)
    bars = path_bars(closes)
    ob = [b for b in order_blocks.detect(bars, swing=3) if b.bullish][-1]
    assert ob.broken_index is not None
    assert bars[ob.broken_index].close < ob.bottom
    # 預設不顯示已失效的
    assert all(s.style != "ob-bull" for s in order_blocks.shapes(bars, swing=3, displacement_atr=0))
    assert any(s.style == "ob-bull" and s.faded for s in order_blocks.shapes(bars, swing=3, show_broken=True, displacement_atr=0))


def test_fibonacci_up_leg_levels():
    closes = ramp(100, 90, 5) + ramp(90, 190, 20) + ramp(190, 160, 5)
    bars = path_bars(closes, spread=0)
    leg = fibonacci.levels(bars, lookback=100)
    assert leg.up
    lv = dict(leg.levels)
    assert lv[0.0] == 190 and lv[1.0] == 90
    assert abs(lv[0.618] - (190 - 0.618 * 100)) < 1e-9
    assert bars[leg.start].low == 90 and bars[leg.end].high == 190


def test_fibonacci_down_leg_and_extensions():
    closes = ramp(200, 300, 10) + ramp(300, 100, 20) + ramp(100, 120, 4)
    bars = path_bars(closes, spread=0)
    leg = fibonacci.levels(bars, lookback=100, extensions=True)
    assert not leg.up
    lv = dict(leg.levels)
    assert lv[0.0] == 100 and lv[1.0] == 300 and abs(lv[1.618] - (100 + 1.618 * 200)) < 1e-9


def test_sr_zone_from_repeated_touches():
    # 三次碰到 120 附近回落、兩次在 100 附近止跌
    leg = ramp(100, 120, 6) + ramp(120, 100, 6)
    closes = [100] * 3 + leg * 3 + ramp(100, 110, 6)
    bars = path_bars(closes)
    zones = sr_zones.detect(bars, swing=3, tolerance_atr=1.0)
    assert any(z.bottom <= 122 <= z.top and z.touches >= 3 for z in zones)
    assert any(z.bottom <= 98 <= z.top and z.touches >= 2 for z in zones)
    styles = {s.style for s in sr_zones.shapes(bars, swing=3, tolerance_atr=1.0)}
    assert styles == {"sr-res", "sr-sup"}


def test_double_top_confirmed_after_neckline_break():
    closes = [100] * 4 + ramp(100, 130, 8) + ramp(130, 110, 8) + ramp(110, 130, 8) + ramp(130, 95, 10)
    bars = path_bars(closes)
    found = [p for p in patterns.detect(bars, swing=3) if p.name == "雙頂"]
    assert found
    p = found[-1]
    assert p.confirmed_index is not None and bars[p.confirmed_index].close < p.neckline.price


def test_double_bottom_forming_without_break():
    closes = [130] * 4 + ramp(130, 100, 8) + ramp(100, 120, 8) + ramp(120, 100, 8) + ramp(100, 112, 6)
    bars = path_bars(closes)
    found = [p for p in patterns.detect(bars, swing=3) if p.name == "雙底"]
    assert found and found[-1].confirmed_index is None
    texts = [s.text for s in patterns.shapes(bars, swing=3) if s.kind == "marker"]
    assert "雙底成形中" in texts


def test_head_and_shoulders_top():
    closes = (
        [100] * 4 + ramp(100, 120, 6) + ramp(120, 105, 6) + ramp(105, 135, 8) + ramp(135, 105, 8)
        + ramp(105, 120, 6) + ramp(120, 90, 10)
    )
    bars = path_bars(closes)
    hs = [p for p in patterns.detect(bars, swing=3) if p.name == "頭肩頂"]
    assert hs and hs[-1].confirmed_index is not None
    head = hs[-1].points[2]
    assert head.price == max(b.high for b in bars)


def test_registry_runs_all_modules():
    closes = ramp(100, 140, 30) + ramp(140, 110, 30) + ramp(110, 150, 30)
    bars = path_bars(closes)
    out = run(bars, list(MODULES) + ["unknown"])
    assert set(out) == set(MODULES)


def test_overlapping_patterns_keep_one():
    from txchart.analysis.patterns import Pattern, _non_overlapping
    from txchart.analysis.swings import Pivot

    P = lambda i: Pivot(i, T0, 0, True)
    dt = Pattern("雙頂", False, [P(10), P(15), P(20)], P(15), None)
    hs = Pattern("頭肩頂", False, [P(5), P(8), P(10), P(15), P(20)], (P(8), P(15)), None)
    old = Pattern("雙底", True, [P(0), P(2), P(4)], P(2), None)
    assert [p.name for p in _non_overlapping([dt, hs, old])] == ["雙底", "頭肩頂"]


def test_sr_overlapping_zones_merge():
    zones = sr_zones.detect(path_bars([100] * 3 + (ramp(100, 120, 6) + ramp(120, 100, 6)) * 4), swing=3, tolerance_atr=3)
    for a, b in zip(zones, zones[1:]):
        assert a.top < b.bottom
