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
    assert sorted(x["tf"] for x in payload) == [1, 5, 10, 60]  # 每個週期只送最後狀態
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
        with urllib.request.urlopen(server.url) as r:
            assert "台指期看盤" in r.read().decode()
    finally:
        server.stop()
