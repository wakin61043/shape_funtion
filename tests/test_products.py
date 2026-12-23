"""台指期以外的商品：代號、交易時段、歷史資料、即時訊息、清單搜尋、同時開多個商品。"""

import json
import threading
import urllib.error
import urllib.request
from datetime import date, datetime, time, timedelta

import pytest

from txchart.aggregate import resample
from txchart.analysis import run as run_analysis
from txchart.analysis.market import Market
from txchart.app.hub import HubFull
from txchart.app.server import ChartServer
from txchart.catalog import Catalog
from txchart.demo import DemoCatalog, DemoService
from txchart.fugle_api import Cancelled, RateLimiter, candles_to_bars, explain_error
from txchart.instruments import parse, with_details
from txchart.live import LiveFeed, parse_trades_message
from txchart.models import Bar
from txchart.product_history import ProductHistory
from txchart.service import ProductService, derive_schedule
from txchart.sessions import STOCK_SCHEDULE, TX_SCHEDULE, Schedule, Session, bucket_start, trading_day
from txchart.settings import SettingsStore, normalize
from txchart.store import CandleStore
from tests.conftest import minute_bars, tp
from tests.test_server import Source

TODAY = date(2026, 12, 21)


# ---- 代號 --------------------------------------------------------------------
def test_parse_ids():
    assert parse("S:2330").kind == "stock" and parse("S:0050").kind == "etf" and parse("").id == "F:TXF"
    f = parse("F:CDF")
    assert f.continuous and (f.product, f.contract_month) == ("CDF", "1!")
    c = parse("C:TXFC7", TODAY)
    assert (c.product, c.contract_month) == ("TXF", "202703")
    w = parse("C:MX2A7", TODAY)
    assert (w.product, w.contract_month) == ("MXF", "202701W2")
    o = parse("O:TXO48000J6", TODAY)
    assert (o.product, o.contract_month, o.strikes, o.call_put) == ("TXO", "202610", (48000,), "CALL")
    p = parse("O:TX132000M7", TODAY)  # 週三到期的一月賣權
    assert (p.product, p.contract_month, p.call_put) == ("TXO", "202701W1", "PUT")
    assert parse("O:TXV32000A7", TODAY).contract_month == "202701F2"


def test_weekly_stock_options():
    """股票週選擇權：最後一碼是週別、沒有年份；履約價與週別以合約清單的名稱、到期日為準。"""
    o = parse("O:CDO25500XN", TODAY)
    assert (o.product, o.contract_month, o.call_put, o.strikes[0]) == ("CDO", "202612W5", "PUT", 2550)
    assert parse("O:CDO22000LM", TODAY).contract_month == "202612W4"
    assert parse("O:CDO22000AJ", TODAY).contract_month == "202701W1"  # 跨年
    d = with_details(o, {"name": "台積電選擇權W5126;2550賣權", "startDate": "2026-12-16", "endDate": "2026-12-30"})
    assert (d.contract_month, d.strikes, d.start) == ("202612W5", (2550,), date(2026, 12, 16))
    assert with_details(o, {"endDate": "2026-12-31"}).contract_month == "202612W5"  # 順延到週四：沿用代碼
    m = parse("O:CDO17000A7", TODAY)
    assert with_details(m, {"endDate": "2027-01-20"}).contract_month == "202701"  # 月契約不加週別


@pytest.mark.parametrize("bad", ["2330", "S:../x", "S:23 30", "X:2330", "F:TXFC7", "C:2330", "O:TXO", "C:TXFA7/B7"])
def test_parse_rejects(bad):
    with pytest.raises(ValueError):
        parse(bad)


# ---- 交易時段 -----------------------------------------------------------------
def test_stock_schedule_buckets():
    s = STOCK_SCHEDULE
    assert bucket_start(tp("2026-12-21 09:07"), 5, s) == tp("2026-12-21 09:05")
    assert bucket_start(tp("2026-12-21 13:10"), 60, s) == tp("2026-12-21 13:00")
    # 收盤集合競價（可能延後幾分鐘）併入最後一根
    assert bucket_start(tp("2026-12-21 13:30"), 1, s) == tp("2026-12-21 13:29")
    assert bucket_start(tp("2026-12-21 13:33:10"), 5, s) == tp("2026-12-21 13:25")
    assert bucket_start(tp("2026-12-21 14:30"), 5, s) is None and bucket_start(tp("2026-12-21 20:00"), 5, s) is None
    assert trading_day(tp("2026-12-21 10:00"), s) == TODAY


def _ticker(sym, o, c, **kw):
    return {"symbol": sym, "openDatetime": f"{o}:00.000+08:00", "closeDatetime": f"{c}:00.000+08:00", **kw}


def test_derive_schedule_ignores_early_close_of_expiring_contract():
    day = [_ticker("CDFL6", "2026-12-16T08:45", "2026-12-16T13:30")] + [
        _ticker(s, "2026-12-16T08:45", "2026-12-16T13:45") for s in ("CDFA7", "CDFC7")]
    night = [_ticker("CDFA7", "2026-12-15T17:25", "2026-12-16T05:00")]
    assert derive_schedule(day, night) == Schedule(time(8, 45), time(13, 45), time(17, 25), time(5, 0))
    fx = derive_schedule([_ticker("RHFA7", "2026-12-16T08:45", "2026-12-16T16:15")], [])
    assert fx.day_close == time(16, 15) and not fx.has_night
    assert bucket_start(tp("2026-12-16 16:15"), 60, fx) == tp("2026-12-16 15:45")


def test_store_uses_schedule():
    store = CandleStore(schedule=STOCK_SCHEDULE)
    store.set_daily_night(True)  # 沒有夜盤的商品不受影響
    minutes = minute_bars("2026-12-21 09:00", 10, base=100)
    store.load_minutes(minutes)
    assert store.apply_trade(tp("2026-12-21 13:31"), 120, 7)
    assert store.last(5).time == tp("2026-12-21 13:25") and store.last("D").close == 120
    assert not store.apply_trade(tp("2026-12-21 15:30"), 1, 1)


# ---- 分析圖層 -----------------------------------------------------------------
def test_analysis_labels_follow_decimals_and_sessions():
    bars = [Bar(b.time, b.open / 1000, b.high / 1000, b.low / 1000, b.close / 1000, 1)
            for d in ("18", "21") for b in minute_bars(f"2026-12-{d} 09:00", 60, base=46000)]
    out = run_analysis(bars, ["liq", "vwap"], None, Market(STOCK_SCHEDULE, 2))
    assert [s.label for s in out["liq"] if getattr(s, "style", "") == "liq-session"] == ["前盤高 46.06", "前盤低 46.00"]
    assert any(s.label == "VWAP" and s.points[-1][1] == round(s.points[-1][1], 3) for s in out["vwap"] if hasattr(s, "points"))
    daily = [Bar(tp(f"2026-12-{d:02d} 00:00"), 10, 11, 9, 10, 1) for d in range(1, 20)]
    assert run_analysis(daily, ["vwap"], None, Market(STOCK_SCHEDULE, 2))["vwap"] == []  # 日 K 不畫盤中 VWAP


# ---- 富果資料 -----------------------------------------------------------------
class Err(Exception):
    def __init__(self, code):
        super().__init__(f"HTTP {code}")
        self.status_code = code


class FakeGw:
    """依富果文件的格式回傳資料。"""

    api_key = "k"

    def __init__(self, listed=date(2025, 6, 2)):
        self.calls = []
        self.listed = listed

    def background(self, cancelled=None):
        return self

    def stock_ticker(self, symbol):
        if symbol == "9999":
            raise Err(404)
        return {"symbol": symbol, "name": "台積電", "market": "TSE", "referencePrice": 1000, "previousClose": 1000}

    def stock_historical(self, symbol, start, end, tf, volume_field="volume"):
        self.calls.append((start, end, tf, volume_field))
        out, d = [], max(start, self.listed)
        while d <= end:
            if d.weekday() < 5:
                if tf == "D":
                    out.append(Bar(tp(f"{d} 00:00"), 1000, 1010, 990, 1005, 5e6))
                else:
                    out += minute_bars(f"{d} 09:00", 2, base=1000)
                    out.append(Bar(tp(f"{d} 13:30"), 1005, 1005, 1005, 1005, 500))
            d += timedelta(days=1)
        return out

    def stock_intraday(self, symbol):
        return []

    def stock_trades(self, symbol, limit=100):
        return []

    def tickers(self, product, session=Session.DAY, type_="FUTURE"):
        if type_ == "OPTION":
            return [_ticker("CDO01000A7", "2026-12-21T08:45", "2026-12-21T13:45", name="台積電選擇權", contractType="S",
                            startDate="2026-10-22", endDate="2027-01-20")] if session is Session.DAY else []
        day = session is Session.DAY
        hours = ("2026-12-21T08:45", "2026-12-21T13:45") if day else ("2026-12-21T17:25", "2026-12-22T05:00")
        return [_ticker(f"CDF{m}", *hours, name=f"台積電期貨0{i}7", contractType="S", startDate="2026-01-22",
                        endDate=e, referencePrice=1001) for i, (m, e) in enumerate((("A7", "2027-01-20"), ("B7", "2027-02-17")), 1)]

    def intraday_trades(self, *a):
        return []

    def intraday_candles(self, *a):
        return []

    def historical_candles(self, product, month, start, end, tf, session, strike=None, call_put=None):
        self.calls.append((product, month, tf, session, strike, call_put))
        if strike not in (None, 100.0):
            return []
        t = "09:00" if session is Session.DAY else "18:00"
        return [Bar(tp(f"{end} {'00:00' if tf == 'D' else t}"), 1000.5, 1001, 1000, 1000.5, 3)]


def test_stock_history_units_closing_auction_and_cache(tmp_path):
    gw = FakeGw()
    h = ProductHistory(gw, parse("S:2330"), STOCK_SCHEDULE)
    recent = h.recent("2330", 4, today=TODAY)
    assert [b.time.strftime("%H:%M") for b in recent[-3:]] == ["09:00", "09:01", "13:29"]  # 13:30 併入 13:29
    regular, night = h.daily(path=tmp_path / "d.json", today=TODAY)
    assert night == {} and min(regular) == date(2025, 6, 2) and max(regular) == TODAY
    assert regular[TODAY].volume == 5000  # 日 K 股 → 張
    # 上市之前整年沒有資料就停，不會一路查到 2010 年
    assert min(c[0] for c in gw.calls) > date(2023, 1, 1)
    gw.calls.clear()
    again, _ = h.daily(path=tmp_path / "d.json", today=TODAY + timedelta(days=1))
    assert len(gw.calls) == 1 and gw.calls[0][0] == TODAY - timedelta(days=14)
    assert min(again) == date(2025, 6, 2)


def test_index_volume_is_turnover(tmp_path):
    gw = FakeGw()
    h = ProductHistory(gw, parse("I:IX0001"), STOCK_SCHEDULE)
    h.daily(path=tmp_path / "d.json", today=TODAY)
    assert {c[3] for c in gw.calls} == {"turnover"}
    assert h.scale([Bar(tp("2026-12-21 09:00"), 1, 1, 1, 1, 4.5e11)])[0].volume == 4500  # 元 → 億


def test_intraday_history_months_cached_and_partial_on_failure(tmp_path):
    gw = FakeGw(listed=date(2026, 9, 1))
    h = ProductHistory(gw, parse("S:2330"), STOCK_SCHEDULE)
    paths = lambda m: tmp_path / f"{m}.json"  # noqa: E731
    bars = h.intraday(today=TODAY, path_for=paths)
    assert bars[0].time == tp("2026-09-01 09:00") and bars[-1].time == tp("2026-12-21 13:25")
    assert bars == resample(bars, 5, STOCK_SCHEDULE)
    n = len(gw.calls)
    assert n == 6  # 12～9 月有資料，連續兩個月沒資料就停
    h.intraday(today=TODAY, path_for=paths)
    assert len(gw.calls) == n + 1  # 只重抓本月

    def boom(*a, **k):
        raise Err(500)

    gw.stock_historical = boom
    assert h.intraday(today=TODAY, path_for=paths) == []  # 本月失敗：不寫快取、不丟例外


def test_option_strike_decimals_are_probed():
    gw = FakeGw()
    h = ProductHistory(gw, parse("O:CDO01000A7", TODAY), Schedule(night_open=None, night_close=None))
    assert h.fetch(TODAY, TODAY, "D")
    assert [c[4] for c in gw.calls] == [100.0] and gw.calls[-1][5] == "CALL"
    h.fetch(TODAY, TODAY, "D")
    assert gw.calls[-1][4] == 100.0 and len(gw.calls) == 2  # 記住試出來的履約價


def test_daily_cache_drops_older_contract_with_same_code(tmp_path):
    path = tmp_path / "d.json"
    path.write_text(json.dumps({Session.DAY.value: {"bars": {"2025-12-24": [1, 1, 1, 1, 1]}, "checked": "2025-12-31"}}))
    inst = with_details(parse("O:CDO01000XN", TODAY), {"startDate": "2026-12-16"})
    regular, _ = ProductHistory(FakeGw(), inst, Schedule(night_open=None, night_close=None)).daily(path=path, today=TODAY)
    assert list(regular) == [TODAY]


def test_warrant_has_no_history(no_ws):
    gw = FakeGw()
    svc = ProductService("k", parse("W:030001"), history_days=5, gateway=gw)
    svc._load_contract()
    svc._load_history()
    assert gw.calls == [] and "權證" in svc.status()["note"]
    assert ProductService("k", parse("S:2330"), gateway=gw).status()["note"] is None


@pytest.fixture
def no_ws(monkeypatch, tmp_path):
    monkeypatch.setenv("TXCHART_HOME", str(tmp_path))
    feeds = []
    monkeypatch.setattr(LiveFeed, "start", lambda self: feeds.append(self))
    return feeds


def test_product_service_stock(no_ws):
    svc = ProductService("k", parse("S:2330"), history_days=5, gateway=FakeGw())
    svc._load_contract()
    st = svc.status()
    assert st["name"] == "台積電" and st["reference"] == 1000 and st["decimals"] == 2 and st["schedule"]["night"] is None
    feed = no_ws[0]
    assert feed.market == "stock" and feed.quiet
    assert feed._subs() == [{"channel": "trades", "symbol": "2330"}, {"channel": "books", "symbol": "2330"}]
    svc._load_history()
    assert len(svc.store.bars("D")) > 100 and len(svc.store.bars(60)) > 100


def test_product_service_future_rolls_to_front_month_and_derives_hours(no_ws):
    svc = ProductService("k", parse("F:CDF"), history_days=5, gateway=FakeGw())
    svc._load_contract()
    st = svc.status()
    assert svc.contract.symbol == "CDFA7" and st["contract"] == "CDFA7" and st["name"] == "台積電期貨"
    assert svc.store.schedule.night_open == time(17, 25) and st["decimals"] == 2
    assert {s["afterHours"] for s in no_ws[0]._subs()} == {False, True}


def test_product_service_option(no_ws):
    svc = ProductService("k", parse("O:CDO01000A7", TODAY), history_days=5, gateway=FakeGw())
    svc._load_contract()
    assert svc.inst.start == date(2026, 10, 22) and svc.status()["name"] == "台積電選擇權"
    missing = ProductService("k", parse("O:CDO02000A7", TODAY), gateway=FakeGw())
    missing._start_loop()
    assert missing.status()["state"] == "error" and "到期" in missing.status()["message"]


def test_first_minute_and_index_volume_are_corrected(no_ws, monkeypatch):
    """連線當下那一分鐘只收到後半段成交，走完後換成 API 的 K；指數的量也由 API 補上。"""
    import txchart.service as service

    clock = [tp("2026-12-21 09:05:07")]
    monkeypatch.setattr(service, "datetime", type("D", (datetime,), {"now": classmethod(lambda cls, tz=None: clock[0])}))
    api = [Bar(tp("2026-12-21 09:05"), 1000, 1002, 999, 1001, 86), Bar(tp("2026-12-21 09:06"), 1001, 1001, 1001, 1001, 5)]
    for sid, unit in (("S:2330", 1), ("I:IX0001", 1e8)):
        clock[0] = tp("2026-12-21 09:05:07")
        gw = FakeGw()
        svc = ProductService("k", parse(sid), history_days=5, gateway=gw)
        svc._load_contract()
        gw.stock_intraday = lambda symbol: [Bar(b.time, b.open, b.high, b.low, b.close, b.volume * unit) for b in api]
        size = 77 if unit == 1 else 0
        svc.store.apply_trade(tp("2026-12-21 09:05:20"), 1001, size)
        svc._fix_partial_minute(tp("2026-12-21 09:05:50"))  # 還沒走完，不動
        assert svc.store.last(1).volume == size
        svc.store.apply_trade(tp("2026-12-21 09:06:01"), 1001, 0)
        svc._fix_partial_minute(tp("2026-12-21 09:06:20"))
        first = svc.store.tail(1, 2)[0]
        assert (first.open, first.volume) == (1000, 86) and svc.store.tail(5, 1)[0].volume == 86
        assert svc._partial_minute is None and svc.store.last(1).volume == 0  # 進行中的那根不動
        if unit != 1:
            svc._refresh_stock(tp("2026-12-21 09:07:10"))
            assert svc.store.last(1).volume == 5


def test_product_service_unknown_symbol_stops_with_message(no_ws):
    svc = ProductService("k", parse("S:9999"), gateway=FakeGw())
    svc._start_loop()  # 404 不重試，直接結束
    assert svc.status()["state"] == "error" and "查不到" in svc.status()["message"]
    assert "權限" in explain_error(Err(403))


def test_index_live_and_null_candles():
    msg = {"event": "data", "channel": "indices", "data": {"symbol": "IX0001", "index": 35276.44, "time": 1686114510000000}}
    (t,) = parse_trades_message(msg)
    assert t.price == 35276.44 and t.size == 0
    stock = {"event": "data", "channel": "trades", "data": {
        "symbol": "2330", "bid": 567, "ask": 568, "price": 568, "size": 4778, "time": 1685338200000000, "serial": 6652422}}
    (t,) = parse_trades_message(stock)
    assert (t.price, t.size, t.bid, t.ask, t.serial) == (568, 4778, 567, 568, 6652422)
    d = {"date": "2026-12-21", "volume": 0}
    assert candles_to_bars([{**d, "open": None, "high": None, "low": None, "close": None}]) == []
    (b,) = candles_to_bars([{**d, "open": 1, "high": None, "low": None, "close": 2}])
    assert (b.high, b.low) == (2, 1)


def test_live_feed_closes_connection_when_stopped_while_connecting(monkeypatch):
    """切換商品時若正在連線，連上後要立刻關掉，不能占住富果的連線數。"""
    import fugle_marketdata

    closed = []

    class Client:
        def on(self, *a):
            pass

        def connect(self):
            feed.stop()

        def subscribe(self, p):
            raise AssertionError("已經停止，不該再訂閱")

        def disconnect(self):
            closed.append(True)

    monkeypatch.setattr(fugle_marketdata, "WebSocketClient", lambda **k: type("W", (), {"stock": Client()})())
    feed = LiveFeed("k", "2330", lambda t: None, market="stock", subscriptions=[], schedule=STOCK_SCHEDULE, quiet=True)
    feed._run()
    assert closed == [True]


def test_rate_limiter_reserves_quota_for_foreground():
    now = [0.0]
    slept = []

    def sleep(s):
        slept.append(s)
        now[0] += s

    lim = RateLimiter(limit=3, background=2, clock=lambda: now[0], sleep=sleep)
    lim.acquire(True)
    lim.acquire(True)
    lim.acquire()  # 前景還有名額
    assert slept == []
    lim.acquire(True)
    assert now[0] >= 60
    stop = threading.Event()
    stop.set()
    with pytest.raises(Cancelled):
        lim.acquire(True, stop)


# ---- 商品清單 -----------------------------------------------------------------
class ListGw:
    def __init__(self, fail=()):
        self.fail = fail

    def stock_tickers(self, type_, **kw):
        if type_ in self.fail:
            raise Err(403)
        if type_ == "EQUITY":
            return {"TSE": [{"symbol": "2330", "name": "台積電"}, {"symbol": "0050", "name": "元大台灣50"}],
                    "TIB": [{"symbol": "8487", "name": "愛爾達-創"}],
                    "OTC": [{"symbol": "6488", "name": "環球晶"}] if kw.get("exchange") == "TPEx" else [],
                    "ESB": [{"symbol": "7777", "name": "興櫃公司"}] if kw.get("exchange") == "TPEx" else []}.get(kw["market"], [])
        if kw["exchange"] != "TWSE":
            return [{"symbol": "IX0043", "name": "櫃買指數"}] if type_ == "INDEX" else [{"symbol": "700001", "name": "環球晶示範購01"}]
        return [{"symbol": "IX0001", "name": "發行量加權股價指數"}] if type_ == "INDEX" else [{"symbol": "030001", "name": "台積電凱基61購01"}]

    def products(self, type_):
        if type_ in self.fail:
            raise Err(403)
        if type_ == "OPTION":
            return [{"symbol": "TXO", "name": "臺指選擇權"}]
        return [{"symbol": "TXF", "name": "臺股期貨"}, {"symbol": "CDF", "name": "台積電期貨", "underlyingSymbol": "2330"}]

    def tickers(self, product, session, type_):
        if type_ == "OPTION":
            return [{"symbol": "TXO32000A7", "name": "臺指選擇權017"}, {"symbol": "TXO32000M7", "name": "臺指選擇權017"}]
        return [{"symbol": s, "name": "x"} for s in ("TXFA7", "TXFB7", "TXFA7/B7", "CDFA7")]


def test_catalog_search(tmp_path):
    cat = Catalog(ListGw(), path=tmp_path / "c.json")
    cat.refresh()
    ids = lambda q, k="": [x["id"] for x in cat.search(q, k)["items"]]  # noqa: E731
    assert ids("2330") == ["S:2330", "F:CDF", "C:CDFA7"]  # 標的相符的期貨也找得到
    assert ids("台積電")[0] == "S:2330" and ids("台積電 期貨")[0] == "F:CDF"
    assert ids("台指", "option") == ids("臺指", "option") == ["O:TXO32000A7", "O:TXO32000M7"]
    assert ids("臺指 32000 賣權") == ["O:TXO32000M7"]
    assert ids("大盤") == ["I:IX0001"] and ids("fitxn")[0] == "F:TXF" and ids("００５０") == ["S:0050"]
    assert ids("", "future")[:2] == ["F:CDF", "F:TXF"] and ids("沒有這個") == []
    assert ids("")[0] == "F:TXF" and "I:IX0001" in ids("")
    assert ids("6488") == ["S:6488"] and ids("興櫃") == ["S:7777"]  # 上櫃、興櫃要連 exchange 一起查
    assert not any("/" in i for i in ids("TXF"))
    # 舊版程式存的快取：先沿用，但當天就會重新下載
    raw = json.loads((tmp_path / "c.json").read_text(encoding="utf-8"))
    del raw["version"]
    (tmp_path / "old.json").write_text(json.dumps(raw), encoding="utf-8")
    assert len(Catalog(ListGw(), path=tmp_path / "old.json")) == len(cat) and Catalog(ListGw(), path=tmp_path / "old.json")._day is None
    # 重開沿用快取；某一類失敗時保留上次的清單
    again = Catalog(ListGw(fail=("OPTION",)), path=tmp_path / "c.json")
    assert again.search("TXO")["total"] == 2
    again.refresh()
    assert again.search("TXO")["total"] == 2 and again.search("")["failed"] == ["選擇權"]


@pytest.mark.parametrize("empty", [("TSE", "OTC", "ESB"), ("OTC",), ("TSE", "TIB", "OTC", "ESB")])
def test_catalog_keeps_previous_list_when_fugle_returns_empty(tmp_path, empty):
    """富果回傳成功但是空的：不能蓋掉原本的上市櫃清單，也不能當作今天已經更新完。"""
    path = tmp_path / "c.json"
    Catalog(ListGw(), path=path).refresh()

    class Empty(ListGw):
        def stock_tickers(self, type_, **kw):
            return [] if kw.get("market") in empty else super().stock_tickers(type_, **kw)

    cat = Catalog(Empty(), path=path)
    cat._loading = True  # 搜尋時不要另外開背景下載
    n = len(cat)
    cat._day = "2026-12-01"
    cat.refresh()
    assert len(cat) == n and cat.failed == ["stock"] and cat._empty
    assert [x["id"] for x in cat.search("2330", "stock")["items"]] == ["S:2330"] and cat._items["S:6488"].note == "上櫃"
    assert cat._day == "2026-12-01"  # 還要再試
    cat.gw = ListGw()
    cat.refresh()
    assert cat.failed == [] and cat._day == Catalog._today() and len(cat) == n


def test_catalog_early_morning(tmp_path, monkeypatch):
    """清晨富果的股票清單幾乎是空的（興櫃只有 1 筆）：08:30 前沿用昨天的；真的下載到了也不能蓋掉。"""
    import txchart.catalog as catalog

    clock = [tp("2026-12-23 22:30")]
    monkeypatch.setattr(catalog, "datetime", type("D", (datetime,), {"now": classmethod(lambda cls, tz=None: clock[0])}))
    path = tmp_path / "c.json"

    class Gw(ListGw):
        def stock_tickers(self, type_, **kw):
            rows = super().stock_tickers(type_, **kw)
            return [{"symbol": str(7000 + i), "name": f"興櫃{i}"} for i in range(self.n)] if kw.get("market") == "ESB" else rows

    gw = Gw()
    gw.n = 10
    cat = Catalog(gw, path=path)
    cat._loading = True  # 搜尋時不要另外開背景下載
    cat.refresh()
    assert cat._day == "2026-12-23"
    clock[0] = tp("2026-12-24 06:54")
    assert Catalog(gw, path=path)._day == Catalog._today()  # 不必下載
    clock[0] = tp("2026-12-24 08:31")
    assert cat._day != Catalog._today()
    gw.n = 1
    cat.refresh()
    assert cat.search("興櫃", "stock")["total"] == 10 and cat.failed == ["stock"] and cat._day == "2026-12-23"
    gw.n = 9  # 正常增減照樣更新
    cat.refresh()
    assert cat.search("興櫃", "stock")["total"] == 9 and cat._day == "2026-12-24"


# ---- 設定 --------------------------------------------------------------------
def test_drawings_kept_per_symbol(tmp_path):
    s = SettingsStore(tmp_path / "s.json")
    line = lambda p: {"id": "a", "type": "hline", "points": [{"t": 1, "p": p}]}  # noqa: E731
    s.update({"drawings": [line(20000)]})
    s.update({"symbol_drawings": {"S:2330": [line(1085.55)]}})
    out = s.update({"symbol_drawings": {"F:RHF": [line(7.1234)]}})
    assert out["drawings"][0]["points"][0]["p"] == 20000 and set(out["symbol_drawings"]) == {"S:2330", "F:RHF"}
    assert out["symbol_drawings"]["F:RHF"][0]["points"][0]["p"] == 7.1234
    assert set(s.update({"symbol_drawings": {"S:2330": []}})["symbol_drawings"]) == {"F:RHF"}
    assert normalize({"symbol_drawings": {"../x": [line(1)], "S:1": 3}})["symbol_drawings"] == {}


# ---- 伺服器 -------------------------------------------------------------------
class Other(Source):
    def __init__(self, inst):
        super().__init__()
        self.inst, self.stopped = inst, False

    def status(self):
        return {"id": self.inst.id, "symbol": self.inst.symbol, "state": "live", "decimals": 2}

    def stop(self):
        self.stopped = True


@pytest.fixture
def server(tmp_path):
    opened = []

    def opener(inst):
        opened.append(Other(inst))
        return opened[-1]

    srv = ChartServer(Source(), port=0, settings=SettingsStore(tmp_path / "s.json"), opener=opener, catalog=DemoCatalog())
    srv.opened = opened
    srv.start()
    yield srv
    srv.stop()


def _get(server, path):
    with urllib.request.urlopen(server.url + path) as r:
        return json.load(r)


def _open(server, sid, viewer="v1"):
    req = urllib.request.Request(server.url + "api/open", json.dumps({"s": sid, "c": viewer}).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def test_server_serves_each_symbol(server):
    assert _get(server, "api/status")["symbol"] == "TXFL6"  # 沒給 s 就是台指期
    assert _open(server, "S:2330")["symbol"] == "2330"
    assert _get(server, "api/status?s=S:2330")["id"] == "S:2330" and len(server.opened) == 1
    assert len(_get(server, "api/bars?tf=5&s=S:2330")["bars"]) == 6
    assert _get(server, "api/search?q=2330")["items"][0]["name"] == "台積電"
    with pytest.raises(urllib.error.HTTPError) as e:
        _get(server, "api/bars?tf=5&s=S:..%2Fx")
    assert e.value.code == 400


def test_hub_evicts_idle_and_refuses_when_all_watched(server):
    hub = server.hub
    a = hub.get("S:2330")
    b = hub.get("S:0050")
    hub.join(a, "pc")
    hub.get("S:2317")  # 滿了：關掉沒人看的 0050
    assert b.source.stopped and not a.source.stopped
    hub.join(hub.get("S:2317"), "phone")
    with pytest.raises(HubFull):
        hub.get("S:2303")
    # 同一個視窗換商品：舊商品的名額立刻釋放
    q = hub._viewers["pc"][1]
    hub.leave("pc")
    assert q.get_nowait() is None
    hub.get("S:2303")
    assert a.source.stopped and hub.client_count == 1
    assert hub.default in hub.rooms()  # 台指期一直開著


def test_server_without_opener_only_serves_default():
    srv = ChartServer(Source(), port=0)
    with pytest.raises(ValueError):
        srv.hub.get("S:2330")
    srv.httpd.server_close()


def test_demo_products():
    svc = DemoService(history_days=2, inst=parse("S:2303"))
    svc.start()
    svc.stop()
    st = svc.status()
    assert st["symbol"] == "2303" and st["name"] == "聯電" and st["decimals"] == 2
    assert {(b.time.hour, b.time.minute) for b in svc.store.bars(1)} <= {(h, m) for h in range(9, 14) for m in range(60)}
    assert 20 < svc.store.last(5).close < 90
    assert TX_SCHEDULE.has_night
