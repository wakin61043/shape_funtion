import json
import threading
import urllib.request

from txchart.app.server import Broadcaster, ChartServer, bar_to_json
from txchart.store import CandleStore
from tests.conftest import minute_bars, tp


class Source:
    def __init__(self):
        self.store = CandleStore()
        self.store.load_minutes(minute_bars("2026-12-03 08:45", 30))

    def status(self):
        return {"symbol": "TXFL6", "state": "live", "session": "day"}


def test_bar_time_is_shifted_to_taipei_wall_clock():
    (b,) = minute_bars("2026-12-03 08:45", 1)
    # 2026-12-03 08:45 視為 UTC 的秒數
    assert bar_to_json(b)["time"] == 1796287500


def test_broadcaster_coalesces_updates():
    src = Source()
    b = Broadcaster(src)
    q = b.add_client()
    src.store.apply_trade(tp("2026-12-03 09:15:01"), 1, 1)
    src.store.apply_trade(tp("2026-12-03 09:15:02"), 2, 1)
    b.flush()
    msgs = []
    while not q.empty():
        msgs.append(q.get().decode())
    bars_msg = next(m for m in msgs if m.startswith("event: bars"))
    payload = json.loads(bars_msg.split("data: ", 1)[1])
    tfs = [x["tf"] for x in payload]
    assert sorted(tfs, key=str) == sorted([1, 5, 10, 15, 30, 60, 240, "D", "W", "M"], key=str)  # 每個週期只送最後狀態
    assert all(x["close"] == 2 for x in payload)
    assert any(m.startswith("event: status") for m in msgs)


def test_http_endpoints():
    server = ChartServer(Source(), port=0)
    server.start()
    try:
        with urllib.request.urlopen(server.url + "api/bars?tf=5") as r:
            data = json.load(r)
        assert data["tf"] == 5 and len(data["bars"]) == 6
        with urllib.request.urlopen(server.url + "api/status") as r:
            assert json.load(r)["symbol"] == "TXFL6"
        with urllib.request.urlopen(server.url + "api/bars?tf=5") as r:
            times = [b["time"] for b in json.load(r)["bars"]]
        q = f"api/bar_pos?tf=5&ref={times[3]}&t={times[1] + 60},{times[0] - 600}"
        with urllib.request.urlopen(server.url + q) as r:
            data = json.load(r)
        assert data["pos"] == [[-2, times[1], times[2]], None]
        with urllib.request.urlopen(server.url) as r:
            assert "台指期看盤" in r.read().decode()
    finally:
        server.stop()


def test_overlays_follow_until():
    """拖回過去時（until），圖層只用畫面右緣以前的 K 棒計算；拖到最新等同即時。"""
    from txchart.app.server import OverlayCache, completed_bars, _ts
    from txchart.settings import SettingsStore

    src = Source()
    series = src.store.bars(5)
    assert [b.time for b in completed_bars(series)] == [b.time for b in series[:-1]]
    cut = _ts(series[2].time)
    assert [b.time for b in completed_bars(series, cut)] == [b.time for b in series[:3]]
    assert completed_bars(series, cut + 299) == completed_bars(series, cut)  # 落在同一根 K 內

    class Settings:
        version = 0

        def get(self):
            return {"enabled": ["vwap"], "params": {}}

    seen = []
    cache = OverlayCache(src.store, Settings())
    import txchart.app.server as srv
    orig = srv.compute_overlays
    srv.compute_overlays = lambda bars, *a: seen.append(len(bars)) or orig(bars, *a)
    try:
        live = cache.get(5)
        assert cache.get(5, _ts(series[-1].time)) is live  # 拖到最新 → 共用即時快取
        past = cache.get(5, cut)
        assert cache.get(5, cut + 60) is past
        vw = [s for s in past["vwap"] if s["kind"] == "polyline"]
        assert vw and max(t for s in vw for t, _ in s["points"]) <= cut
    finally:
        srv.compute_overlays = orig
    assert seen == [len(series) - 1, 3]


def test_overlays_endpoint_accepts_until(tmp_path, monkeypatch):
    monkeypatch.setenv("TXCHART_HOME", str(tmp_path))
    server = ChartServer(Source(), port=0)
    server.start()
    try:
        with urllib.request.urlopen(server.url + "api/overlays?tf=5&until=1796288400") as r:
            data = json.load(r)
        assert data["until"] == 1796288400 and isinstance(data["overlays"], dict)
    finally:
        server.stop()
