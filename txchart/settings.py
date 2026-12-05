"""使用者設定：存在 ~/.txchart/settings.json（可用環境變數 TXCHART_HOME 改位置）。

內容：
    {"tf": 5, "enabled": ["ob", "sr"], "params": {"ob": {"swing": 5, ...}, ...}}
讀取時一律經過驗證，壞掉或缺漏的欄位用預設值補上，不會讓程式開不起來。
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from .analysis import MODULES
from .sessions import TIMEFRAMES

log = logging.getLogger(__name__)

DEFAULT_ENABLED = ["ob", "sr"]


def settings_path() -> Path:
    home = os.environ.get("TXCHART_HOME")
    base = Path(home) if home else Path.home() / ".txchart"
    return base / "settings.json"


def normalize(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    tf = raw.get("tf", 5)
    if tf not in TIMEFRAMES:
        tf = 5
    enabled = raw.get("enabled", DEFAULT_ENABLED)
    if not isinstance(enabled, list):
        enabled = DEFAULT_ENABLED
    enabled = [k for k in MODULES if k in enabled]  # 固定順序、去除未知
    params_in = raw.get("params") if isinstance(raw.get("params"), dict) else {}
    params = {k: m.clean(params_in.get(k) if isinstance(params_in.get(k), dict) else None) for k, m in MODULES.items()}
    return {"tf": tf, "enabled": enabled, "params": params}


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
            if "enabled" in patch:
                merged["enabled"] = patch["enabled"]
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
