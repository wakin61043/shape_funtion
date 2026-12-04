import pytest

from txchart.aggregate import resample
from txchart.sessions import TIMEFRAMES
from tests.conftest import minute_bars, tp


def test_full_day_session_counts():
    bars = minute_bars("2026-12-03 08:45", 300)
    assert len(resample(bars, 5)) == 60
    assert len(resample(bars, 10)) == 30
    h = resample(bars, 60)
    assert [b.time for b in h] == [tp(f"2026-12-03 {x}") for x in ("08:45", "09:45", "10:45", "11:45", "12:45")]


def test_full_night_session_counts():
    bars = minute_bars("2026-12-03 15:00", 840)
    h = resample(bars, 60)
    assert len(h) == 14
    assert h[-1].time == tp("2026-12-04 04:00")


def test_ohlcv_values():
    bars = minute_bars("2026-12-03 08:45", 5)
    (b,) = resample(bars, 5)
    assert b.open == bars[0].open
    assert b.high == max(x.high for x in bars)
    assert b.low == min(x.low for x in bars)
    assert b.close == bars[-1].close
    assert b.volume == sum(x.volume for x in bars)


def test_closing_auction_minute_merges_into_last_bar():
    bars = minute_bars("2026-12-03 13:40", 6)  # 13:40 ~ 13:45
    out = resample(bars, 5)
    assert len(out) == 1 and out[0].time == tp("2026-12-03 13:40")
    assert out[0].close == bars[-1].close


def test_does_not_mutate_input():
    bars = minute_bars("2026-12-03 08:45", 10)
    before = [b.copy() for b in bars]
    resample(bars, 5)
    assert bars == before


def test_unsorted_raises():
    bars = minute_bars("2026-12-03 08:45", 10)
    with pytest.raises(ValueError):
        resample(bars[5:] + bars[:5], 5)


def test_day_and_night_do_not_mix():
    bars = minute_bars("2026-12-03 13:30", 15) + minute_bars("2026-12-03 15:00", 30)
    h = resample(bars, 60)
    assert [b.time for b in h] == [tp("2026-12-03 12:45"), tp("2026-12-03 15:00")]
