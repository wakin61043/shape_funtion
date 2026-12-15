"""近兩年歷史分K：分月下載與快取、由 5 分 K 合成各週期、與 1 分 K 接起來、分批載入。"""

import json
import urllib.request
from datetime import date, timedelta

from conftest import minute_bars, tp

from txchart.aggregate import resample
from txchart.app.server import ChartServer, TAIPEI_OFFSET
from txchart.intraday_history import load_bars, load_intraday_history, month_cache_path
from txchart.models import Bar
from txchart.sessions import Session, bucket_start
from txchart.store import CandleStore


def five_minute_day(d: date, base: float = 20000.0) -> list[Bar]:
    """某天日盤的 5 分 K（08:45～13:40，60 根）。"""
    t0 = tp(f"{d.isoformat()} 08:45")
    return [Bar(t0 + timedelta(minutes=5 * i), base + i, base + i + 3, base + i - 2, base + i + 1, 10) for i in range(60)]


class FakeGw:
    def __init__(self, fail_months=()):
        self.calls = []
        self.fail_months = set(fail_months)

    def historical_candles(self, product, contract_month, start, end, timeframe, session):
        self.calls.append((product, contract_month, start, end, timeframe, session))
        if (start.year, start.month) in self.fail_months:
            raise RuntimeError("429 查詢太頻繁")
        if session is Session.NIGHT:
            return []
        out = []
        d = start
        while d <= end:
            if d.weekday() < 5:
                out += five_minute_day(d)
            d += timedelta(days=1)
        return out


def no_sleep(_):
    pass


def test_downloads_by_month_and_caches_finished_months(tmp_path):
    gw = FakeGw()
    today = date(2026, 12, 15)
    bars = load_bars(gw, date(2026, 9, 1), today, 5, tmp_path, today=today, pause=0, sleep=no_sleep)
    assert {c[1] for c in gw.calls} == {"1!"} and {c[4] for c in gw.calls} == {5}
    assert all(c[2].day == 1 and (c[3] - c[2]).days < 31 for c in gw.calls)  # 每次一個月，遠小於一年上限
    assert len(gw.calls) == 4 * 2  # 9～12 月 × 日夜盤
    assert month_cache_path(tmp_path, 5, date(2026, 11, 1)).exists()
    assert not month_cache_path(tmp_path, 5, date(2026, 12, 1)).exists()  # 本月還沒定案
    times = [b.time for b in bars]
    assert times == sorted(times) and len(times) == len(set(times))

    gw2 = FakeGw()
    again = load_bars(gw2, date(2026, 9, 1), today, 5, tmp_path, today=today, pause=0, sleep=no_sleep)
    assert [c[2] for c in gw2.calls] == [date(2026, 12, 1)] * 2  # 只重抓本月
    assert [b.time for b in again] == times


def test_failed_month_is_skipped_and_retried_next_time(tmp_path):
    today = date(2026, 12, 15)
    gw = FakeGw(fail_months={(2026, 10)})
    bars = load_bars(gw, date(2026, 9, 1), date(2026, 11, 30), 5, tmp_path, today=today, pause=0, sleep=no_sleep)
    assert {b.time.month for b in bars} == {9}
    assert not month_cache_path(tmp_path, 5, date(2026, 10, 1)).exists()
    gw2 = FakeGw()
    bars2 = load_bars(gw2, date(2026, 9, 1), date(2026, 11, 30), 5, tmp_path, today=today, pause=0, sleep=no_sleep)
    assert {c[2] for c in gw2.calls} == {date(2026, 10, 1), date(2026, 11, 1)}  # 9 月已快取，只補沒抓到的
    assert {b.time.month for b in bars2} == {9, 10, 11}


def test_stops_downloading_after_a_month_fails(tmp_path):
    """某個月重試後仍失敗（例如權限不足），後面的月份不再硬抓，避免一直等待重試。"""
    today = date(2026, 12, 15)
    load_bars(FakeGw(), date(2026, 11, 1), date(2026, 11, 30), 5, tmp_path, today=today, pause=0, sleep=no_sleep)
    gw = FakeGw(fail_months={(2026, 8), (2026, 9), (2026, 10)})
    bars = load_bars(gw, date(2026, 8, 1), date(2026, 11, 30), 5, tmp_path, today=today, pause=0, sleep=no_sleep)
    assert {c[2] for c in gw.calls} == {date(2026, 8, 1)}
    assert bars and all(b.time.month == 11 for b in bars)  # 已快取的月份照常回傳


def test_retries_rate_limit_before_giving_up(tmp_path):
    class Flaky(FakeGw):
        def __init__(self):
            super().__init__()
            self.left = 2

        def historical_candles(self, *a):
            if self.left:
                self.left -= 1
                raise RuntimeError("429")
            return super().historical_candles(*a)

    waits = []
    bars = load_bars(Flaky(), date(2026, 11, 2), date(2026, 11, 2), 5, tmp_path, today=date(2026, 12, 15),
                     pause=0, sleep=waits.append)
    assert len(bars) == 60 and waits[:2] == [5, 15]


def test_intraday_history_default_two_years(tmp_path):
    gw = FakeGw()
    bars = load_intraday_history(gw, today=date(2026, 12, 15), directory=tmp_path, pause=0, sleep=no_sleep)
    assert bars[0].time.date() >= date(2024, 12, 14) and bars[0].time.date() <= date(2024, 12, 20)
    assert len({(c[2].year, c[2].month) for c in gw.calls}) == 25


def test_store_joins_history_and_minutes():
    store = CandleStore()
    hist = []
    for d in (date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)):
        hist += five_minute_day(d)
    store.load_minutes(minute_bars("2026-12-03 08:45", 300, base=30000))  # 12/3 日盤整盤
    reset = []
    store.subscribe_partial_reset(reset.append)
    store.set_intraday_history(hist)
    assert reset == [(5, 10, 15, 30, 60, 240)]
    for tf in (5, 10, 15, 30, 60, 240):
        series = store.bars(tf)
        times = [b.time for b in series]
        assert times == sorted(set(times))
        assert all(bucket_start(t, tf) == t for t in times)
        # 12/1、12/2 用歷史，12/3 用 1 分 K（價位 30000 起）
        assert series[0].time == tp("2026-12-01 08:45")
        old = [b for b in series if b.time < tp("2026-12-03 00:00")]
        new = [b for b in series if b.time >= tp("2026-12-03 00:00")]
        assert old == resample(hist[:120], tf) and all(b.open >= 30000 for b in new)
    assert [b.time.strftime("%H:%M") for b in store.bars(240) if b.time.day == 2] == ["08:45", "12:45"]
    # 1 分 K 不受歷史影響
    assert store.bars(1)[0].time == tp("2026-12-03 08:45")


def test_store_prefers_history_for_partial_first_session():
    store = CandleStore()
    store.set_intraday_history(five_minute_day(date(2026, 12, 3)))
    store.load_minutes(minute_bars("2026-12-03 10:00", 30, base=30000))  # 1 分 K 從盤中開始
    series = store.bars(60)
    assert series[0].time == tp("2026-12-03 08:45")
    assert len(series) == 5 and all(b.open < 30000 for b in series)


def test_store_page_and_tail():
    store = CandleStore()
    store.load_minutes(minute_bars("2026-12-03 08:45", 300))
    page, more = store.page(5, 10)
    assert len(page) == 10 and more and page[-1].time == tp("2026-12-03 13:40")
    older, more2 = store.page(5, 100, before=page[0].time)
    assert len(older) == 50 and not more2 and older[-1].time < page[0].time
    assert [b.time for b in store.tail(5, 2, until=tp("2026-12-03 09:00"))] == [tp("2026-12-03 08:55"), tp("2026-12-03 09:00")]


def test_upsert_stays_fast_with_long_history():
    """兩年的 5 分 K 也不能讓回補每根 1 分 K 變慢（以前每次都把整串時間複製一遍）。"""
    import time

    store = CandleStore()
    hist = []
    d = date(2025, 1, 1)
    while len(hist) < 60_000:
        if d.weekday() < 5:
            hist += five_minute_day(d)
        d += timedelta(days=1)
    store.set_intraday_history(hist)
    store.load_minutes(minute_bars("2026-12-03 08:45", 300))
    t0 = time.perf_counter()
    for b in minute_bars("2026-12-03 08:45", 300):
        store.upsert_minute(b)
    assert time.perf_counter() - t0 < 2.0


class Source:
    def __init__(self, store):
        self.store = store

    def status(self):
        return {"symbol": "FITXN*1", "state": "live", "session": "day"}


def test_api_bars_paging(tmp_path):
    from txchart.settings import SettingsStore

    store = CandleStore()
    store.load_minutes(minute_bars("2026-12-03 08:45", 300))
    server = ChartServer(Source(store), port=0, settings=SettingsStore(tmp_path / "s.json"))
    server.start()
    try:
        get = lambda q: json.load(urllib.request.urlopen(server.url + "api/bars?" + q, timeout=5))  # noqa: E731
        everything = get("tf=5")
        assert len(everything["bars"]) == 60 and everything["more"] is False
        last = get("tf=5&limit=20")
        assert last["bars"] == everything["bars"][-20:] and last["more"] is True
        before = get(f"tf=5&limit=20&before={last['bars'][0]['time']}")
        assert before["bars"] == everything["bars"][-40:-20]
        assert get("tf=240&limit=5")["bars"][0]["time"] == int(tp("2026-12-03 08:45").timestamp()) + TAIPEI_OFFSET
        assert len(get("tf=30")["bars"]) == 10
    finally:
        server.stop()


def test_overlays_use_only_recent_bars(tmp_path):
    """圖層只看最近 ANALYSIS_BARS 根已完成的 K，拖回過去時以畫面右緣為準。"""
    from txchart.app.server import OverlayCache
    from txchart.settings import SettingsStore

    store = CandleStore()
    store.load_minutes(minute_bars("2026-12-03 08:45", 300))
    cache = OverlayCache(store, SettingsStore(tmp_path / "s.json"))
    live = cache.get(5)
    until = int(tp("2026-12-03 10:00").timestamp()) + TAIPEI_OFFSET
    past = cache.get(5, until)
    assert isinstance(live, dict) and isinstance(past, dict)
    assert len(cache._cache) == 2

