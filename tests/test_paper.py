import json
import urllib.error
import urllib.request
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from txchart.app.server import ChartServer
from txchart.models import Bar
from txchart.paper import OrderError, PaperBroker, tax
from txchart.settings import SettingsStore
from txchart.store import CandleStore
from txchart.tape import MarketTape
from tests.conftest import tp


class Source:
    """時鐘跟著行情走的假資料來源。"""

    def __init__(self, at="2026-12-15 09:00:00", price=20000, end=None):
        self.store = CandleStore()
        self.tape = MarketTape()
        self.clock = tp(at)
        self.contract = SimpleNamespace(symbol="TXFA7", end_date=end)
        self.store.load_minutes([Bar(self.clock - timedelta(minutes=1), price, price, price, price, 1)])

    def now(self):
        return self.clock

    def status(self):
        return {"symbol": "TXFA7", "state": "live", "session": "day"}

    def trade(self, price, at=None, seconds=1):
        self.clock = tp(at) if at else self.clock + timedelta(seconds=seconds)
        self.store.apply_trade(self.clock, price, 1)

    def book(self, bid, size=5, trial=False):
        """買一 bid、賣一 bid+1，每檔 size 口、每檔差 1 點。"""
        self.tape.set_book(self.clock, [{"price": bid - i, "size": size} for i in range(5)],
                           [{"price": bid + 1 + i, "size": size} for i in range(5)], trial)


@pytest.fixture
def mk():
    def make(path=None, capital=10_000_000, **kw):
        src = Source(**kw)
        broker = PaperBroker(src, path)
        broker.reset(capital)
        src.trade(src.store.last(1).close)
        src.book(int(src.store.last(1).close) - 1)
        return src, broker

    return make


def reasons(state):
    return [f.get("reason") or f["note"] for f in state["fills"]]


def test_market_round_trip_pnl_and_costs(mk):
    src, b = mk()
    s = b.order("buy", "market", 1)
    assert s["position"]["avg"] == 20000 and s["position"]["side"] == 1  # 買在賣一
    cost = 50 + tax(20000, 200, 1)
    assert tax(20000, 200, 1) == 80 and s["balance"] == 10_000_000 - cost
    src.trade(20100)
    src.book(20099)
    assert b.state()["unrealized"] == 20_000
    s = b.close()  # 賣在買一 20099
    exit_cost = 50 + tax(20099, 200, 1)
    assert s["position"] is None
    assert s["realized"] == 99 * 200 - cost - exit_cost == s["fills"][0]["pnl"]
    assert s["stats"] == {"count": 1, "win_rate": 100, "profit_factor": None}


def test_market_order_walks_the_book_and_falls_back_to_slippage(mk):
    src, b = mk()
    assert b.order("buy", "market", 10)["position"]["avg"] == 20000.5  # 5 口 20000、5 口 20001
    src, b = mk()
    src.book(19999, trial=True)  # 試撮的五檔不能拿來成交
    assert b.order("sell", "market", 1)["position"]["avg"] == 19999


def test_partial_close_and_reverse(mk):
    src, b = mk(capital=100_000_000)
    b.order("buy", "market", 3)
    s = b.order("sell", "market", 1)
    assert s["position"]["qty"] == 2 and s["position"]["avg"] == 20000
    s = b.order("sell", "market", 5, tp_pts=100, sl_pts=50)
    pos = s["position"]
    assert (pos["side"], pos["qty"], pos["avg"], pos["tp"], pos["sl"]) == (-1, 3, 19999, 19899, 20049)
    assert s["stats"]["count"] == 2
    b.close()
    s = b.state()
    assert s["realized"] == sum(t["pnl"] for t in b._s["trades"])  # 逐筆損益加起來等於帳戶變化


def test_limit_order_needs_trade_through(mk):
    src, b = mk()
    b.order("buy", "limit", 1, 19990)
    src.trade(19990)  # 剛好到價：不知道排不排得到，不算成交
    assert b.state()["position"] is None and len(b.state()["orders"]) == 1
    src.trade(19989)
    assert b.state()["position"]["avg"] == 19990 and b.state()["orders"] == []


def test_limit_order_fills_when_quote_reaches_it(mk):
    src, b = mk()
    b.order("sell", "limit", 1, 20010)
    src.trade(20009)
    src.book(20010)
    assert b.state()["position"]["avg"] == 20010


def test_marketable_limit_fills_at_quote(mk):
    src, b = mk()
    assert b.order("buy", "limit", 1, 20050)["position"]["avg"] == 20000


def test_stop_order_triggers_then_market(mk):
    src, b = mk()
    with pytest.raises(OrderError, match="高於現價"):
        b.order("buy", "stop", 1, 19990)
    b.order("buy", "stop", 1, 20020)
    src.trade(20019)
    assert b.state()["position"] is None
    src.trade(20021)  # 五檔還停在 20000：不能成交在比觸發價好的地方
    pos = b.state()["position"]
    assert pos["avg"] == 20021 and pos["side"] == 1


@pytest.mark.parametrize("price,reason", [(20101, "停利"), (19949, "停損")])
def test_take_profit_and_stop_loss(mk, price, reason):
    src, b = mk()
    b.order("buy", "market", 1, tp_pts=100, sl_pts=50)
    src.book(price - 1, trial=True)
    src.trade(price)
    s = b.state()
    assert s["position"] is None and reasons(s)[0] == reason
    assert s["fills"][0]["price"] == (20100 if reason == "停利" else 19948)


def test_protect_validates_side_and_can_clear(mk):
    src, b = mk()
    b.order("sell", "market", 1)
    with pytest.raises(OrderError, match="低於現價"):
        b.protect(20100, None)
    with pytest.raises(OrderError, match="高於現價"):
        b.protect(None, 19900)
    assert b.protect(19900, 20100)["position"]["sl"] == 20100
    assert b.protect("", None)["position"]["tp"] is None


def test_margin_is_checked_for_new_positions_only(mk):
    src, b = mk(capital=800_000)
    b.order("buy", "market", 1)
    with pytest.raises(OrderError, match="保證金不足"):
        b.order("buy", "market", 1)
    assert b.order("sell", "market", 1)["position"] is None


def test_products_scale_point_margin_and_fee(mk):
    src, b = mk(capital=200_000)
    s = b.configure("MTX")
    assert s["point"] == 50 and s["margin_per_lot"] == 175_250 and s["fee"] == 25
    b.order("buy", "market", 1)
    with pytest.raises(OrderError, match="先平倉"):
        b.configure("TX")
    src.trade(20010)
    assert b.state()["unrealized"] == 500
    assert b.configure(fee=30)["fee"] == 30


def test_forced_liquidation(mk):
    src, b = mk(capital=800_000)
    b.order("buy", "market", 1)
    src.trade(17000)  # 虧 60 萬，權益數約 20 萬，仍高於 25%
    assert b.state()["position"]
    src.trade(16800)
    assert reasons(b.state())[0] == "保證金不足強制平倉"


def test_day_orders_expire_but_protection_stays(mk):
    src, b = mk()
    b.order("buy", "market", 1, sl_pts=100)
    b.order("buy", "limit", 1, 19950)
    src.trade(20000, "2026-12-15 13:44:59")
    src.trade(19960, "2026-12-15 15:00:01")
    s = b.state()
    assert s["orders"] == [] and "已取消" in reasons(s)[0] and s["position"]["sl"] == 19900
    src.trade(19890)
    assert b.state()["position"] is None


def test_orders_expire_by_clock_after_close(mk):
    src, b = mk()
    b.order("buy", "limit", 1, 19950)
    src.clock = tp("2026-12-15 13:46:30")
    b._price_at = float("-inf")
    b.tick()
    assert b.state()["orders"] == []


def test_closed_market_rejects_market_but_queues_limit(mk):
    src, b = mk()
    src.trade(20000, "2026-12-15 13:44:59")
    src.clock = tp("2026-12-15 14:30:00")
    b._price_at = float("-inf")
    with pytest.raises(OrderError, match="沒有即時報價"):
        b.order("buy", "market", 1)
    b.order("buy", "limit", 1, 20050)
    b.tick()
    assert len(b.state()["orders"]) == 1
    src.trade(19980, "2026-12-15 15:00:00")
    assert b.state()["position"]["avg"] == 19980  # 開盤價比限價好，成交在開盤價


def missed(start, *hl):
    return [Bar(tp(start) + timedelta(minutes=i), o, h, lo, c, 1) for i, (o, h, lo, c) in enumerate(hl)]


def test_missed_minutes_are_replayed_after_restart(mk, tmp_path):
    path = tmp_path / "paper.json"
    src, b = mk(path)
    b.order("buy", "market", 1, tp_pts=100, sl_pts=50)
    b.stop()

    again = Source(at="2026-12-15 09:10:00")
    again.store.load_minutes(missed("2026-12-15 09:01", (20000, 20010, 19990, 20005), (20005, 20120, 19940, 20000)))
    b2 = PaperBroker(again, path)
    assert b2.state()["position"]["avg"] == 20000
    b2.tick()
    s = b2.state()
    assert s["position"] is None and reasons(s)[0] == "停損"  # 同一根兩邊都碰到：當作先停損
    assert s["fills"][0]["price"] == 19949 and s["fills"][0]["time"].startswith("2026-12-15T09:02")


def test_replay_ignores_moves_before_the_order(mk):
    src, b = mk()
    src.trade(20000, "2026-12-15 09:05:10")
    b.order("buy", "limit", 1, 19950)
    src.clock = tp("2026-12-15 09:08:00")
    for bar in missed("2026-12-15 09:04", (20000, 20000, 19900, 20000), (20000, 20000, 19900, 20000), (20000, 20001, 19960, 20000)):
        src.store.upsert_minute(bar)
    src.trade(20000)
    assert len(b.state()["orders"]) == 1


def test_expiry_settles_position(mk):
    src, b = mk(end=date(2026, 12, 16))
    b.order("buy", "market", 1)
    src.trade(20200, "2026-12-16 13:29:50")
    src.contract = SimpleNamespace(symbol="TXFB7", end_date=date(2027, 1, 20))
    src.trade(20500, "2026-12-16 13:31:00")
    s = b.state()
    assert s["position"] is None and reasons(s)[0] == "到期結算" and s["fills"][0]["price"] == 20200


def test_bad_input_and_broken_file(mk, tmp_path):
    src, b = mk()
    for args in [("up", "market", 1), ("buy", "x", 1), ("buy", "market", 0), ("buy", "market", 1.5),
                 ("buy", "market", True), ("buy", "limit", 1, None), ("buy", "limit", 1, 1), ("buy", "limit", 1, float("nan"))]:
        with pytest.raises(OrderError):
            b.order(*args)
    path = tmp_path / "paper.json"
    path.write_text("{broken")
    assert PaperBroker(Source(), path).state()["balance"] == 1_000_000
    assert (tmp_path / "paper.bad.json").exists()


def test_tick_pushes_full_state_only_when_changed(mk):
    src, b = mk()
    got = []
    b.subscribe(lambda event, data: got.append(event))
    b.tick()
    b.tick()
    src.trade(20005)
    b.tick()
    b.order("buy", "market", 1)
    b.tick()
    assert got == ["paper", "paper_mark", "paper"]


def test_http_api(tmp_path):
    src = Source()
    server = ChartServer(src, port=0, settings=SettingsStore(tmp_path / "s.json"), paper_path=tmp_path / "paper.json")
    server.start()

    def post(action, **body):
        req = urllib.request.Request(server.url + "api/paper/" + action, json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            return json.load(r)

    try:
        src.trade(20000)
        assert post("order", side="buy", type="market", qty=1, sl_pts=50)["position"]["sl"] == 19951
        oid = post("order", side="sell", type="limit", qty=1, price=20100)["orders"][0]["id"]
        assert post("cancel", id=oid)["orders"] == []
        assert post("protect", tp=20200, sl=None)["position"]["tp"] == 20200
        assert post("close")["position"] is None
        with pytest.raises(urllib.error.HTTPError) as e:
            post("close")
        assert e.value.code == 400 and "沒有部位" in json.load(e.value)["error"]
        assert post("reset", capital=500000)["equity"] == 500000
        with urllib.request.urlopen(server.url + "api/paper") as r:
            assert json.load(r)["capital"] == 500000
        assert (tmp_path / "paper.json").exists()
    finally:
        server.stop()
