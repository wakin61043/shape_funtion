"""網頁版：密碼登入、公開檔案、設定補回、serve 指令的安全檢查。"""

import json
import urllib.error
import urllib.parse
import urllib.request

import pytest

from txchart.app import auth as auth_mod
from txchart.app.server import ChartServer
from txchart.settings import SettingsStore
from tests.test_server import Source


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


opener = urllib.request.build_opener(NoRedirect)


REMOTE = {"X-Forwarded-For": "203.0.113.5"}  # 模擬經由通道／代理轉送進來的手機連線


def call(url, data=None, cookie=None, headers=None):
    req = urllib.request.Request(url, data=data, headers={**REMOTE, **(headers or {})})
    if cookie:
        req.add_header("Cookie", cookie)
    try:
        with opener.open(req) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(auth_mod, "FAIL_DELAY", 0)
    s = ChartServer(Source(), port=0, settings=SettingsStore(tmp_path / "s.json"), password="correct-horse")
    s.start()
    yield s
    s.stop()


def login(server, password):
    body = urllib.parse.urlencode({"password": password}).encode()
    return call(server.url + "login", body, headers={"Content-Type": "application/x-www-form-urlencoded"})


def test_requires_login(server):
    assert call(server.url + "api/bars?tf=5")[0] == 401
    status, headers, _ = call(server.url)
    assert status == 303 and headers["Location"] == "/login"
    assert call(server.url + "api/stream")[0] == 401
    # 加到主畫面需要的檔案與健康檢查不需登入
    for path in ("login", "healthz", "manifest.webmanifest", "sw.js", "icons/icon-192.png"):
        assert call(server.url + path)[0] == 200, path


def test_wrong_password_rejected(server):
    status, headers, body = login(server, "nope")
    assert status == 401 and "Set-Cookie" not in headers and "密碼錯誤" in body.decode()


def test_login_sets_cookie_and_grants_access(server):
    status, headers, _ = login(server, "correct-horse")
    assert status == 303
    cookie = headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "correct-horse" not in cookie
    pair = cookie.split(";")[0]
    status, _, body = call(server.url + "api/bars?tf=5", cookie=pair)
    assert status == 200 and len(json.loads(body)["bars"]) == 6
    assert call(server.url, cookie=pair)[0] == 200
    assert call(server.url + "api/bars?tf=5", cookie="txchart_auth=forged")[0] == 401


def test_direct_local_window_needs_no_login(server):
    req = urllib.request.Request(server.url + "api/bars?tf=5")  # 本機直接連線，沒有轉送標頭
    with urllib.request.urlopen(req) as r:
        assert r.status == 200
    # 經由 Cloudflare Tunnel 轉送（同樣來自 127.0.0.1，但帶 Cf-Connecting-Ip）仍要登入
    req = urllib.request.Request(server.url + "api/bars?tf=5", headers={"Cf-Connecting-Ip": "198.51.100.7"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 401


def test_secure_cookie_behind_https_proxy(server):
    body = urllib.parse.urlencode({"password": "correct-horse"}).encode()
    _, headers, _ = call(server.url + "login", body, headers={"X-Forwarded-Proto": "https"})
    assert "Secure" in headers["Set-Cookie"]


def test_no_password_desktop_mode_is_local_only(tmp_path):
    """雙擊 exe 的桌面模式沒有密碼：本機可看，經通道轉送進來的一律 403（連登入頁、圖示都不給）。"""
    s = ChartServer(Source(), port=0, settings=SettingsStore(tmp_path / "s.json"))
    s.start()
    try:
        with urllib.request.urlopen(s.url + "api/bars?tf=5") as r:
            assert r.status == 200
        for path in ("", "api/bars?tf=5", "api/stream", "login", "icons/icon-192.png", "index.html"):
            assert call(s.url + path)[0] == 403, path
            assert call(s.url + path, headers={"Cf-Connecting-Ip": "198.51.100.7"})[0] == 403, path
        assert call(s.url + "login", b"password=x")[0] == 403
    finally:
        s.stop()


def test_settings_fresh_flag(tmp_path):
    store = SettingsStore(tmp_path / "s.json")
    assert store.fresh
    store.update({"tf": 60})
    assert not store.fresh
    assert not SettingsStore(tmp_path / "s.json").fresh


def test_serve_refuses_without_password(monkeypatch, capsys):
    from txchart.cli import main

    monkeypatch.delenv("TXCHART_PASSWORD", raising=False)
    assert main(["serve", "--demo", "--port", "0"]) == 2
    # 只綁本機也一樣：通道會把它公開出去
    assert main(["serve", "--demo", "--port", "0", "--host", "127.0.0.1"]) == 2
    monkeypatch.setenv("TXCHART_PASSWORD", "short")
    assert main(["serve", "--demo", "--port", "0"]) == 2
    assert "TXCHART_PASSWORD" in capsys.readouterr().err


def test_save_env_keeps_other_values(tmp_path, monkeypatch):
    from txchart.config import save_env

    monkeypatch.setenv("TXCHART_HOME", str(tmp_path))
    monkeypatch.setenv("FUGLE_API_KEY", "")  # save_env 會寫進環境變數，讓 monkeypatch 測完還原
    monkeypatch.setenv("TXCHART_PASSWORD", "")
    save_env("FUGLE_API_KEY", "k1")
    save_env("TXCHART_PASSWORD", "p1-long-enough")
    save_env("FUGLE_API_KEY", "k2")
    text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert text.splitlines() == ["TXCHART_PASSWORD=p1-long-enough", "FUGLE_API_KEY=k2"]
