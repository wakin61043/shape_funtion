import json
import urllib.error
import urllib.request
from datetime import datetime

import pytest

from txchart.app.server import ChartServer
from txchart.discipline import (
    DisciplineStore,
    levels,
    normalize_cfg,
    round_trip,
    third_wednesday,
    tick,
    DEFAULT_CFG,
)
from txchart.sessions import TAIPEI
from txchart.store import CandleStore
from tests.conftest import minute_bars

ALL_CHECKS = {"rule": True, "broker": True, "revenge": True, "room": True, "short": True}


def at(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=TAIPEI)


class Clock:
    def __init__(self, s: str):
        self.now = at(s)

    def __call__(self):
        return self.now

    def set(self, s: str):
        self.now = at(s)


@pytest.fixture
def ds(tmp_path):
    clock = Clock("2026-12-15 09:30")  # 週二，非結算日
    st = DisciplineStore(tmp_path / "d.json", clock=clock)
    st.clock_ctl = clock
    return st


def ready(st, equity=2_000_000, regime="trend", discount=0.28):
    st.update_cfg({"discount": discount})
    st.save_day({"equity": equity, "regime": regime})


def go(st, entry="30", side="long", mode="real", **kw):
    req = {"side": side, "mode": mode, "entry": entry, "signal": "09:25 收在開盤區間高點上", "checks": ALL_CHECKS}
    req.update(kw)
    return req


def trade(st, entry, exit_, lots, t_in, t_out, side="long", **kw):
    st.clock_ctl.set(t_in)
    st.enter({**go(st, str(entry), side), "fill": str(entry), "lots": lots, **kw})
    st.clock_ctl.set(t_out)
    return st.exit({"price": str(exit_), "reason": "STOP"})


# ---- 成本與價位 ---------------------------------------------------------------
def test_tick_and_levels():
    assert tick(4999) == 1 and tick(5000) == 5
    cfg = normalize_cfg({})
    assert levels("long", 3000, cfg) == (2970, 3060)
    assert levels("short", 3000, cfg) == (3030, 2940)
    # 50 元以上跳動單位 0.05，停損往下、停利往上對齊
    assert levels("long", 5123, cfg) == (5070, 5230)
    # 對齊後停損不會比 1% 更近
    assert levels("long", 3001, cfg)[0] == 2970


def test_round_trip_costs():
    cfg = normalize_cfg({"discount": 0.28})
    r = round_trip("long", 3000, 3060, 10, cfg)
    # 買 300,000 手續費 119；賣 306,000 手續費 122、證交稅 306
    assert r == {"gross": 6000, "cost": 119 + 122 + 306, "net": 6000 - 547}
    # 先賣後買：稅在賣出（進場）那邊
    s = round_trip("short", 3060, 3000, 10, cfg)
    assert s["gross"] == 6000 and s["cost"] == 547
    # 最低手續費 20 元
    assert round_trip("long", 1000, 1000, 1, normalize_cfg({"discount": 0.1}))["cost"] == 20 + 20 + 10


def test_cfg_normalize_rejects_bad_values():
    c = normalize_cfg({"risk_pct": "abc", "discount": 3, "no_new": "25:00", "max_trades": 2.6, "cap_lock": "yes"})
    assert c["risk_pct"] == 0.5 and c["discount"] is None and c["no_new"] == "13:15"
    assert c["max_trades"] == 3 and c["cap_lock"] is True
    assert normalize_cfg("garbage") == DEFAULT_CFG


def test_third_wednesday():
    assert str(third_wednesday(at("2026-12-01 00:00").date())) == "2026-12-16"
    assert str(third_wednesday(at("2027-01-20 00:00").date())) == "2027-01-20"


# ---- 張數（與獨立網頁版逐位比對的數字） ------------------------------------------
def test_sizing_matches_reference(ds):
    ready(ds)
    p = ds.gate(go(ds))["plan"]
    assert p["lots"] == 26 and p["loss"] == 9710 and p["tp_net"] == 14177
    assert p["settle_cash"] == 781372 and p["be_ticks"] == 8 and p["budget"] == 10000
    assert p["loss"] <= p["budget"] < ds.calc("long", 3000, ds.context())["loss"] + 400  # 再多 1 張就超過


def test_cap_lock_ignores_profit_above_capital(ds):
    ready(ds, equity=3_000_000)
    assert ds.context()["limits"]["trade"] == 10_000  # 仍以 200 萬計
    ds.update_cfg({"cap_lock": False})
    assert ds.context()["limits"]["trade"] == 15_000


def test_regime_and_cash_caps(ds):
    ready(ds, regime="range")
    assert ds.gate(go(ds))["plan"]["budget"] == 5000
    ready(ds, regime="unclear")
    g = ds.gate(go(ds))
    assert not g["go"] and g["plan"]["lots"] == 0
    ready(ds)
    ds.update_cfg({"cash": 300_000})
    p = ds.gate(go(ds))["plan"]
    assert p["lots"] == 9 and "交割現金" in p["caps"]


# ---- 閘門 ---------------------------------------------------------------------
def test_gate_requires_everything(ds):
    g = ds.gate(go(ds))
    assert not g["go"]
    bad = {c["key"] for c in g["checks"] if not c["ok"]}
    assert {"fee", "pre", "regime", "lots"} <= bad
    ready(ds)
    assert ds.gate(go(ds))["go"]
    assert not ds.gate(go(ds, checks={"rule": True}))["go"]  # 自我確認沒勾完
    assert not ds.gate(go(ds, signal="短"))["go"]
    short = ds.gate(go(ds, side="short", checks={**ALL_CHECKS, "short": False}))
    assert not short["go"] and "short" in [m["key"] for m in short["manual"]]
    ds.clock_ctl.set("2026-12-15 09:03")  # 第一根 5 分K 還沒收完
    assert not ds.gate(go(ds))["go"]
    ds.clock_ctl.set("2026-12-15 13:15")
    assert not ds.gate(go(ds))["go"]


def test_settlement_day_moves_cutoff(ds):
    ds.clock_ctl.set("2026-12-16 13:05")
    ready(ds)
    assert ds.context()["no_new"] == "13:00"
    assert not ds.gate(go(ds))["go"]


def test_enter_is_enforced_server_side(ds):
    ready(ds)
    with pytest.raises(ValueError, match="閘門未通過"):
        ds.enter({**go(ds, checks={}), "fill": "30", "lots": 5})
    with pytest.raises(ValueError, match="最多 26 張"):
        ds.enter({**go(ds), "fill": "30", "lots": 30})
    s = ds.enter({**go(ds), "fill": "30", "lots": 5})
    t = s["ctx"]["open"]
    assert t["stop"] == 2970 and t["tp"] == 3060 and t["viol"] == [] and t["risk"] > 0
    with pytest.raises(ValueError, match="已經有持倉"):
        ds.enter({**go(ds), "fill": "30", "lots": 1})


def test_violation_entry_is_recorded(ds):
    ready(ds)
    s = ds.enter({**go(ds, checks={}), "fill": "30", "lots": 40, "violation": True})
    assert s["ctx"]["open"]["viol"] == ["未經閘門", "超過可做張數"]


# ---- 出場與熔斷 ---------------------------------------------------------------
def test_exit_flags_holding_losers_and_late_exit(ds):
    ready(ds)
    s = trade(ds, 30, 29.5, 5, "2026-12-15 09:30", "2026-12-15 10:30")
    t = next(iter(ds.journal("all")["rows"]))
    assert "到停損價沒出場（扛單）" in t["viol"] and t["net"] < 0 and t["r"] < -1
    ds.clock_ctl.set("2026-12-15 11:00")
    ds.enter({**go(ds, checks={}), "fill": "30", "lots": 1, "violation": True})
    ds.exit({"price": "30.1", "time": "13:30", "reason": "EOD"})
    late = ds.journal("all")["rows"][0]
    assert "超過出清時間" in late["viol"]


def test_exit_rejects_time_before_entry(ds):
    ready(ds)
    ds.enter({**go(ds), "fill": "30", "lots": 1})
    with pytest.raises(ValueError, match="不能早於"):
        ds.exit({"price": "30", "time": "09:00"})


def test_cooldowns_and_halts(ds):
    ready(ds)
    trade(ds, 30, 29.7, 5, "2026-12-15 09:30", "2026-12-15 09:40")
    ds.clock_ctl.set("2026-12-15 09:45")
    c = ds.context()
    assert c["state"] == "cool" and c["until"] == 9 * 60 + 50
    trade(ds, 30, 29.7, 5, "2026-12-15 09:51", "2026-12-15 10:00")
    ds.clock_ctl.set("2026-12-15 10:20")
    assert ds.context()["state"] == "cool"  # 連虧 2 筆冷卻 30 分
    ds.clock_ctl.set("2026-12-15 10:31")
    assert ds.context()["state"] == "ok"
    trade(ds, 30, 29.7, 5, "2026-12-15 10:31", "2026-12-15 10:40")
    c = ds.context()
    assert c["state"] == "halt" and c["consec"] == 3


def test_profit_does_not_refill_day_allowance(ds):
    ready(ds)
    trade(ds, 30, 30.6, 20, "2026-12-15 09:30", "2026-12-15 09:40")  # 大賺一筆
    trade(ds, 30, 29.7, 26, "2026-12-15 09:41", "2026-12-15 09:50")
    c = ds.context()
    assert c["day_loss"] > 9000 and c["day_loss"] == -ds.journal("all")["rows"][0]["net"]
    p = ds.calc("long", 3000, c)
    assert p["parts"]["day"] == 20000 - c["day_loss"]  # 獲利沒有加回額度


def test_violation_penalties(ds):
    ready(ds)
    ds.clock_ctl.set("2026-12-14 09:30")
    ready(ds)
    ds.enter({**go(ds, checks={}), "fill": "30", "lots": 1, "violation": True})
    ds.clock_ctl.set("2026-12-14 09:40")
    ds.exit({"price": "30.05"})
    ds.clock_ctl.set("2026-12-15 09:30")
    c = ds.context()
    assert c["pen"] == 0.5 and ds.calc("long", 3000, c)["parts"]["trade"] == 5000
    ds.enter({**go(ds, checks={}), "fill": "30", "lots": 1, "violation": True})
    ds.clock_ctl.set("2026-12-15 09:40")
    ds.exit({"price": "30.05"})
    ds.clock_ctl.set("2026-12-16 09:30")
    ready(ds)
    c = ds.context()
    assert c["state"] == "sim" and c["week_viol"] == 2
    assert not ds.gate(go(ds))["go"] and ds.gate(go(ds, mode="sim"))["go"]


def test_journal_stats_and_quadrants(ds):
    ready(ds)
    trade(ds, 30, 30.6, 10, "2026-12-15 09:30", "2026-12-15 09:40")
    ds.clock_ctl.set("2026-12-15 10:00")
    ds.enter({**go(ds, checks={}), "fill": "30", "lots": 1, "violation": True})
    ds.clock_ctl.set("2026-12-15 10:10")
    ds.exit({"price": "30.3"})
    j = ds.journal("month")
    assert j["stats"]["n"] == 2 and j["stats"]["win_rate"] == 1.0 and j["stats"]["compliance"] == 0.5
    assert j["quad"]["ok_win"][0] == 1 and j["quad"]["viol_win"][0] == 1
    assert j["days"][0][0] == "2026-12-15"
    assert "未經閘門" in ds.csv()


# ---- 存檔 ---------------------------------------------------------------------
def test_persistence_and_corrupt_file_is_kept(tmp_path):
    path = tmp_path / "d.json"
    clock = Clock("2026-12-15 09:30")
    st = DisciplineStore(path, clock=clock)
    st.update_cfg({"discount": 0.28})
    st.save_day({"equity": 1_900_000, "regime": "range", "review": "照規則"})
    again = DisciplineStore(path, clock=clock).state()
    assert again["cfg"]["discount"] == 0.28 and again["day"]["equity"] == 1_900_000
    path.write_text("{壞掉", encoding="utf-8")
    fresh = DisciplineStore(path, clock=clock)
    assert fresh.state()["day"] is None
    assert list(tmp_path.glob("discipline.corrupt-*.json"))  # 壞檔改名保留，不會被覆蓋掉


# ---- HTTP ---------------------------------------------------------------------
class Source:
    def __init__(self):
        self.store = CandleStore()
        self.store.load_minutes(minute_bars("2026-12-15 08:45", 30))

    def status(self):
        return {"symbol": "TXFL6", "state": "live", "session": "day"}


def _post(url, data, ctype="application/json"):
    req = urllib.request.Request(url, data=json.dumps(data).encode(), headers={"Content-Type": ctype}, method="POST")
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def test_order_api(tmp_path):
    clock = Clock("2026-12-15 09:30")
    server = ChartServer(Source(), port=0, discipline=DisciplineStore(tmp_path / "d.json", clock=clock))
    server.start()
    try:
        u = server.url + "api/order/"
        s = json.load(urllib.request.urlopen(u + "state"))
        assert s["ctx"]["state"] == "wait" and len(s["rules"]) == 7
        _post(u + "config", {"discount": 0.28})
        _post(u + "day", {"equity": 2000000, "regime": "trend"})
        g = _post(u + "plan", {"entry": "30", "signal": "09:25 突破開盤區間", "checks": ALL_CHECKS})
        assert g["go"] and g["plan"]["lots"] >= 26
        with pytest.raises(urllib.error.HTTPError) as e:
            _post(u + "enter", {"fill": "30", "lots": 1, "entry": "30", "signal": "x"})
        assert e.value.code == 400 and "閘門未通過" in json.load(e.value)["error"]
        s = _post(u + "enter", {"fill": "30", "lots": 3, "entry": "30", "signal": "09:25 突破開盤區間", "checks": ALL_CHECKS})
        assert s["ctx"]["open"]["lots"] == 3
        s = _post(u + "exit", {"price": "30.6", "reason": "TARGET"})
        assert s["ctx"]["open"] is None
        j = json.load(urllib.request.urlopen(u + "journal?scope=all"))
        tid = j["rows"][0]["id"]
        with urllib.request.urlopen(u + "export.csv") as r:
            assert r.headers["Content-Type"].startswith("text/csv") and "停利" in r.read().decode("utf-8-sig")
        _post(u + "delete", {"id": tid})
        assert json.load(urllib.request.urlopen(u + "journal?scope=all"))["rows"] == []
        with pytest.raises(urllib.error.HTTPError) as e:
            _post(u + "day", {"equity": 1}, ctype="text/plain")  # 跨站表單送不進來
        assert e.value.code == 415
        with urllib.request.urlopen(server.url) as r:
            page = r.read().decode()
        assert 'id="orderbox"' in page and "order.js" in page
    finally:
        server.stop()


def test_cloud_host_warns_records_are_not_kept(ds, monkeypatch):
    assert ds.state()["ephemeral"] is False
    monkeypatch.setenv("RENDER", "true")  # Render 主機會設這個環境變數
    assert ds.state()["ephemeral"] is True
