"""視窗在背景、網路斷線時，程式要繼續連著並自動恢復。"""

import threading
import time
from types import SimpleNamespace

import pytest

import txchart.app.launch as launch
import txchart.live as live
import txchart.service as service
from txchart.app.server import ChartServer
from txchart.service import MarketDataService, with_timeout

from test_server import Source


class StuckClient:
    """跟富果套件一樣：connect() 用迴圈等登入結果，連線沒建立就一直等。"""

    def __init__(self, drop=True):
        self.auth_status, self.error, self.drop = 0, None, drop

    def on(self, event, fn):
        if event == "disconnect":
            self.on_disconnect = fn

    def connect(self):
        if self.drop:
            self.on_disconnect(None, None)
        while self.auth_status not in (2, 3):
            time.sleep(0.005)
        if self.error is not None:
            raise self.error


def test_connect_gives_up_when_connection_never_opens():
    with pytest.raises(ConnectionError, match="沒有建立"):
        live.connect_client(StuckClient(), threading.Event(), timeout=30)
    with pytest.raises(ConnectionError, match="逾時"):
        live.connect_client(StuckClient(drop=False), threading.Event(), timeout=0.1)


def test_connect_returns_after_login_and_passes_on_login_error():
    ok = StuckClient(drop=False)
    ok.auth_status = 2
    live.connect_client(ok, threading.Event())
    bad = StuckClient(drop=False)
    bad.auth_status, bad.error = 3, Exception("Invalid authentication credentials")
    with pytest.raises(Exception, match="Invalid"):
        live.connect_client(bad, threading.Event())


def test_feed_keeps_retrying_while_network_is_down(monkeypatch):
    """用真的富果套件連一個沒人聽的埠號：以前第一次失敗就永遠卡住。"""
    import fugle_marketdata
    from fugle_marketdata.websocket.futopt.client import WebSocketFutOptClient

    attempts = []

    def factory(api_key):
        attempts.append(time.monotonic())
        return SimpleNamespace(futopt=WebSocketFutOptClient(api_key=api_key, url="ws://127.0.0.1:9/"))

    monkeypatch.setattr(fugle_marketdata, "WebSocketClient", factory)
    feed = live.LiveFeed("k", "TXFL6", lambda t: None, max_backoff=0.1)
    feed.start()
    deadline = time.monotonic() + 15
    while len(attempts) < 3 and time.monotonic() < deadline:
        time.sleep(0.05)
    feed.stop()
    feed._thread.join(10)
    assert len(attempts) >= 3 and not feed._thread.is_alive() and not feed.connected


def test_with_timeout():
    assert with_timeout(lambda: 7) == 7
    with pytest.raises(ZeroDivisionError):
        with_timeout(lambda: 1 / 0)
    with pytest.raises(Exception):
        with_timeout(lambda: time.sleep(1), seconds=0.02)


def test_reconnect_backfill_retries(monkeypatch):
    monkeypatch.setattr(service, "FETCH_RETRY_SECONDS", (0.0, 0.0))
    svc = MarketDataService("k", gateway=object())
    svc.contract, svc._backfilled = SimpleNamespace(symbol="TXFL6"), True
    calls, done = [], []

    def fetch(contract):
        calls.append(contract)
        if len(calls) < 3:
            raise OSError("網路剛恢復")
        return ["bar"]

    monkeypatch.setattr(svc, "_fetch_today", fetch)
    monkeypatch.setattr(svc, "_finish_backfill", lambda minutes, replace_all: done.append(minutes))
    svc._on_connected()
    assert len(calls) == 3 and done == [["bar"]]


@pytest.fixture
def hub():
    srv = ChartServer(Source(), port=0)
    yield srv.hub
    srv.httpd.server_close()


def test_dropped_window_keeps_program_running(hub):
    """視窗在背景被凍結、卸載：連線斷了但沒有關閉通知，程式不能結束。"""
    assert not hub.all_closed(0)  # 還沒開過視窗
    q = hub.join(hub.default, "w1", local=True)
    hub.drop(hub.default, q)
    assert hub.client_count == 0 and not hub.all_closed(-1)
    hub.join(hub.default, "w2", local=True, previous="w1")  # 回來時重新載入，代號換了
    hub.bye("w2")
    assert hub.all_closed(-1) and not hub.all_closed(10)


def test_chrome_exit_or_phone_does_not_keep_program_alive(hub):
    hub.drop(hub.default, hub.join(hub.default, "w1", local=True))
    hub.forget_windows()  # Chrome 整個結束，來不及通知
    assert hub.all_closed(-1)
    q = hub.join(hub.default, "phone")  # 手機看著時不結束，斷線後就算離開
    assert not hub.all_closed(-1)
    hub.drop(hub.default, q)
    assert hub.all_closed(-1)


def test_open_window_flags_only_when_asked(monkeypatch, tmp_path):
    """歷史模擬交易共用 open_window，沒有要求時啟動方式不變。"""
    exe = tmp_path / "chrome"
    exe.touch()
    seen = []
    monkeypatch.setattr(launch, "_candidates", lambda: [str(exe)])
    monkeypatch.setattr(launch.subprocess, "Popen", lambda cmd, **k: seen.append(cmd) or "proc")
    launch.open_window("http://x/", tmp_path / "p")
    assert launch.open_window("http://x/", tmp_path / "p", launch.KEEP_ACTIVE_FLAGS) == "proc"
    assert len(seen[0]) == 4 and seen[1] == seen[0] + list(launch.KEEP_ACTIVE_FLAGS)
