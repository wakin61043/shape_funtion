"""歷史模擬交易的資料載入、存檔與本機伺服器。"""

from __future__ import annotations

import http.client
import json
from array import array
from datetime import date, datetime, timedelta

import pytest

from txchart.intraday_history import month_cache_path
from txchart.models import Bar
from txchart.sessions import TAIPEI, Session
from txreplay.data import Dataset, Loader, load_dataset, local_minute, years_before
from txreplay.saves import SaveStore
from txreplay.server import ReplayServer

FAST = {"pause": 0, "sleep": lambda s: None, "waits": ()}


class FakeGw:
    """每個月 2 日有三根日盤 K；no_fine 之前沒有 1 分 K，fail 的週期一律失敗。"""

    def __init__(self, no_fine: date = date(2000, 1, 1), fail=()):
        self.no_fine, self.fail, self.calls = no_fine, set(fail), []

    def historical_candles(self, product, contract, start, end, tf, session):
        self.calls.append((tf, start, session))
        if tf in self.fail:
            raise RuntimeError("429")
        if tf == "D":
            return [Bar(datetime(2020, 1, 2, tzinfo=TAIPEI), 1, 2, 0, 1, 5)] if start.year <= 2020 <= end.year else []
        if session is Session.NIGHT or (tf == 1 and start < self.no_fine):
            return []
        t = datetime(start.year, start.month, 2, 8, 45, tzinfo=TAIPEI)
        return [Bar(t + timedelta(minutes=i * tf), 100 + i, 110, 90, 105, 7) for i in range(3)]


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("TXCHART_HOME", str(tmp_path))
    return tmp_path


def columns(data: Dataset) -> list[list[int]]:
    flat = array("i")
    flat.frombytes(data.minutes)
    return [list(flat[i * data.count:(i + 1) * data.count]) for i in range(6)]


def test_times_are_taipei_wall_clock():
    assert local_minute(datetime(1970, 1, 2, 8, 45, tzinfo=TAIPEI)) == 1440 + 525
    assert years_before(date(2028, 2, 29), 3) == date(2025, 2, 28)


def test_load_three_years_and_reuse_cache(tmp_path):
    today, steps = date(2026, 12, 25), []
    gw = FakeGw()
    data = load_dataset(gw, today=today, directory=tmp_path, progress=lambda *a: steps.append(a), **FAST)
    assert data.info["start"] == "2023-12-25"
    t, o, h, low, c, v = columns(data)
    assert datetime(1970, 1, 1) + timedelta(minutes=t[0]) == datetime(2023, 11, 2, 8, 45)  # 多一個多月給均線
    assert t == sorted(t) and data.count == 38 * 3 and (o[1], h[1], low[1], c[1], v[1]) == (101, 110, 90, 105, 7)
    assert not data.info["coarse"] and not data.info["missing"]
    assert steps[0] == (0, 38, "2023-11") and steps[-1][:2] == (38, 38)
    assert data.info["daily"]["regular"][0] == ["2020-01-02", 1, 2, 0, 1, 5]
    again = FakeGw()
    assert load_dataset(again, today=today, directory=tmp_path, **FAST).count == data.count
    assert {c[1] for c in again.calls if c[0] == 1} == {date(2026, 12, 1)}  # 只重抓還沒結束的月份


def test_falls_back_to_five_minute_bars(tmp_path):
    data = load_dataset(FakeGw(no_fine=date(2024, 3, 1)), today=date(2026, 12, 25), directory=tmp_path, **FAST)
    assert data.info["coarse"] == ["2023-11", "2023-12", "2024-01", "2024-02"]
    t = columns(data)[0]
    assert t[1] - t[0] == 5 and t[-1] - t[-2] == 1


def test_download_failure_uses_cache_and_stops_retrying(tmp_path):
    today = date(2026, 12, 25)
    load_dataset(FakeGw(), years=1, today=today, directory=tmp_path, **FAST)
    month_cache_path(tmp_path, 1, date(2026, 3, 1)).unlink()
    gw = FakeGw(fail=(1, 5, "D"))
    data = load_dataset(gw, years=1, today=today, directory=tmp_path, **FAST)
    assert data.info["missing"] == ["2026-03", "2026-12"] and data.count
    assert len([c for c in gw.calls if c[0] in (1, 5)]) == 2  # 每個週期失敗一次就不再硬抓


def test_bundled_data_round_trip(tmp_path):
    t = datetime(2026, 12, 1, 8, 45, tzinfo=TAIPEI)
    data = Dataset([Bar(t + timedelta(minutes=i), 10, 10 + i, 10, 10, 13) for i in range(5)], date(2026, 12, 1), missing=["2026-11"])
    data.save(tmp_path / "x" / "data.xz")
    back = Dataset.load(tmp_path / "x" / "data.xz")
    assert (back.count, back.info, back.minutes) == (5, data.info, data.minutes)


def test_bundled_version_needs_no_key(tmp_path, monkeypatch):
    from txreplay import cli

    path = tmp_path / "data.xz"
    Dataset([Bar(datetime(2026, 12, 1, 8, 45, tzinfo=TAIPEI), 1, 2, 0, 1, 3)], date(2026, 12, 1)).save(path)
    made = {}

    class Stop(Exception):
        pass

    def server(loader, saves, port):
        loader.run()
        made.update(status=loader.status(), saves=saves.path)
        raise Stop

    monkeypatch.setattr(cli, "BUNDLE", path)
    monkeypatch.setattr(cli, "_gateway", lambda demo: pytest.fail("內建資料版不該需要金鑰"))
    monkeypatch.setattr(cli, "ReplayServer", server)
    with pytest.raises(Stop):
        cli.main(["--no-window"])
    assert made["status"]["state"] == "ready"
    assert made["saves"] is not None  # 模擬紀錄照樣存檔


def test_loader_reports_errors():
    loader = Loader(lambda progress: Dataset([], date(2026, 1, 1)))
    loader.run()
    assert loader.status()["state"] == "error" and loader.dataset is None


@pytest.mark.parametrize("on_disk", [True, False])
def test_saves(tmp_path, on_disk):
    store = SaveStore(tmp_path / "replay" if on_disk else None)
    store.save_prefs({"tf": 5})
    store.put("a1", {"summary": {"name": "甲", "saved": "1"}, "state": {}})
    store.put("b2", {"summary": {"name": "乙", "saved": "2"}})
    assert store.prefs() == {"tf": 5}
    assert [s["id"] for s in store.list()] == ["b2", "a1"]  # 新的在前，偏好檔不算
    store.delete("b2")
    assert store.get("b2") is None and store.get("a1")["summary"]["name"] == "甲"
    for bad in ("../x", "_prefs", "", "A"):
        assert store.get(bad) is None
        with pytest.raises(ValueError):
            store.put(bad, {})


@pytest.fixture
def server(tmp_path):
    t = datetime(2026, 12, 1, 8, 45, tzinfo=TAIPEI)
    loader = Loader(lambda progress: Dataset([Bar(t, 1, 2, 0, 1, 3)], date(2026, 12, 1)))
    srv = ReplayServer(loader, SaveStore(tmp_path / "replay"), port=0)
    srv.start()
    yield srv
    srv.stop()


def call(srv, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.httpd.server_address[1], timeout=5)
    conn.request(method, path, body, headers or {})
    res = conn.getresponse()
    data = res.read()
    conn.close()
    return res.status, data


def test_server(server):
    assert call(server, "GET", "/api/minutes")[0] == 409  # 還在載入
    for path in ("/", "/core.js", "/style.css", "/shared/theme.css", "/shared/trend-calc.js", "/shared/draw.js", "/shared/draw.css", "/shared/lightweight-charts.js"):
        assert call(server, "GET", path)[0] == 200, path
    assert json.loads(call(server, "GET", "/healthz")[1]) == {"app": "txreplay"}
    js = {"Content-Type": "application/json"}
    assert call(server, "POST", "/api/sessions/abc", json.dumps({"summary": {"name": "x"}}), js)[0] == 200
    assert json.loads(call(server, "GET", "/api/sessions")[1]) == [{"name": "x", "id": "abc"}]
    assert call(server, "POST", "/api/sessions/abc/delete", "{}", js)[0] == 200
    assert call(server, "GET", "/api/sessions/abc")[0] == 404
    # 其他網站不能讀寫：表單送出、改網域指到本機都擋下
    assert call(server, "POST", "/api/prefs", "{}", {"Content-Type": "text/plain"})[0] == 415
    assert call(server, "GET", "/api/sessions", headers={"Host": "evil.example:80"})[0] == 403
    assert call(server, "GET", "/../data.py")[0] == 404


def test_many_connections_can_wait(server):
    """剛啟動時主程式忙著讀資料，Windows 會拒絕排不進去的連線，網頁就停在「連線中」。"""
    assert server.httpd.request_queue_size >= 64


def test_page_references_exist():
    from html.parser import HTMLParser

    from txreplay.server import SHARED, SHARED_DIR, WEB_DIR

    refs = []

    class P(HTMLParser):
        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            refs.extend(v for v in (a.get("src"), a.get("href") if tag == "link" else None) if v)

    P().feed((WEB_DIR / "index.html").read_text(encoding="utf-8"))
    for ref in refs:
        file = SHARED_DIR / SHARED[ref] if ref in SHARED else WEB_DIR / ref
        assert file.is_file(), ref
