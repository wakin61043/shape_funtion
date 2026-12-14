import json
import urllib.error
import urllib.request

import pytest

from txchart.app.server import ChartServer
from txchart.orderbox import fee, net, next_down, next_up, quote
from txchart.store import CandleStore
from tests.conftest import minute_bars


def test_fee_is_2_8_discount_with_minimum():
    assert fee(150_000) == 59  # 150,000 × 0.1425% × 0.28 = 59.85，無條件捨去
    assert fee(10_000) == 20  # 單筆最低 20 元


def test_tick_steps_cross_50():
    assert next_up(4999) == 5000 and next_up(5000) == 5005
    assert next_down(5000) == 4999 and next_down(5005) == 5000 and next_down(5003) == 5000


def test_quote_30_dollars_5_lots():
    q = quote("30", "5")
    # 成交 150,000；手續費 59 + 59；證交稅 150
    assert q["amount"] == 150_000 and q["costs"] == 268 and q["total"] == 150_268
    # 30.65 淨賺 2,977 未達 3,000；30.66 淨賺 3,027
    assert q["tp"] == 30.66 and q["tp_net"] == 3027 and net(3000, 3065, 5) < 3000
    # 29.76 含費用虧 1,466；再低一檔 29.75 虧 1,516 超過 1,500
    assert q["sl"] == 29.76 and q["sl_loss"] == 1466 and -net(3000, 2975, 5) > 1500


def test_quote_short_30_dollars_5_lots():
    q = quote("30", "5", "short")
    assert q["total"] == 150_268  # 總金額與做多相同（證交稅都在賣出那邊）
    # 做空停利往下：29.34 淨賺 3,033；29.35 只賺 2,983
    assert q["tp"] == 29.34 and q["tp_net"] == 3033 and net(3000, 2935, 5, "short") < 3000
    # 做空停損往上：30.24 虧 1,469；30.25 虧 1,519 超過 1,500
    assert q["sl"] == 30.24 and q["sl_loss"] == 1469 and -net(3000, 3025, 5, "short") > 1500


def test_quote_uses_0_05_ticks_above_50():
    q = quote(52.35, 2)
    assert round(q["tp"] * 100) % 5 == 0 and round(q["sl"] * 100) % 5 == 0
    assert q["tp_net"] >= q["amount"] * 0.02 and q["sl_loss"] <= q["amount"] * 0.01


    s = quote(52.35, 2, "short")
    assert round(s["tp"] * 100) % 5 == 0 and round(s["sl"] * 100) % 5 == 0
    assert s["tp"] < 52.35 < s["sl"]


@pytest.mark.parametrize("price,lots,side", [("0", 1, "long"), ("30", 0, "long"), ("abc", 1, "long"), ("30", 1000, "long"), ("30", 1, "both")])
def test_quote_rejects_bad_input(price, lots, side):
    with pytest.raises(ValueError):
        quote(price, lots, side)


class Source:
    def __init__(self):
        self.store = CandleStore()
        self.store.load_minutes(minute_bars("2026-12-15 08:45", 30))

    def status(self):
        return {"symbol": "TXFL6", "state": "live", "session": "day"}


def test_quote_api(tmp_path):
    from txchart.settings import SettingsStore

    server = ChartServer(Source(), port=0, settings=SettingsStore(tmp_path / "s.json"))
    server.start()
    try:
        with urllib.request.urlopen(server.url + "api/order/quote?price=30&lots=5") as r:
            assert json.load(r)["total"] == 150_268
        with urllib.request.urlopen(server.url + "api/order/quote?price=30&lots=5&side=short") as r:
            assert json.load(r)["tp"] == 29.34
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(server.url + "api/order/quote?price=x&lots=5")
        assert e.value.code == 400
        with urllib.request.urlopen(server.url) as r:
            page = r.read().decode()
        assert 'id="orderbox"' in page and 'id="ob-total"' in page
    finally:
        server.stop()
