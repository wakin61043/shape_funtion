"""DMI＋ADX：設定驗證，以及用 node 執行 txchart/web/dmi.js 的計算（沒有 node 就略過）。"""

from __future__ import annotations

import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from txchart.settings import DMI_DEFAULTS, SettingsStore, normalize, normalize_dmi

DMI_JS = Path(__file__).resolve().parent.parent / "txchart" / "web" / "dmi.js"


def test_normalize_dmi_clamps_and_defaults():
    assert normalize({})["dmi"] == DMI_DEFAULTS
    d = normalize_dmi({"period": "9", "smooth": 1, "level": 99, "plus_color": "#ABCDEF",
                       "minus_color": "red", "on": "yes", "width": 3})
    assert d["period"] == 9 and d["smooth"] == DMI_DEFAULTS["smooth"] and d["level"] == DMI_DEFAULTS["level"]
    assert d["plus_color"] == "#abcdef" and d["minus_color"] == DMI_DEFAULTS["minus_color"]
    assert d["on"] is DMI_DEFAULTS["on"] and d["width"] == 3
    assert normalize_dmi(None) == DMI_DEFAULTS


def test_dmi_partial_update_persists(tmp_path):
    st = SettingsStore(tmp_path / "s.json")
    st.update({"dmi": {"period": 7, "on": False}})
    st.update({"dmi": {"level": 20}})
    d = SettingsStore(tmp_path / "s.json").get()["dmi"]
    assert (d["period"], d["on"], d["level"], d["smooth"]) == (7, False, 20, 14)


def wilder_dmi(h, l, c, n, m):
    """參考實作：Wilder 1978 原始寫法（TR14、DM14 用累加平滑 S − S/n + x），與 RMA 等價。"""
    size = len(c)
    plus, minus, adx = [None] * size, [None] * size, [None] * size
    tr, pdm, mdm = [0.0] * size, [0.0] * size, [0.0] * size
    for i in range(1, size):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        up, down = h[i] - h[i - 1], l[i - 1] - l[i]
        pdm[i] = up if up > down and up > 0 else 0
        mdm[i] = down if down > up and down > 0 else 0
    if size <= n:
        return plus, minus, adx
    s_tr, s_p, s_m = sum(tr[1:n + 1]), sum(pdm[1:n + 1]), sum(mdm[1:n + 1])
    dx = [None] * size
    for i in range(n, size):
        if i > n:
            s_tr = s_tr - s_tr / n + tr[i]
            s_p = s_p - s_p / n + pdm[i]
            s_m = s_m - s_m / n + mdm[i]
        plus[i], minus[i] = 100 * s_p / s_tr, 100 * s_m / s_tr
        tot = plus[i] + minus[i]
        dx[i] = 0 if tot == 0 else 100 * abs(plus[i] - minus[i]) / tot
    first = n + m - 1
    if size > first:
        adx[first] = sum(dx[n:first + 1]) / m
        for i in range(first + 1, size):
            adx[i] = (adx[i - 1] * (m - 1) + dx[i]) / m
    return plus, minus, adx


def run_js(expr: str):
    script = f"const D = require({json.dumps(str(DMI_JS))});\nprocess.stdout.write(JSON.stringify({expr}));"
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(res.stdout)


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="沒有安裝 node")


def random_bars(count, seed=7):
    rnd = random.Random(seed)
    h, l, c = [], [], []
    p = 22000.0
    for _ in range(count):
        o = p
        p += rnd.uniform(-40, 40)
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
def test_js_dmi_matches_wilder_reference():
    h, l, c = random_bars(300)
    js = run_js(f"(() => {{ const s = D.compute({json.dumps(h)}, {json.dumps(l)}, {json.dumps(c)}, 14, 14);"
                " return [s.plus, s.minus, s.adx]; })()")
    ref = wilder_dmi(h, l, c, 14, 14)
    for got, want in zip(js, ref):
        close(got, want)
    assert js[2][26] is None and js[2][27] is not None  # ADX 從第 n + m − 1 根開始


@needs_node
def test_js_dmi_step_matches_full_compute():
    h, l, c = random_bars(120, seed=3)
    js = run_js(
        f"(() => {{ const h = {json.dumps(h)}, l = {json.dumps(l)}, c = {json.dumps(c)};"
        " const s = D.compute(h.slice(0, 40), l.slice(0, 40), c.slice(0, 40), 10, 8);"
        " for (let i = 40; i < c.length; i++) { for (const k of Object.keys(s)) s[k].push(null); D.step(h, l, c, i, 10, 8, s); }"
        " return [s.plus, s.minus, s.adx]; })()")
    ref = wilder_dmi(h, l, c, 10, 8)
    for got, want in zip(js, ref):
        close(got, want)


@needs_node
def test_js_dmi_trend_direction_and_short_input():
    up = list(range(100, 160))  # 穩定上漲：+DI 遠大於 −DI，ADX 很高
    js = run_js(f"(() => {{ const c = {json.dumps(up)}; const s = D.compute(c.map((x) => x + 2), c.map((x) => x - 2), c, 14, 14);"
                " return [s.plus.at(-1), s.minus.at(-1), s.adx.at(-1)]; })()")
    assert js[0] > 20 and js[1] == 0 and js[2] > 90
    assert run_js("D.compute([1,2,3], [0,1,2], [1,2,3], 14, 14).adx") == [None, None, None]
    flat = run_js("D.compute(Array(40).fill(5), Array(40).fill(5), Array(40).fill(5), 14, 14)")
    assert flat["plus"][-1] == 0 and flat["adx"][-1] == 0
