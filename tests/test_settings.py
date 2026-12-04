import json
import urllib.error
import urllib.request

from txchart.analysis import MODULES, Param
from txchart.app.server import ChartServer
from txchart.settings import SettingsStore, normalize
from txchart.store import CandleStore
from tests.conftest import minute_bars


def test_param_coerce_clamps_and_types():
    p = Param("n", "n", "int", 5, 2, 20)
    assert p.coerce("7") == 7 and p.coerce(99) == 20 and p.coerce(0) == 2 and p.coerce("x") == 5
    assert p.coerce(3.6) == 4
    f = Param("f", "f", "float", 0.6, 0.1, 3.0)
    assert f.coerce("1.25") == 1.25 and f.coerce(-1) == 0.1
    b = Param("b", "b", "bool", False)
    assert b.coerce("true") is True and b.coerce(0) is False


def test_normalize_fills_defaults_and_drops_unknown():
    s = normalize({"tf": 3, "enabled": ["pattern", "nope", "ob"], "params": {"ob": {"swing": "8", "junk": 1}}})
    assert s["tf"] == 5
    assert s["enabled"] == ["ob", "pattern"]  # 固定順序
    assert s["params"]["ob"] == {**MODULES["ob"].defaults, "swing": 8}
    assert set(s["params"]) == set(MODULES)
    assert normalize("garbage")["enabled"] == ["ob", "sr"]


def test_store_persists_and_survives_corrupt_file(tmp_path):
    path = tmp_path / "settings.json"
    st = SettingsStore(path)
    st.update({"tf": 60, "enabled": ["fib"], "params": {"fib": {"lookback": 300}}})
    again = SettingsStore(path).get()
    assert again["tf"] == 60 and again["enabled"] == ["fib"] and again["params"]["fib"]["lookback"] == 300
    # 部分更新不影響其他參數
    st.update({"params": {"fib": {"extensions": True}}})
    assert SettingsStore(path).get()["params"]["fib"] == {"lookback": 300, "extensions": True}
    st.reset_module("fib")
    assert SettingsStore(path).get()["params"]["fib"] == MODULES["fib"].defaults
    path.write_text("{壞掉", encoding="utf-8")
    assert SettingsStore(path).get()["tf"] == 5


class Source:
    def __init__(self):
        self.store = CandleStore()
        self.store.load_minutes(minute_bars("2026-12-03 08:45", 120))

    def status(self):
        return {"symbol": "TXFL6", "state": "live", "session": "day"}


def _post(url, data, ctype="application/json"):
    req = urllib.request.Request(url, data=json.dumps(data).encode(), headers={"Content-Type": ctype}, method="POST")
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def test_settings_api_and_overlays_follow_settings(tmp_path):
    server = ChartServer(Source(), port=0, settings=SettingsStore(tmp_path / "s.json"))
    server.start()
    try:
        u = server.url
        mods = json.load(urllib.request.urlopen(u + "api/modules"))
        assert [m["key"] for m in mods] == list(MODULES) and mods[0]["params"][0]["key"] == "swing"
        s = _post(u + "api/settings", {"enabled": ["fib"]})
        assert s["enabled"] == ["fib"]
        ov = json.load(urllib.request.urlopen(u + "api/overlays?tf=1"))["overlays"]
        assert list(ov) == ["fib"]
        s = _post(u + "api/settings", {"params": {"fib": {"extensions": True}}})
        ov = json.load(urllib.request.urlopen(u + "api/overlays?tf=1"))["overlays"]
        assert any("1.618" in x.get("label", "") for x in ov["fib"])  # 設定改了，快取失效
        s = _post(u + "api/settings/reset", {"module": "fib"})
        assert s["params"]["fib"]["extensions"] is False
        # 非 JSON 的 POST 一律拒絕（防止其他網頁跨站改設定）
        try:
            _post(u + "api/settings", {"tf": 60}, ctype="text/plain")
            raise AssertionError("應該被拒絕")
        except urllib.error.HTTPError as e:
            assert e.code == 415
    finally:
        server.stop()
