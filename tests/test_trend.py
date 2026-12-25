"""Supertrend／McGinley Dynamic：設定驗證，以及用 node 執行 txchart/web/trend-calc.js 的計算（沒有 node 就略過）。"""

from __future__ import annotations

import json
import math
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from txchart.settings import (MCGINLEY_DEFAULTS, SUPERTREND_DEFAULTS, SettingsStore, normalize,
                              normalize_mcginley, normalize_supertrend)

TREND_JS = Path(__file__).resolve().parent.parent / "txchart" / "web" / "trend-calc.js"


def test_normalize_supertrend_and_mcginley():
    n = normalize({})
    assert n["supertrend"] == SUPERTREND_DEFAULTS and n["mcginley"] == MCGINLEY_DEFAULTS
    s = normalize_supertrend({"period": "7", "mult": "2.25", "rma": False, "up_color": "#ABCDEF",
                              "dn_color": "green", "signals": "no", "width": 9})
    assert s["period"] == 7 and s["mult"] == 2.2 and s["rma"] is False and s["up_color"] == "#abcdef"
    assert s["dn_color"] == SUPERTREND_DEFAULTS["dn_color"] and s["signals"] is True and s["width"] == 2
    for bad in (0.1, 50, "x", None, float("nan")):
        assert normalize_supertrend({"mult": bad})["mult"] == 3.0
    m = normalize_mcginley({"period": 0, "color": "#00ff00", "on": False})
    assert m["period"] == 14 and m["color"] == "#00ff00" and m["on"] is False
    assert normalize_mcginley(None) == MCGINLEY_DEFAULTS


def test_partial_update_persists(tmp_path):
    st = SettingsStore(tmp_path / "s.json")
    st.update({"supertrend": {"mult": 2.5, "on": False}})
    st.update({"supertrend": {"period": 12}, "mcginley": {"period": 21}})
    got = SettingsStore(tmp_path / "s.json").get()
    s, m = got["supertrend"], got["mcginley"]
    assert (s["mult"], s["on"], s["period"], s["rma"]) == (2.5, False, 12, True)
    assert (m["period"], m["on"]) == (21, True)


# ---- 參考實作：逐行照 Pine 指令碼的語意（na、nz、[1]）寫 -------------------------

def pine_supertrend(h, l, c, n, mult, rma=True):
    size = len(c)
    tr = [None] * size
    for i in range(size):
        tr[i] = h[i] - l[i] if i == 0 else max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    atr = [None] * size
    if rma:  # ta.atr：RMA，前 n 根簡單平均起算
        for i in range(n - 1, size):
            atr[i] = sum(tr[:n]) / n if i == n - 1 else (atr[i - 1] * (n - 1) + tr[i]) / n
    else:  # sma(tr, n)，v4 的 tr 第一根是 na
        for i in range(n, size):
            atr[i] = sum(tr[i - n + 1:i + 1]) / n
    up, dn, trend = [None] * size, [None] * size, [1] * size
    for i in range(size):
        src = (h[i] + l[i]) / 2
        u = None if atr[i] is None else src - mult * atr[i]
        d = None if atr[i] is None else src + mult * atr[i]
        up1 = up[i - 1] if i > 0 and up[i - 1] is not None else u
        dn1 = dn[i - 1] if i > 0 and dn[i - 1] is not None else d
        if u is not None:
            u = max(u, up1) if i > 0 and c[i - 1] > up1 else u
            d = min(d, dn1) if i > 0 and c[i - 1] < dn1 else d
        up[i], dn[i] = u, d
        t = trend[i - 1] if i > 0 else 1
        if t == -1 and dn1 is not None and c[i] > dn1:
            t = 1
        elif t == 1 and up1 is not None and c[i] < up1:
            t = -1
        trend[i] = t
    return up, dn, trend


def pine_mcginley(c, n):
    mg = [None] * len(c)
    for i in range(len(c)):
        if i > 0 and mg[i - 1] is not None:
            mg[i] = mg[i - 1] + (c[i] - mg[i - 1]) / (n * math.pow(c[i] / mg[i - 1], 4))
        elif i == n - 1:
            mg[i] = sum(c[:n]) / n  # ta.ema 第一個值＝前 n 根簡單平均
    return mg


def run_js(expr: str):
    script = f"const T = require({json.dumps(str(TREND_JS))});\nprocess.stdout.write(JSON.stringify({expr}));"
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(res.stdout)


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="沒有安裝 node")


def random_bars(count, seed=7):
    rnd = random.Random(seed)
    h, l, c = [], [], []
    p = 22000.0
    for _ in range(count):
        o = p
        p += rnd.uniform(-60, 60)
        h.append(max(o, p) + rnd.uniform(0, 25))
        l.append(min(o, p) - rnd.uniform(0, 25))
        c.append(p)
    return h, l, c


def close(a, b):
    assert len(a) == len(b)
    for x, y in zip(a, b):
        assert (x is None) == (y is None)
        if x is not None:
            assert x == pytest.approx(y, abs=1e-9)


@needs_node
@pytest.mark.parametrize("rma", [True, False])
def test_js_supertrend_matches_pine(rma):
    h, l, c = random_bars(400)
    js = run_js(f"(() => {{ const s = T.supertrend({json.dumps(h)}, {json.dumps(l)}, {json.dumps(c)}, 10, 3, {json.dumps(rma)});"
                " return [s.up, s.dn, s.trend]; })()")
    up, dn, trend = pine_supertrend(h, l, c, 10, 3.0, rma)
    close(js[0], up)
    close(js[1], dn)
    assert js[2] == trend
    assert 1 in trend[20:] and -1 in trend[20:]  # 隨機資料兩種方向都要出現，測試才有意義
    first = 9 if rma else 10
    assert js[0][first - 1] is None and js[0][first] is not None


@needs_node
def test_js_supertrend_step_and_signals():
    h, l, c = random_bars(200, seed=3)
    js = run_js(
        f"(() => {{ const h = {json.dumps(h)}, l = {json.dumps(l)}, c = {json.dumps(c)};"
        " const s = T.supertrend(h.slice(0, 50), l.slice(0, 50), c.slice(0, 50), 7, 2.5, true);"
        " for (let i = 50; i < c.length; i++) { for (const k of Object.keys(s)) s[k].push(k === 'trend' ? 1 : null);"
        "   T.stAt(h, l, c, i, 7, 2.5, true, s); }"
        " return { up: s.up, dn: s.dn, trend: s.trend, lines: c.map((_, i) => T.stLine(s, i)) }; })()")
    up, dn, trend = pine_supertrend(h, l, c, 7, 2.5)
    close(js["up"], up)
    close(js["dn"], dn)
    assert js["trend"] == trend
    lines = js["lines"]
    assert all(p is None for p in lines[:6]) and lines[6]["signal"] == 0
    for i in range(7, len(c)):
        p = lines[i]
        assert p["value"] == pytest.approx(up[i] if trend[i] == 1 else dn[i])
        assert p["signal"] == (trend[i] if trend[i] != trend[i - 1] else 0)  # Buy＝1、Sell＝−1


@needs_node
def test_js_supertrend_steady_rise_stays_long():
    c = [100 + i for i in range(60)]
    js = run_js(f"(() => {{ const c = {json.dumps(c)}; const s = T.supertrend(c.map((x) => x + 1), c.map((x) => x - 1), c, 10, 3);"
                " return [s.trend, s.up.at(-1), s.up.at(-2)]; })()")
    assert set(js[0]) == {1} and js[1] > js[2]  # 一路上漲：一直是多頭，下軌只往上移


@needs_node
def test_js_mcginley_matches_pine():
    _, _, c = random_bars(300, seed=11)
    js = run_js(f"T.mcginley({json.dumps(c)}, 14)")
    close(js, pine_mcginley(c, 14))
    assert js[12] is None and js[13] == pytest.approx(sum(c[:14]) / 14)
    stepped = run_js(f"(() => {{ const c = {json.dumps(c)}; const mg = T.mcginley(c.slice(0, 20), 14);"
                     " for (let i = 20; i < c.length; i++) { mg.push(null); T.mgAt(c, i, 14, mg); } return mg; })()")
    close(stepped, js)
    assert run_js("T.mcginley([1, 2, 3], 14)") == [None, None, None]
