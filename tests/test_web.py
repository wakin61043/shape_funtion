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


def call(url, data=None, cookie=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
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


def test_secure_cookie_behind_https_proxy(server):
    body = urllib.parse.urlencode({"password": "correct-horse"}).encode()
    _, headers, _ = call(server.url + "login", body, headers={"X-Forwarded-Proto": "https"})
    assert "Secure" in headers["Set-Cookie"]


def test_no_password_means_open_like_desktop(tmp_path):
    s = ChartServer(Source(), port=0, settings=SettingsStore(tmp_path / "s.json"))
    s.start()
    try:
        assert call(s.url + "api/bars?tf=5")[0] == 200
        assert call(s.url + "login")[0] == 303
    finally:
        s.stop()


def test_settings_fresh_flag(tmp_path):
    store = SettingsStore(tmp_path / "s.json")
    assert store.fresh
    store.update({"tf": 60})
    assert not store.fresh
    assert not SettingsStore(tmp_path / "s.json").fresh


def test_serve_refuses_public_without_password(monkeypatch, capsys):
    from txchart.cli import main

    monkeypatch.delenv("TXCHART_PASSWORD", raising=False)
    assert main(["serve", "--demo", "--port", "0"]) == 2
    monkeypatch.setenv("TXCHART_PASSWORD", "short")
    assert main(["serve", "--demo", "--port", "0"]) == 2
    assert "TXCHART_PASSWORD" in capsys.readouterr().err
