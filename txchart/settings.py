"""使用者設定：存在 ~/.txchart/settings.json（可用環境變數 TXCHART_HOME 改位置）。

內容：
    {"tf": 5, "enabled": ["ob", "sr"], "params": {"ob": {"swing": 5, ...}, ...},
     "tfs": [1, 5, 10, 15, 30, 60, 240, "D", "W", "M"],   # 上方要顯示哪些週期按鈕
     "tfs_seen": [...],                          # 存檔當時程式有的週期；之後新增的週期預設顯示
     "daily_night": true,                        # 日週月 K 是否含夜盤（FITXN*1 全盤，預設含）
     "ma": [{"period": 5, "on": true, "color": "#f5c242", "width": 1}, ...],
     "rsi": {"on": true, "period": 14, "upper": 70, "lower": 30, "color": "#b388ff", "width": 1,
             "divergence": true, "pivot": 5},     # RSI 副圖：週期、超買超賣線、背離標記（轉折左右各 pivot 根）
     "dmi": {"on": true, "period": 14, "smooth": 14, "level": 25, "width": 1,
             "plus_color": "#ef5350", "minus_color": "#26a69a", "adx_color": "#ffb300"},  # DMI＋ADX 副圖
     "supertrend": {"on": true, "period": 10, "mult": 3.0, "rma": true, "signals": true, "highlight": true,
                    "width": 2, "up_color": "#ef5350", "dn_color": "#26a69a"},  # Supertrend（主圖）
     "mcginley": {"on": true, "period": 14, "color": "#2979ff", "width": 2},  # McGinley Dynamic（主圖）
     "theme": "dark",                            # 配色：dark（預設深色）、klein（克萊茵藍＋黃）、light（淺色）
     "drawings": [{"id": "d1", "type": "trend", "points": [{"t": 秒, "p": 價}, ...],
                   "color": "#4c8dff", "width": 1, "text": ""}, ...],   # 台指期的手動繪圖，所有週期共用
     "symbol_drawings": {"S:2330": [...], ...}}  # 其他商品的手動繪圖（格式同 drawings），以商品代號區分
讀取時一律經過驗證，壞掉或缺漏的欄位用預設值補上，不會讓程式開不起來。
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

from .analysis import MODULES
from .sessions import ALL_TIMEFRAMES, parse_tf

log = logging.getLogger(__name__)

DEFAULT_ENABLED = ["ob", "sr"]

# 均線：週期固定這六條，各自可開關、改顏色與粗細（1～4）
MA_DEFAULTS = (
    {"period": 5, "on": True, "color": "#f5c242", "width": 1},
    {"period": 10, "on": False, "color": "#4fc3f7", "width": 1},
    {"period": 20, "on": True, "color": "#e040fb", "width": 1},
    {"period": 60, "on": True, "color": "#ff9800", "width": 1},
    {"period": 120, "on": False, "color": "#8bc34a", "width": 1},
    {"period": 240, "on": False, "color": "#e0e0e0", "width": 1},
)
MA_PERIODS = tuple(m["period"] for m in MA_DEFAULTS)
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

# RSI：數值欄位 → (預設, 最小, 最大)
RSI_DEFAULTS = {"on": True, "period": 14, "upper": 70, "lower": 30, "color": "#b388ff", "width": 1,
                "divergence": True, "pivot": 5}
RSI_RANGES = {"period": (2, 50), "upper": (51, 95), "lower": (5, 49), "width": (1, 4), "pivot": (2, 10)}

# DMI＋ADX：DI 週期、ADX 平滑週期、ADX 強弱參考線（預設與 TradingView 內建 DMI 相同：14／14）
DMI_DEFAULTS = {"on": True, "period": 14, "smooth": 14, "level": 25, "width": 1,
                "plus_color": "#ef5350", "minus_color": "#26a69a", "adx_color": "#ffb300"}
DMI_RANGES = {"period": (2, 50), "smooth": (2, 50), "level": (10, 50), "width": (1, 4)}

# Supertrend：ATR 週期與倍數（預設與 TradingView 內建 Supertrend 相同：10／3）。
# 顏色照台灣習慣：多頭紅、空頭綠。倍數可到小數一位，另外處理。
SUPERTREND_DEFAULTS = {"on": True, "period": 10, "mult": 3.0, "rma": True, "signals": True, "highlight": True,
                       "width": 2, "up_color": "#ef5350", "dn_color": "#26a69a"}
SUPERTREND_RANGES = {"period": (1, 100), "width": (1, 4)}
SUPERTREND_MULT = (0.5, 10.0)

# McGinley Dynamic：週期（預設 14，同使用者提供的 TradingView 指令碼）
MCGINLEY_DEFAULTS = {"on": True, "period": 14, "color": "#2979ff", "width": 2}
MCGINLEY_RANGES = {"period": (1, 200), "width": (1, 4)}

THEMES = ("dark", "klein", "light")
# 繪圖種類與需要的點數
DRAWING_POINTS = {
    "trend": 2, "ray": 2, "xline": 2, "hline": 1, "hray": 1, "vline": 1,
    "channel": 3, "rect": 2, "fib": 2, "text": 1,
}
MAX_DRAWINGS = 200
MAX_DRAWING_SYMBOLS = 100  # 最多記住幾個商品的繪圖，超過就丟掉最早的
_SYMBOL_RE = re.compile(r"^[FCOSIW]:[A-Z0-9]{2,12}$")  # 商品代號（instruments.py）
DEFAULT_DRAW_COLOR = "#4c8dff"


def normalize_drawings(raw: Any, digits: int = 2) -> list[dict[str, Any]]:
    out = []
    seen = set()
    for it in raw if isinstance(raw, list) else []:
        if not isinstance(it, dict) or it.get("type") not in DRAWING_POINTS:
            continue
        need = DRAWING_POINTS[it["type"]]
        pts = []
        for pt in it.get("points") or []:
            try:
                pts.append({"t": int(pt["t"]), "p": round(float(pt["p"]), digits)})
            except (TypeError, ValueError, KeyError):
                break
        if len(pts) < need:
            continue
        did = str(it.get("id") or "")[:40] or f"d{len(out)}"
        if did in seen:
            continue
        seen.add(did)
        color = it.get("color")
        try:
            width = min(max(int(it.get("width", 1)), 1), 4)
        except (TypeError, ValueError):
            width = 1
        out.append({
            "id": did,
            "type": it["type"],
            "points": pts[:need],
            "color": color.lower() if isinstance(color, str) and _COLOR_RE.match(color) else DEFAULT_DRAW_COLOR,
            "width": width,
            "text": str(it.get("text") or "")[:200],
        })
        if len(out) >= MAX_DRAWINGS:
            break
    return out


def normalize_symbol_drawings(raw: Any) -> dict[str, list[dict[str, Any]]]:
    out = {}
    for sid, items in (raw if isinstance(raw, dict) else {}).items():
        drawings = normalize_drawings(items, digits=4)  # 匯率期貨報價到小數四位
        if drawings and _SYMBOL_RE.match(str(sid)):
            out[str(sid)] = drawings
    return dict(list(out.items())[-MAX_DRAWING_SYMBOLS:])


def _tf_or_none(value):
    try:
        return parse_tf(value)
    except (TypeError, ValueError):
        return None


def normalize_ma(raw: Any) -> list[dict[str, Any]]:
    items = raw if isinstance(raw, list) else []
    by_period = {}
    for it in items:
        if isinstance(it, dict):
            try:
                by_period[int(it.get("period"))] = it
            except (TypeError, ValueError):
                continue
    out = []
    for d in MA_DEFAULTS:
        it = by_period.get(d["period"], {})
        color = it.get("color", d["color"])
        try:
            width = min(max(int(it.get("width", d["width"])), 1), 4)
        except (TypeError, ValueError):
            width = d["width"]
        out.append({
            "period": d["period"],
            "on": bool(it.get("on", d["on"])),
            "color": color.lower() if isinstance(color, str) and _COLOR_RE.match(color) else d["color"],
            "width": width,
        })
    return out


def _normalize_block(raw: Any, defaults: dict[str, Any], ranges: dict[str, tuple[int, int]]) -> dict[str, Any]:
    """指標設定共用驗證：整數欄位依 ranges 檢查範圍，*color 欄位要是 #rrggbb，布林欄位要是 bool；不合格用預設值。"""
    raw = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    for key, d in defaults.items():
        v = raw.get(key, d)
        if key in ranges:
            lo, hi = ranges[key]
            try:
                v = int(round(float(v)))
            except (TypeError, ValueError):
                v = d
            out[key] = v if lo <= v <= hi else d
        elif key.endswith("color"):
            out[key] = v.lower() if isinstance(v, str) and _COLOR_RE.match(v) else d
        elif isinstance(d, bool):
            out[key] = v if isinstance(v, bool) else d
        else:
            out[key] = d
    return out


def normalize_rsi(raw: Any) -> dict[str, Any]:
    return _normalize_block(raw, RSI_DEFAULTS, RSI_RANGES)


def normalize_dmi(raw: Any) -> dict[str, Any]:
    return _normalize_block(raw, DMI_DEFAULTS, DMI_RANGES)


def normalize_supertrend(raw: Any) -> dict[str, Any]:
    out = _normalize_block(raw, SUPERTREND_DEFAULTS, SUPERTREND_RANGES)
    mult = (raw if isinstance(raw, dict) else {}).get("mult", SUPERTREND_DEFAULTS["mult"])
    try:
        mult = round(float(mult), 1)
    except (TypeError, ValueError):
        mult = SUPERTREND_DEFAULTS["mult"]
    lo, hi = SUPERTREND_MULT
    out["mult"] = mult if lo <= mult <= hi else SUPERTREND_DEFAULTS["mult"]  # nan 也會落到這裡
    return out


def normalize_mcginley(raw: Any) -> dict[str, Any]:
    return _normalize_block(raw, MCGINLEY_DEFAULTS, MCGINLEY_RANGES)


def settings_path() -> Path:
    home = os.environ.get("TXCHART_HOME")
    base = Path(home) if home else Path.home() / ".txchart"
    return base / "settings.json"


# 加入 30／240 分 K 之前的週期；舊設定檔沒有 tfs_seen，就當作只看過這些
LEGACY_TFS = (1, 5, 10, 15, 60, "D", "W", "M")


def normalize(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    tfs_in = raw.get("tfs")
    tfs_set = {_tf_or_none(x) for x in tfs_in} if isinstance(tfs_in, list) else set(ALL_TIMEFRAMES)
    seen_in = raw.get("tfs_seen")
    seen = {_tf_or_none(x) for x in seen_in} if isinstance(seen_in, list) else set(LEGACY_TFS)
    tfs_set |= set(ALL_TIMEFRAMES) - seen  # 程式新增的週期：使用者還沒選過，預設顯示
    tfs = [t for t in ALL_TIMEFRAMES if t in tfs_set] or list(ALL_TIMEFRAMES)
    tf = _tf_or_none(raw.get("tf", 5))
    if tf not in tfs:
        tf = 5 if 5 in tfs else tfs[0]
    enabled = raw.get("enabled", DEFAULT_ENABLED)
    if not isinstance(enabled, list):
        enabled = DEFAULT_ENABLED
    enabled = [k for k in MODULES if k in enabled]  # 固定順序、去除未知
    params_in = raw.get("params") if isinstance(raw.get("params"), dict) else {}
    params = {k: m.clean(params_in.get(k) if isinstance(params_in.get(k), dict) else None) for k, m in MODULES.items()}
    return {
        "tf": tf,
        "enabled": enabled,
        "params": params,
        "tfs": tfs,
        "tfs_seen": list(ALL_TIMEFRAMES),
        "daily_night": bool(raw.get("daily_night", True)),
        "ma": normalize_ma(raw.get("ma")),
        "rsi": normalize_rsi(raw.get("rsi")),
        "dmi": normalize_dmi(raw.get("dmi")),
        "supertrend": normalize_supertrend(raw.get("supertrend")),
        "mcginley": normalize_mcginley(raw.get("mcginley")),
        "theme": raw.get("theme") if raw.get("theme") in THEMES else "dark",
        "drawings": normalize_drawings(raw.get("drawings")),
        "symbol_drawings": normalize_symbol_drawings(raw.get("symbol_drawings")),
    }


class SettingsStore:
    def __init__(self, path: Path | None = None):
        self.path = path or settings_path()
        self._lock = threading.Lock()
        self.version = 0
        self.fresh = not self.path.exists()  # 從沒存過設定（例如雲端主機剛重啟）
        self._data = self._load()

    def _load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raw = {}
        except (OSError, ValueError):
            log.warning("設定檔 %s 讀取失敗，改用預設值", self.path)
            raw = {}
        return normalize(raw)

    def get(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._data))

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        """部分更新：只覆蓋傳入的欄位；params 以模組為單位合併。"""
        with self._lock:
            merged = json.loads(json.dumps(self._data))
            if "tf" in patch:
                merged["tf"] = patch["tf"]
            for key in ("enabled", "tfs", "tfs_seen", "daily_night", "theme", "drawings"):
                if key in patch:
                    merged[key] = patch[key]
            if isinstance(patch.get("symbol_drawings"), dict):
                for sid, items in patch["symbol_drawings"].items():  # 只換有傳的商品；改過的排到最後
                    merged["symbol_drawings"].pop(sid, None)
                    merged["symbol_drawings"][sid] = items
            if isinstance(patch.get("ma"), list):
                # 只改有傳的那幾條，其他保留
                current = {m["period"]: m for m in merged["ma"]}
                for it in patch["ma"]:
                    if isinstance(it, dict) and it.get("period") in current:
                        current[it["period"]].update(it)
                merged["ma"] = list(current.values())
            for key in ("rsi", "dmi", "supertrend", "mcginley"):
                if isinstance(patch.get(key), dict):
                    merged[key].update(patch[key])  # 只改有傳的欄位
            for key, values in (patch.get("params") or {}).items():
                if key in merged["params"] and isinstance(values, dict):
                    merged["params"][key].update(values)
            self._data = normalize(merged)
            self.version += 1
            self.fresh = False
            self._save()
            return json.loads(json.dumps(self._data))

    def reset_module(self, key: str) -> dict[str, Any]:
        if key not in MODULES:
            return self.get()
        return self.update({"params": {key: MODULES[key].defaults}})

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)  # 先寫暫存檔再取代，避免存到一半壞檔
        except OSError:
            log.exception("設定檔儲存失敗：%s", self.path)
