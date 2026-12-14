"""RSI：設定驗證，以及用 node 執行 txchart/web/rsi.js 的計算與背離偵測（沒有 node 就略過）。"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from txchart.settings import RSI_DEFAULTS, SettingsStore, normalize, normalize_rsi

RSI_JS = Path(__file__).resolve().parent.parent / "txchart" / "web" / "rsi.js"


def test_normalize_rsi_clamps_and_defaults():
    assert normalize({})["rsi"] == RSI_DEFAULTS
    r = normalize_rsi({"period": "9", "upper": 80, "lower": 60, "color": "#ABCDEF", "on": "yes", "pivot": 1, "width": 9})
    assert r["period"] == 9 and r["upper"] == 80 and r["color"] == "#abcdef"
    assert r["lower"] == 30 and r["on"] is True and r["pivot"] == 5 and r["width"] == 1  # 超出範圍改回預設
    assert normalize_rsi("garbage") == RSI_DEFAULTS


def test_rsi_partial_update_persists(tmp_path):
    st = SettingsStore(tmp_path / "s.json")
    st.update({"rsi": {"period": 6, "divergence": False}})
    st.update({"rsi": {"upper": 80}})
    r = SettingsStore(tmp_path / "s.json").get()["rsi"]
    assert (r["period"], r["divergence"], r["upper"], r["lower"]) == (6, False, 80, 30)


def wilder(closes, n):
    """參考實作（Wilder 1978）。"""
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    d = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    ag = sum(max(x, 0) for x in d[:n]) / n
    al = sum(max(-x, 0) for x in d[:n]) / n
    val = lambda g, l: 50.0 if g == l == 0 else 100.0 if l == 0 else 100 - 100 / (1 + g / l)  # noqa: E731
    out[n] = val(ag, al)
    for i in range(n + 1, len(closes)):
        x = d[i - 1]
        ag = (ag * (n - 1) + max(x, 0)) / n
        al = (al * (n - 1) + max(-x, 0)) / n
        out[i] = val(ag, al)
    return out


def run_js(expr: str):
    script = f"const R = require({json.dumps(str(RSI_JS))});\nprocess.stdout.write(JSON.stringify({expr}));"
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(res.stdout)


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="沒有安裝 node")


@needs_node
def test_js_rsi_matches_reference():
    import random

    rng = random.Random(3)
    closes = [23000.0]
    for _ in range(300):
        closes.append(closes[-1] + rng.choice([-1, 1]) * rng.randint(0, 25))
    js = run_js(f"R.compute({json.dumps(closes)}, 14).rsi")
    ref = wilder(closes, 14)
    assert js[:14] == [None] * 14
    assert all(abs(a - b) < 1e-9 for a, b in zip(js[14:], ref[14:]))
    # 逐根更新（盤中）與整批計算一致
    inc = run_js(
        f"(() => {{ const c = {json.dumps(closes)}; const s = R.compute(c.slice(0, 50), 14);"
        "for (let i = 50; i < c.length; i++) { s.rsi.push(null); s.ag.push(null); s.al.push(null); R.step(c, i, 14, s); }"
        "return s.rsi; })()"
    )
    assert all(abs(a - b) < 1e-9 for a, b in zip(inc[14:], ref[14:]))


@needs_node
def test_js_flat_and_one_way_series():
    assert run_js("R.compute([10,10,10,10,10], 3).rsi") == [None, None, None, 50, 50]
    assert run_js("R.compute([1,2,3,4,5], 3).rsi")[3:] == [100, 100]


@needs_node
def test_js_detects_bullish_and_bearish_divergence():
    # 兩個低點：第二個價格更低、但跌勢放緩（RSI 較高）→ 底背離
    lows = [100] * 40
    closes = [100.0] * 40
    for i in range(5, 12):
        closes[i] = 100 - (i - 4) * 3  # 急跌到 79
    for i in range(12, 22):
        closes[i] = 79 + (i - 11) * 1.5  # 反彈
    for i in range(22, 32):
        closes[i] = 94 - (i - 21) * 1.65  # 緩跌到約 77.5（價格更低）
    for i in range(32, 40):
        closes[i] = 77.5 + (i - 31) * 2
    lows = [c - 0.5 for c in closes]
    highs = [c + 0.5 for c in closes]
    found = run_js(
        f"(() => {{ const c = {json.dumps(closes)}; const s = R.compute(c, 5);"
        f"return R.divergences({json.dumps(highs)}, {json.dumps(lows)}, s.rsi, 3, c.length - 1); }})()"
    )
    assert any(d["bull"] for d in found)
    # 鏡像：價格翻過來就是頂背離
    mirror = [200 - c for c in closes]
    found = run_js(
        f"(() => {{ const c = {json.dumps(mirror)}; const s = R.compute(c, 5);"
        f"return R.divergences({json.dumps([200 - x for x in lows])}, {json.dumps([200 - x for x in highs])}, s.rsi, 3, c.length - 1); }})()"
    )
    assert any(not d["bull"] for d in found)
