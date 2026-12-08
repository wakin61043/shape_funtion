"""最佳五檔、成交明細、繪圖與配色設定。"""

import json
import urllib.request

from txchart.app.server import Broadcaster, ChartServer
from txchart.live import parse_books_message, parse_trades_message
from txchart.settings import MAX_DRAWINGS, SettingsStore, normalize
from txchart.tape import MarketTape, trade_side
from tests.conftest import tp
from tests.test_server import Source

BOOKS = {
    "event": "data",
    "channel": "books",
    "id": "x",
    "data": {
        "symbol": "TXFG4", "type": "FUTURE", "exchange": "TAIFEX",
        "bids": [{"price": 23187, "size": 13}, {"price": 23186, "size": 15}],
        "asks": [{"price": 23189, "size": 5}, {"price": 23190, "size": 14}],
        "time": 1718942376775000,
    },
}


def test_parse_books_message():
    book = parse_books_message(json.dumps(BOOKS))
    assert book.bids[0] == {"price": 23187, "size": 13} and book.asks[1]["size"] == 14
    assert book.time == tp("2024-06-21 11:59:36.775") and not book.trial
    assert parse_books_message({"event": "data", "channel": "trades", "data": {}}) is None


def test_trade_keeps_bid_ask():
    msg = {"event": "data", "channel": "trades", "data": {
        "symbol": "TXFL6", "type": "FUTURE", "time": 1796287500000000, "serial": 3,
        "trades": [{"price": 23380, "size": 2, "bid": 23379, "ask": 23380}]}}
    (t,) = parse_trades_message(msg)
    assert (t.bid, t.ask) == (23379, 23380)
    assert trade_side(t.price, t.bid, t.ask) == 1
    assert trade_side(23379, 23379, 23380) == -1 and trade_side(5, None, None) == 0


def test_tape_dedup_backfill_and_snapshot():
    tape = MarketTape(max_trades=3)
    events = []
    tape.subscribe(lambda kind, payload: events.append(kind))
    t0 = tp("2026-12-03 09:00:01")
    assert tape.backfill([{"time": t0, "price": 100, "size": 1, "serial": 1}]) == 1
    tape.add_trade(t0, 100, 1, serial=1)  # 重複：略過
    tape.add_trade(tp("2026-12-03 09:00:02"), 101, 2, 100, 101, serial=2)
    tape.set_book(t0, [{"price": 100, "size": 3}, {"price": 0, "size": 0}], [{"price": 101, "size": 4}])
    snap = tape.snapshot()
    assert [r["p"] for r in snap["trades"]] == [101, 100]  # 新的在前
    assert snap["trades"][0] == {"t": "09:00:02", "p": 101, "q": 2, "s": 1}
    assert snap["book"]["bids"] == [[100, 3]]  # 空檔位去掉
    assert events == ["reset", "trade", "book"]
    assert tape.backfill([{"time": t0, "price": 1, "size": 1}]) == 0  # 已有即時成交就不再補


def test_broadcaster_pushes_book_and_trades():
    src = Source()
    src.tape = MarketTape()
    b = Broadcaster(src)
    q = b.add_client()
    src.tape.add_trade(tp("2026-12-03 09:15:01"), 1, 1)
    src.tape.add_trade(tp("2026-12-03 09:15:02"), 2, 1)
    src.tape.set_book(tp("2026-12-03 09:15:02"), [{"price": 1, "size": 1}], [{"price": 2, "size": 1}])
    b.flush()
    msgs = []
    while not q.empty():
        msgs.append(q.get().decode())
    trades = next(m for m in msgs if m.startswith("event: trades"))
    assert [x["p"] for x in json.loads(trades.split("data: ", 1)[1])] == [1, 2]  # 舊→新
    assert any(m.startswith("event: book") for m in msgs)


def test_depth_endpoint(tmp_path):
    src = Source()
    src.tape = MarketTape()
    src.tape.add_trade(tp("2026-12-03 09:15:01"), 7, 1)
    server = ChartServer(src, port=0, settings=SettingsStore(tmp_path / "s.json"))
    server.start()
    try:
        with urllib.request.urlopen(server.url + "api/depth") as r:
            data = json.load(r)
        assert data["book"] is None and data["trades"][0]["p"] == 7
    finally:
        server.stop()


def test_settings_theme_and_drawings(tmp_path):
    assert normalize({})["theme"] == "dark" and normalize({})["drawings"] == []
    assert normalize({"theme": "evil"})["theme"] == "dark"
    raw = [
        {"id": "a", "type": "trend", "points": [{"t": 1, "p": 2.345}, {"t": 3, "p": 4}], "color": "#FFDA1A", "width": 9},
        {"id": "b", "type": "channel", "points": [{"t": 1, "p": 2}]},  # 點不夠：丟掉
        {"id": "c", "type": "nope", "points": []},
        {"id": "a", "type": "hline", "points": [{"t": 1, "p": 2}]},  # id 重複：丟掉
        {"id": "d", "type": "text", "points": [{"t": 1, "p": 2}], "text": "前高", "color": "red"},
    ]
    out = normalize({"drawings": raw})["drawings"]
    assert [d["id"] for d in out] == ["a", "d"]
    assert out[0]["color"] == "#ffda1a" and out[0]["width"] == 4 and out[0]["points"][0]["p"] == 2.35
    assert out[1]["text"] == "前高" and out[1]["color"].startswith("#")
    many = [{"id": f"x{i}", "type": "hline", "points": [{"t": i, "p": 1}]} for i in range(MAX_DRAWINGS + 20)]
    assert len(normalize({"drawings": many})["drawings"]) == MAX_DRAWINGS
    store = SettingsStore(tmp_path / "s.json")
    store.update({"theme": "klein", "drawings": raw[:1]})
    again = SettingsStore(tmp_path / "s.json").get()
    assert again["theme"] == "klein" and again["drawings"][0]["id"] == "a"
