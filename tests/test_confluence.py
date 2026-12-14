from datetime import date, datetime, timedelta

import pytest

from txchart import backtest as bt
from txchart.aggregate import resample
from txchart.analysis import MODULES
from txchart.analysis.confluence import Candidate, _Levels, detect, rsi
from txchart.demo import generate_minutes
from txchart.models import Bar
from txchart.sessions import TAIPEI


def day_bars(day: str, prices: list[tuple[float, float, float, float]], start: str = "08:45") -> list[Bar]:
    t0 = datetime.fromisoformat(f"{day} {start}").replace(tzinfo=TAIPEI)
    return [Bar(t0 + timedelta(minutes=10 * i), o, h, l, c, 100) for i, (o, h, l, c) in enumerate(prices)]


def flat(n, p=100.0):
    return [(p, p + 0.5, p - 0.5, p)] * n


@pytest.fixture(scope="module")
def demo_bars():
    m = generate_minutes(datetime(2026, 12, 11, 13, 40, tzinfo=TAIPEI), days=90, seed=5)
    return resample(m, 10)


def test_rsi_basic():
    assert rsi([10, 10, 10, 10, 10], 3) == [None, None, None, 50, 50]
    assert rsi([1, 2, 3, 4, 5], 3)[3:] == [100, 100]


def test_levels_use_only_known_data():
    prev = day_bars("2026-12-14", [(100, 101, 95, 100)] + flat(29))  # 前一盤低 95
    night = day_bars("2026-12-14", [(100, 103, 99, 100), (100, 102, 98, 101), (101, 101.5, 100, 101)] + flat(10, 101), "15:00")
    lv = _Levels(prev + night, or_minutes=30)
    first_night = len(prev)
    at = lv.at(first_night)
    assert at["前一盤低"] == 95 and at["前一盤高"] == 101
    assert "開盤區間高" not in at  # 開盤區間還沒收完
    later = lv.at(first_night + 4)
    assert later["開盤區間高"] == 103 and later["開盤區間低"] == 98
    assert "VWAP+2σ" in later


def test_bullish_divergence_with_sweep_level_and_choch():
    # 前一盤（日盤）低點 90；夜盤先急跌到 92（p1），反彈，再緩跌刺破 90 與 92 後收回（p2），接著站上反彈高點
    prev = day_bars("2026-12-14", [(100, 100.5, 90, 99)] + flat(29, 100))
    seq = [(100, 100.5, 99.5, 100)] * 6
    for p in (98, 96, 94, 92.5):  # 急跌
        seq.append((p + 2, p + 2.2, p - 0.3, p))
    seq.append((92.5, 92.8, 92, 92.4))  # p1 低點 92
    for p in (93.5, 95, 96, 96.5, 96.8, 96.6):  # 反彈
        seq.append((p - 1, p + 0.2, p - 1.2, p))
    for p in (96, 95.4, 94.9, 94.4, 93.9, 93.4, 92.9):  # 緩跌（RSI 跌得比較少）
        seq.append((p + 0.6, p + 0.7, p - 0.1, p))
    seq.append((92.9, 93.0, 89.6, 92.6))  # p2：刺破 92 與前一盤低 90，收回 92 之上
    for p in (92.8, 93.0, 93.1):  # 右邊 3 根，確認轉折
        seq.append((p - 0.1, p + 0.2, p - 0.3, p))
    seq.append((93.1, 94.5, 93.0, 94.4))  # 收盤站上反彈高點 → CHoCH
    seq += [(94.4, 94.8, 94.0, 94.5)] * 3
    night = day_bars("2026-12-14", seq, "15:00")
    bars = prev + night
    found = [c for c in detect(bars, rsi_period=5, swing=3) if c.bull]
    assert found, "應該偵測到底背離"
    c = found[-1]
    assert bars[c.p2].low == 89.6 and bars[c.p1].low == 92
    assert c.sweep and c.level in ("前一盤低", "前日日盤低") and c.choch is not None
    assert bars[c.choch].close == 94.4


def test_detection_has_no_lookahead(demo_bars):
    full = detect(demo_bars)
    assert full
    for c in full[::7]:
        end = (c.choch if c.choch is not None else c.confirm) + 1
        part = detect(demo_bars[:end])
        assert any((x.bull, x.p1, x.p2, x.confirm, x.sweep, x.level) == (c.bull, c.p1, c.p2, c.confirm, c.sweep, c.level)
                   for x in part)


def _cand(bull, ready):
    return Candidate(bull, ready - 10, ready - 3, ready, True, "前一盤低", ready)


def test_simulate_target_stop_and_eod():
    cfg = bt.Config()
    sl = (cfg.etf_sl - cfg.cost) / cfg.lev / 100  # 0.375%
    tp = (cfg.etf_tp + cfg.cost) / cfg.lev / 100  # 1.125%
    base = 20000.0
    seq = flat(3, base) + [(base, base + 10, base - 10, base)]  # 第 3 根（09:15）收完訊號成立，第 4 根開盤進場
    up = base * (1 + tp) + 1
    seq += [(base, up, base - 5, up - 2)]  # 碰到停利
    bars = day_bars("2026-12-15", seq + flat(20, base))
    t = bt.simulate(bars, [_cand(True, 3)], "E", (True, True, True), cfg)
    assert len(t) == 1 and t[0].reason == "TARGET" and t[0].r == pytest.approx(2.0)

    down = base * (1 - sl) - 1
    bars = day_bars("2026-12-15", flat(4, base) + [(base, up, down, base)] + flat(20, base))  # 同一根都碰到 → 先停損
    t = bt.simulate(bars, [_cand(True, 3)], "E", (True, True, True), cfg)
    assert t[0].reason == "STOP" and t[0].r == pytest.approx(-1.0)

    bars = day_bars("2026-12-15", flat(4, base) + [(base, base + 1, base - 1, base + 1)] * 40)  # 一直沒碰到 → 13:25 出清
    t = bt.simulate(bars, [_cand(False, 3)], "E", (True, True, True), cfg)
    assert t[0].reason == "EOD" and t[0].exit_time.strftime("%H:%M") == "13:25"


def test_simulate_skips_night_and_late_entries():
    cfg = bt.Config()
    night = day_bars("2026-12-15", flat(20), "15:00")
    assert bt.simulate(night, [_cand(True, 3)], "E", (True, True, True), cfg) == []
    day = day_bars("2026-12-15", flat(40))
    late = 27  # 第 28 根 = 13:25 開始，超過 13:15
    assert bt.simulate(day, [_cand(True, late)], "E", (True, True, True), cfg) == []
    settle = day_bars("2026-12-16", flat(40))  # 結算日：13:00 後不進場
    assert bt.simulate(settle, [_cand(True, 25)], "E", (True, True, True), cfg) == []  # 第 26 根 = 13:05


def test_run_and_report(demo_bars, tmp_path):
    result = bt.run(demo_bars, bt.Config())
    assert [v["code"] for v in result["variants"]] == ["A", "B", "C", "D", "E"]
    a, e = result["variants"][0]["all"], result["variants"][-1]["all"]
    assert a["n"] >= e["n"]  # 條件越多筆數越少
    for v in result["variants"]:
        for t in v["trades"]:
            assert t.reason != "STOP" or t.r <= -1.0 + 1e-9
            assert t.reason != "TARGET" or t.r == pytest.approx(2.0)
    md, csv_path = bt.write_outputs(result, bt.Config(), tmp_path)
    assert "樣本外" in md.read_text(encoding="utf-8") and csv_path.exists()


class FakeGw:
    def __init__(self):
        self.calls = 0

    def historical_candles(self, product, month, start, end, tf, session):
        self.calls += 1
        return day_bars(start.isoformat(), flat(3)) if session.value == "day" else []


def test_load_bars_caches_finished_months(tmp_path):
    gw = FakeGw()
    bars = bt.load_bars(gw, date(2026, 9, 1), date(2026, 10, 31), 10, tmp_path, pause=0)
    assert len(bars) == 6 and gw.calls == 4
    again = bt.load_bars(gw, date(2026, 9, 1), date(2026, 10, 31), 10, tmp_path, pause=0)
    assert gw.calls == 4 and [b.time for b in again] == [b.time for b in bars]


def test_chart_layer_registered(demo_bars):
    mod = MODULES["conf"]
    shapes = mod.fn(demo_bars, **mod.clean({}))
    assert all(s.kind == "marker" and "背離" in s.text for s in shapes)
    loose = mod.fn(demo_bars, **mod.clean({"need_sweep": False, "need_level": False, "need_choch": False}))
    assert len(loose) >= len(shapes)


def test_cli_demo(tmp_path, monkeypatch, capsys):
    from txchart.cli import main

    monkeypatch.setenv("TXCHART_HOME", str(tmp_path))
    assert main(["backtest", "--demo"]) == 0
    out = capsys.readouterr().out
    assert "樣本外R" in out and list((tmp_path / "backtest").glob("report_*.md"))
