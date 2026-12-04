import json

from txchart.fugle_api import candle_to_bar, parse_epoch, parse_iso
from txchart.live import SerialDeduper, Trade, parse_trades_message
from tests.conftest import tp


def test_parse_iso_variants():
    assert parse_iso("2026-09-10T08:45:00.000+08:00") == tp("2026-09-10 08:45")
    assert parse_iso("2026-09-10T00:45:00Z") == tp("2026-09-10 08:45")


def test_parse_epoch_units():
    expected = tp("2024-06-20 18:45:40.342")
    assert parse_epoch(1718880340342000) == expected  # 微秒（富果文件範例）
    assert parse_epoch(1718880340342) == expected  # 毫秒
    assert parse_epoch(1718880340342000000) == expected  # 奈秒


def test_candle_to_bar():
    b = candle_to_bar({"date": "2026-09-10T08:45:00.000+08:00", "open": 1, "high": 3, "low": 0.5, "close": 2, "volume": 7})
    assert (b.time, b.open, b.high, b.low, b.close, b.volume) == (tp("2026-09-10 08:45"), 1, 3, 0.5, 2, 7)


SAMPLE = {
    "event": "data",
    "data": {
        "symbol": "TXFG4",
        "type": "FUTURE_AH",
        "exchange": "TAIFEX",
        "trades": [{"price": 23379, "size": 1, "bid": 23379, "ask": 23380}],
        "total": {"tradeVolume": 12431, "totalBidMatch": 8191, "totalAskMatch": 7964},
        "time": 1718880340342000,
        "serial": 23143,
    },
    "id": "x",
    "channel": "trades",
}


def test_parse_trades_message_sample():
    (t,) = parse_trades_message(json.dumps(SAMPLE))
    assert t.price == 23379 and t.size == 1 and t.night and t.serial == 23143
    assert t.time == tp("2024-06-20 18:45:40.342")


def test_trial_and_non_data_ignored():
    trial = json.loads(json.dumps(SAMPLE))
    trial["data"]["isTrial"] = True
    assert parse_trades_message(trial) == []
    assert parse_trades_message({"event": "heartbeat", "data": {}}) == []
    assert parse_trades_message({"event": "authenticated"}) == []


def test_serial_dedup():
    d = SerialDeduper()
    mk = lambda s, ts="2026-12-03 09:00": Trade(tp(ts), 1, 1, "TXFL6", s)
    assert d.accept(mk(10))
    assert not d.accept(mk(10))
    assert d.accept(mk(11))
    assert d.accept(mk(5, "2026-12-03 15:01"))  # 夜盤序號獨立
    assert not d.accept(mk(5, "2026-12-04 01:00"))  # 同一個夜盤
    assert d.accept(mk(1, "2026-12-04 08:46"))  # 新的一盤重新起算
