"""15 分 K、日／週／月 K、均線設定。"""

import json
import urllib.request
from datetime import date, timedelta

import pytest

from txchart.daily_history import load_daily_history
from txchart.models import Bar
from txchart.periods import aggregate, build_daily, combine_history, day_time, minutes_to_daily
from txchart.sessions import Session, parse_tf
from txchart.settings import MA_PERIODS, SettingsStore, normalize
from txchart.store import CandleStore
from tests.conftest import minute_bars, tp


def dbar(d: date, o, h, l, c, v=1):
    return Bar(day_time(d), o, h, l, c, v)


def test_parse_tf():
    assert parse_tf("15") == 15 and parse_tf("d") == "D" and parse_tf("M") == "M"
    for bad in ("7", "X", ""):
        with pytest.raises(ValueError):
            parse_tf(bad)


def test_fifteen_minute_bars_anchor_to_session_open():
    store = CandleStore()
    store.load_minutes(minute_bars("2026-12-03 08:45", 60))
    times = [b.time for b in store.bars(15)]
    assert times == [tp("2026-12-03 08:45"), tp("2026-12-03 09:00"), tp("2026-12-03 09:15"), tp("2026-12-03 09:30")]


def test_daily_from_minutes_with_and_without_night():
    # 週三夜盤 (12/2 15:00) 屬於週四 (12/3) 交易日
    mins = minute_bars("2026-12-02 15:00", 3, base=100) + minute_bars("2026-12-03 08:45", 3, base=200)
    day_only = minutes_to_daily(mins, with_night=False)
    both = minutes_to_daily(mins, with_night=True)
    assert list(day_only) == [date(2026, 12, 3)]
    assert day_only[date(2026, 12, 3)].open == 200
    b = both[date(2026, 12, 3)]
    assert (b.open, b.close, b.low, b.high) == (100, 203, 99, 204)
    assert b.time == day_time(date(2026, 12, 3))


def test_friday_night_counts_for_monday():
    mins = minute_bars("2026-12-04 15:00", 2)  # 週五夜盤
    assert list(minutes_to_daily(mins, True)) == [date(2026, 12, 7)]


def test_history_then_minutes():
    hist = {date(2026, 12, 1): dbar(date(2026, 12, 1), 1, 2, 0, 1), date(2026, 12, 2): dbar(date(2026, 12, 2), 1, 2, 0, 1)}
    mins = {date(2026, 12, 2): dbar(date(2026, 12, 2), 5, 6, 4, 5), date(2026, 12, 3): dbar(date(2026, 12, 3), 7, 8, 6, 7)}
    out = build_daily(hist, mins)
    # 歷史最後一天（12/2）起以 1 分 K 為準
    assert [b.open for b in out] == [1, 5, 7]


def test_combine_history_night_first():
    d = date(2026, 12, 3)
    comb = combine_history({d: dbar(d, 10, 12, 9, 11, 5)}, {d: dbar(d, 8, 10, 7, 10, 2)}, with_night=True)
    b = comb[d]
    assert (b.open, b.high, b.low, b.close, b.volume) == (8, 12, 7, 11, 7)
    assert combine_history({d: dbar(d, 10, 12, 9, 11)}, {d: dbar(d, 8, 10, 7, 10)}, with_night=False)[d].open == 10


def test_week_and_month_aggregate():
    days = [dbar(date(2026, 11, 27), 1, 5, 1, 2), dbar(date(2026, 11, 30), 2, 3, 0, 3),
            dbar(date(2026, 12, 1), 3, 9, 2, 4), dbar(date(2026, 12, 7), 4, 4, 4, 4)]
    w = aggregate(days, "W")
    assert [b.time.date() for b in w] == [date(2026, 11, 23), date(2026, 11, 30), date(2026, 12, 7)]
    assert (w[1].open, w[1].high, w[1].low, w[1].close) == (2, 9, 0, 4)
    m = aggregate(days, "M")
    assert [b.time.date() for b in m] == [date(2026, 11, 1), date(2026, 12, 1)]
    assert (m[0].open, m[0].close) == (1, 3)


def test_store_live_trades_update_periods():
    store = CandleStore()
    store.load_minutes(minute_bars("2026-12-03 08:45", 30))
    d = date(2026, 12, 3)
    store.set_daily_history({date(2026, 12, 2): dbar(date(2026, 12, 2), 1, 2, 0, 1)}, {})
    events = []
    store.subscribe(lambda tf, bar, new: events.append((tf, bar.close, new)))
    store.apply_trade(tp("2026-12-03 09:15:05"), 99999, 1)
    daily = store.bars("D")
    assert [b.time.date() for b in daily] == [date(2026, 12, 2), d]
    assert daily[-1].close == 99999 and daily[-1].high == 99999
    assert ("D", 99999, False) in events and ("W", 99999, False) in events and ("M", 99999, False) in events
    # 夜盤成交：不含夜盤時不影響日 K；含夜盤時開新的一根（隔天交易日）
    store.apply_trade(tp("2026-12-03 15:00:01"), 5, 1)
    assert store.bars("D")[-1].time.date() == d
    store.set_daily_night(True)
    store.apply_trade(tp("2026-12-03 15:01:01"), 6, 1)
    assert store.bars("D")[-1].time.date() == date(2026, 12, 4)


def test_store_upsert_minute_rebuilds_day():
    store = CandleStore()
    store.load_minutes(minute_bars("2026-12-03 08:45", 30))
    fixed = Bar(tp("2026-12-03 08:50"), 1, 50000, 1, 1, 1)
    store.upsert_minute(fixed)
    assert store.bars("D")[-1].high == 50000
    assert store.bars("W")[-1].high == 50000 and store.bars("M")[-1].high == 50000


class FakeGw:
    def __init__(self, holes=()):
        self.calls = []
        self.holes = set(holes)

    def historical_candles(self, product, contract_month, start, end, timeframe, session):
        self.calls.append((contract_month, start, end, timeframe, session))
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        return [Bar(tp(f"{d.isoformat()} 00:00"), 1, 2, 0, 1, 3) for d in days
                if d.weekday() < 5 and d not in self.holes]


def test_daily_history_chunks_and_cache(tmp_path):
    path = tmp_path / "daily.json"
    gw = FakeGw()
    reg, night = load_daily_history(gw, path, today=date(2026, 12, 6))
    assert all(c[0] == "1!" and c[3] == "D" for c in gw.calls)
    assert all((c[2] - c[1]).days < 365 for c in gw.calls)  # 每段小於一年
    assert gw.calls[0][1] == date(2010, 1, 1)
    assert any(c[4] is Session.NIGHT and c[1] == date(2017, 5, 16) for c in gw.calls)
    assert reg and night and path.exists()
    # 第二次只補最近兩週
    gw2 = FakeGw()
    reg2, _ = load_daily_history(gw2, path, today=date(2026, 12, 6))
    assert len(gw2.calls) == 2 and set(reg) <= set(reg2)


def test_daily_history_refills_holes(tmp_path):
    """之前某段下載失敗（例如查詢太頻繁）留下的洞，下次啟動要自動補齊。"""
    path = tmp_path / "daily.json"
    lost = {date(2024, 3, 1) + timedelta(days=i) for i in range(60)}
    reg, _ = load_daily_history(FakeGw(holes=lost), path, today=date(2026, 12, 6))
    assert not lost & set(reg)
    gw = FakeGw()
    reg2, _ = load_daily_history(gw, path, today=date(2026, 12, 6))
    assert {d for d in lost if d.weekday() < 5} <= set(reg2)
    assert (date(2024, 3, 1), date(2024, 4, 29)) in {(c[1], c[2]) for c in gw.calls}
    assert len(gw.calls) == 4  # 日盤、夜盤各補一次洞＋各重抓最近兩週


def test_settings_new_timeframes_shown_once(tmp_path):
    """舊設定檔（還沒有 30／240 分 K）：新週期預設顯示；之後使用者自己關掉就不再冒出來。"""
    old = normalize({"tfs": [5, 60, "D"]})
    assert old["tfs"] == [5, 30, 60, 240, "D"]
    store = SettingsStore(tmp_path / "settings.json")
    store.update({"tfs": [5, 60, "D"]})
    again = SettingsStore(tmp_path / "settings.json").get()
    assert again["tfs"] == [5, 60, "D"]


def test_settings_defaults_and_ma(tmp_path):
    s = normalize({})
    assert s["tfs"] == [1, 5, 10, 15, 30, 60, 240, "D", "W", "M"] and s["daily_night"] is True
    assert [m["period"] for m in s["ma"]] == list(MA_PERIODS) == [5, 10, 20, 60, 120, 240]
    store = SettingsStore(tmp_path / "settings.json")
    out = store.update({"tf": "D", "ma": [{"period": 10, "on": True, "color": "#ABCDEF", "width": 9}],
                        "daily_night": False})
    ma10 = next(m for m in out["ma"] if m["period"] == 10)
    assert ma10 == {"period": 10, "on": True, "color": "#abcdef", "width": 4}
    assert out["tf"] == "D" and out["daily_night"] is False
    bad = store.update({"ma": [{"period": 20, "color": "red", "width": "x"}]})
    assert next(m for m in bad["ma"] if m["period"] == 20)["color"] == "#e040fb"
    # 目前週期被隱藏時改到第一個還顯示的週期
    hidden = store.update({"tfs": [60, "W"]})
    assert hidden["tfs"] == [60, "W"] and hidden["tf"] == 60
    assert json.loads((tmp_path / "settings.json").read_text())["tf"] == 60


def test_http_daily_and_night_toggle(tmp_path):
    from txchart.app.server import ChartServer
    from tests.test_server import Source

    src = Source()
    server = ChartServer(src, port=0, settings=SettingsStore(tmp_path / "s.json"))
    server.start()
    try:
        with urllib.request.urlopen(server.url + "api/bars?tf=D") as r:
            data = json.load(r)
        assert data["tf"] == "D" and len(data["bars"]) == 1
        with urllib.request.urlopen(server.url + "api/overlays?tf=W") as r:
            assert json.load(r)["tf"] == "W"
        req = urllib.request.Request(server.url + "api/settings", data=json.dumps({"daily_night": True}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            assert json.load(r)["daily_night"] is True
        assert src.store.with_night is True
    finally:
        server.stop()


def test_period_reset_only_reloads_periods():
    from txchart.app.server import Broadcaster
    from tests.test_server import Source

    src = Source()
    b = Broadcaster(src)
    q = b.add_client()
    src.store.set_daily_night(True)
    b.flush()
    msgs = [q.get().decode() for _ in range(q.qsize())]
    reset = next(m for m in msgs if m.startswith("event: reset"))
    assert json.loads(reset.split("data: ", 1)[1]) == {"tfs": ["D", "W", "M"]}
