"""使用者設定：存在 ~/.txchart/settings.json（可用環境變數 TXCHART_HOME 改位置）。

內容：
    {"tf": 5, "enabled": ["ob", "sr"], "params": {"ob": {"swing": 5, ...}, ...},
     "tfs": [1, 5, 10, 15, 60, "D", "W", "M"],   # 上方要顯示哪些週期按鈕
     "daily_night": false,                       # 日週月 K 是否含夜盤
     "ma": [{"period": 5, "on": true, "color": "#f5c242", "width": 1}, ...]}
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


def settings_path() -> Path:
    home = os.environ.get("TXCHART_HOME")
    base = Path(home) if home else Path.home() / ".txchart"
    return base / "settings.json"


def normalize(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    tfs_in = raw.get("tfs")
    tfs_set = {_tf_or_none(x) for x in tfs_in} if isinstance(tfs_in, list) else set(ALL_TIMEFRAMES)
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
        "daily_night": bool(raw.get("daily_night", False)),
        "ma": normalize_ma(raw.get("ma")),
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
            for key in ("enabled", "tfs", "daily_night"):
                if key in patch:
                    merged[key] = patch[key]
            if isinstance(patch.get("ma"), list):
                # 只改有傳的那幾條，其他保留
                current = {m["period"]: m for m in merged["ma"]}
                for it in patch["ma"]:
                    if isinstance(it, dict) and it.get("period") in current:
                        current[it["period"]].update(it)
                merged["ma"] = list(current.values())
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
