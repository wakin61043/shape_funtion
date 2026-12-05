"""SMC 新圖層：市場結構、FVG、流動性、溢價折價／OTE、VWAP、訂單塊改良。"""

from datetime import timedelta

from txchart.analysis import fvg, liquidity, order_blocks, premium_discount, structure, vwap
from txchart.models import Bar
from tests.conftest import tp
from tests.test_analysis import T0, path_bars, ramp


def bar(i, o, h, l, c, v=100):
    return Bar(T0 + timedelta(minutes=5 * i), o, h, l, c, v)


# ---- 市場結構 -------------------------------------------------------------

def test_structure_bos_then_choch():
    # 上漲（突破前高＝第一次突破算 CHoCH）→ 再創高（BOS）→ 跌破前低（CHoCH 轉空）
    closes = (
        [100] * 5 + ramp(100, 120, 6) + ramp(120, 110, 5) + ramp(110, 130, 6) + ramp(130, 120, 5)
        + ramp(120, 140, 6) + ramp(140, 100, 12)
    )
    bars = path_bars(closes)
    st = structure.analyze(bars, swing=3)
    kinds = [(b.kind, b.bullish) for b in st.breaks]
    assert ("BOS", True) in kinds
    assert kinds[-1] == ("CHoCH", False)
    assert st.trend == -1
    # 每個突破都發生在轉折確認之後，而且收盤真的越過
    for b in st.breaks:
        assert b.index > b.swing.index + 3 - 1
        c = bars[b.index].close
        assert (c > b.swing.price) if b.bullish else (c < b.swing.price)


def test_structure_no_lookahead():
    closes = ramp(100, 120, 6) + ramp(120, 110, 5) + ramp(110, 130, 6) + ramp(130, 105, 10) + ramp(105, 125, 8)
    bars = path_bars(closes)
    full = structure.analyze(bars, swing=3).breaks
    for cut in range(10, len(bars)):
        part = structure.analyze(bars[:cut], swing=3).breaks
        assert [(b.index, b.kind, b.bullish) for b in part] == [
            (b.index, b.kind, b.bullish) for b in full if b.index < cut
        ]


def test_swing_labels():
    from txchart.analysis.swings import Pivot

    ps = [Pivot(1, T0, 10, True), Pivot(2, T0, 5, False), Pivot(3, T0, 12, True), Pivot(4, T0, 4, False)]
    assert [lab for _, lab in structure.swing_labels(ps)] == ["HH", "LL"]


# ---- FVG ------------------------------------------------------------------

def test_bullish_fvg_partial_fill_then_inversion():
    bars = [
        bar(0, 100, 101, 99, 100),
        bar(1, 100, 110, 100, 109),  # 位移 K
        bar(2, 109, 112, 105, 111),  # 低點 105 > 第一根高點 101 → 缺口 [101, 105]
        bar(3, 111, 112, 103, 108),  # 影線進入到 103 → 部分回補
    ]
    g = fvg.detect(bars)[0]
    assert g.bullish and (g.bottom, g.top) == (101, 105) and g.remaining == 103
    assert g.ce == 103
    box = [s for s in fvg.shapes(bars, min_size_atr=0) if s.kind == "box"][0]
    assert (box.bottom, box.top) == (101, 103) and "部分回補" in box.label

    bars.append(bar(4, 108, 108, 95, 96))  # 收盤跌破整個缺口 → 變成空方 IFVG
    g = fvg.detect(bars)[0]
    assert g.inverted_index == 4
    styles = [s.style for s in fvg.shapes(bars, min_size_atr=0)]
    assert "ifvg-bear" in styles and "fvg-bull" not in styles

    bars.append(bar(5, 96, 107, 96, 106))  # 收盤站回缺口上緣 → IFVG 失效
    assert fvg.detect(bars)[0].dead_index == 5


def test_fvg_wick_fill_without_close_removes_gap():
    bars = [bar(0, 100, 101, 99, 100), bar(1, 100, 110, 100, 109), bar(2, 109, 112, 105, 111),
            bar(3, 111, 111, 100, 104)]
    g = fvg.detect(bars)[0]
    assert g.filled_index == 3 and g.inverted_index is None
    assert fvg.shapes(bars, min_size_atr=0) == []


def test_bearish_fvg_and_size_filter():
    bars = [bar(0, 120, 121, 119, 120), bar(1, 120, 120, 110, 111), bar(2, 111, 118.5, 108, 109)]
    g = fvg.detect(bars)[0]
    assert not g.bullish and (g.bottom, g.top) == (118.5, 119)
    assert fvg.detect(bars, min_size_atr=1.0) == []  # 0.5 點的缺口太小


def test_fvg_merge_consecutive():
    bars = [bar(0, 100, 101, 99, 100), bar(1, 100, 106, 100, 105), bar(2, 105, 110, 103, 109),
            bar(3, 109, 115, 108, 114)]
    assert len(fvg.detect(bars)) == 2
    merged = fvg.detect(bars, merge=True)
    assert len(merged) == 1 and (merged[0].bottom, merged[0].top) == (101, 108)


# ---- 流動性 ---------------------------------------------------------------

def test_equal_highs_then_sweep():
    # 兩次在 120 附近做頂 → 等高；之後影線刺破 121 但收回 → 掃高
    closes = [100] * 4 + ramp(100, 120, 6) + ramp(120, 108, 6) + ramp(108, 120.5, 6) + ramp(120.5, 108, 6) + [110] * 4
    bars = path_bars(closes)
    pools, _ = liquidity.detect(bars, swing=3, tolerance_atr=0.5)
    eqh = [p for p in pools if p.high]
    assert eqh and len(eqh[-1].members) == 2 and eqh[-1].swept_index is None
    level = eqh[-1].level
    n = len(bars)
    bars.append(Bar(bars[-1].time + timedelta(minutes=5), 110, level + 3, 109, 111, 100))
    pools, sweeps = liquidity.detect(bars, swing=3, tolerance_atr=0.5)
    assert [p for p in pools if p.high][-1].swept_index == n
    assert sweeps and sweeps[-1].high and sweeps[-1].index == n


def test_previous_session_levels():
    day = [Bar(tp("2026-12-03 08:45") + timedelta(minutes=5 * i), 100, 110 + i, 90 - i, 100, 1) for i in range(3)]
    night = [Bar(tp("2026-12-03 15:00") + timedelta(minutes=5 * i), 100, 105, 95, 100, 1) for i in range(3)]
    first, hi, lo = liquidity.session_levels(day + night)
    assert first is night[0] and hi == 112 and lo == 88
    labels = [s.label for s in liquidity.shapes(day + night) if s.style == "liq-session"]
    assert labels == ["前盤高 112", "前盤低 88"]


# ---- 溢價折價／OTE --------------------------------------------------------

def test_dealing_range_up_leg_and_ote():
    closes = [150] * 4 + ramp(150, 100, 8) + ramp(100, 200, 12) + ramp(200, 180, 6)
    bars = path_bars(closes, spread=0)
    dr = premium_discount.dealing_range(bars, swing=3)
    assert dr.up and dr.low == 100 and dr.high == 200
    assert abs(dr.retrace(0.618) - 138.2) < 1e-9
    styles = {s.style for s in premium_discount.shapes(bars, swing=3)}
    assert {"pd-premium", "pd-discount", "pd-eq", "pd-ote"} <= styles


def test_dealing_range_flips_when_leg_start_broken():
    closes = [150] * 4 + ramp(150, 100, 8) + ramp(100, 200, 12) + ramp(200, 180, 6) + ramp(180, 90, 10)
    bars = path_bars(closes, spread=0)
    dr = premium_discount.dealing_range(bars, swing=3)
    assert not dr.up and dr.high == 200 and dr.low == 90


# ---- VWAP -----------------------------------------------------------------

def test_vwap_resets_each_session():
    day = [Bar(tp("2026-12-03 08:45") + timedelta(minutes=5 * i), 100, 100, 100, 100, 10) for i in range(4)]
    night = [Bar(tp("2026-12-03 15:00") + timedelta(minutes=5 * i), 200, 200, 200, 200, 10) for i in range(4)]
    groups = vwap.sessions(day + night)
    assert [len(g) for g in groups] == [4, 4]
    assert vwap.vwap_series(groups[1])[0] == (200.0, 0.0)
    lines = [s for s in vwap.shapes(day + night) if s.style == "vwap"]
    assert len(lines) == 2 and lines[1].points[0][1] == 200


def test_vwap_weighting_and_opening_range():
    g = [Bar(tp("2026-12-03 08:45"), 100, 100, 100, 100, 1), Bar(tp("2026-12-03 08:50"), 130, 130, 130, 130, 2)]
    m, s = vwap.vwap_series(g)[-1]
    assert m == 120 and abs(s - (200 ** 0.5)) < 1e-9
    orb = [x for x in vwap.shapes(g, or_minutes=5) if x.style == "orb"][0]
    assert (orb.top, orb.bottom, orb.end) == (100, 100, None)


# ---- 訂單塊改良 -----------------------------------------------------------

def test_order_block_displacement_filter():
    closes = [100] * 6 + ramp(100, 120, 8) + ramp(120, 105, 6) + [104] + ramp(104, 130, 8) + [130] * 6
    bars = path_bars(closes)
    assert [b for b in order_blocks.detect(bars, swing=3) if b.bullish]
    # 推升段每根實體約 3 點、ATR 約 7 點 → 要求 1.5 倍 ATR 的位移就不算
    assert not [b for b in order_blocks.detect(bars, swing=3, displacement_atr=1.5) if b.bullish]


def test_broken_order_block_becomes_breaker():
    closes = [100] * 6 + ramp(100, 120, 8) + ramp(120, 105, 6) + ramp(105, 130, 8) + ramp(130, 90, 10)
    bars = path_bars(closes)
    out = order_blocks.shapes(bars, swing=3, displacement_atr=0)
    assert any(s.style == "bb-bear" and "破壞塊" in s.label for s in out)
