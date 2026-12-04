from txchart.aggregate import resample
from txchart.store import CandleStore
from tests.conftest import minute_bars, tp


def test_trades_match_resample_of_minutes():
    store = CandleStore()
    store.load_minutes(minute_bars("2026-12-03 08:45", 12))
    trades = [
        ("2026-12-03 08:57:01", 20050, 2),
        ("2026-12-03 08:57:40", 20040, 1),
        ("2026-12-03 08:58:05", 20060, 3),
        ("2026-12-03 09:00:00", 20030, 1),
    ]
    for ts, p, s in trades:
        assert store.apply_trade(tp(ts), p, s)
    minutes = store.bars(1)
    for tf in (5, 10, 60):
        assert store.bars(tf) == resample(minutes, tf), tf


def test_listener_events_for_new_and_updated_bars():
    store = CandleStore()
    events = []
    store.subscribe(lambda tf, bar, is_new: events.append((tf, bar.time, is_new)))
    store.apply_trade(tp("2026-12-03 08:45:10"), 20000, 1)
    store.apply_trade(tp("2026-12-03 08:45:20"), 20001, 1)
    store.apply_trade(tp("2026-12-03 08:50:00"), 20002, 1)
    five = [(t, n) for tf, t, n in events if tf == 5]
    assert five == [
        (tp("2026-12-03 08:45"), True),
        (tp("2026-12-03 08:45"), False),
        (tp("2026-12-03 08:50"), True),
    ]


def test_trade_outside_session_and_stale_trade_ignored():
    store = CandleStore()
    store.load_minutes(minute_bars("2026-12-03 09:00", 3))
    assert not store.apply_trade(tp("2026-12-03 14:30"), 20000, 1)
    assert not store.apply_trade(tp("2026-12-03 08:59"), 20000, 1)
    assert len(store.bars(1)) == 3


def test_upsert_minute_overrides_and_rebuilds_upper_timeframes():
    store = CandleStore()
    store.load_minutes(minute_bars("2026-12-03 08:45", 10))
    fixed = store.bars(1)[2]
    fixed.high = 99999
    fixed.volume = 500
    store.upsert_minute(fixed)
    assert store.bars(5)[0].high == 99999
    assert store.bars(5) == resample(store.bars(1), 5)
    assert store.bars(60) == resample(store.bars(1), 60)


def test_load_minutes_dedups_and_notifies_reset():
    store = CandleStore()
    hits = []
    store.subscribe_reset(lambda: hits.append(1))
    bars = minute_bars("2026-12-03 08:45", 3)
    store.load_minutes(bars + [bars[1]])
    assert len(store.bars(1)) == 3 and hits == [1]
