"""模擬紀錄與畫面偏好的存檔：~/.txchart/replay/。每場模擬一個 JSON，內容由瀏覽器決定，這裡只負責讀寫。"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path

log = logging.getLogger(__name__)

_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
PREFS = "_prefs"


class SaveStore:
    """path 為 None 時只放記憶體（示範模式：日期與價格都是假的，留著也接不回去）。"""

    def __init__(self, path: Path | None):
        self.path = path
        self._mem: dict[str, dict] = {}
        self._lock = threading.Lock()

    @staticmethod
    def valid(sid: str) -> bool:
        return bool(_ID.fullmatch(sid))

    def _file(self, name: str) -> Path:
        return self.path / f"{name}.json"

    def _read(self, name: str) -> dict | None:
        if self.path is None:
            return self._mem.get(name)
        try:
            data = json.loads(self._file(name).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            log.warning("存檔讀取失敗：%s", self._file(name))
            return None

    def _write(self, name: str, data: dict) -> None:
        with self._lock:
            if self.path is None:
                self._mem[name] = data
                return
            self.path.mkdir(parents=True, exist_ok=True)
            tmp = self._file(name).with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._file(name))

    def prefs(self) -> dict:
        return self._read(PREFS) or {}

    def save_prefs(self, data: dict) -> None:
        self._write(PREFS, data)

    def get(self, sid: str) -> dict | None:
        return self._read(sid) if self.valid(sid) else None

    def put(self, sid: str, data: dict) -> None:
        if not self.valid(sid):
            raise ValueError(sid)
        self._write(sid, data)

    def delete(self, sid: str) -> None:
        if not self.valid(sid):
            raise ValueError(sid)
        with self._lock:
            self._mem.pop(sid, None)
            if self.path is not None:
                self._file(sid).unlink(missing_ok=True)

    def list(self) -> list[dict]:
        """每場模擬的摘要（瀏覽器存在 summary 欄位），最近的在前。"""
        names = self._mem if self.path is None else [p.stem for p in self.path.glob("*.json")]
        out = []
        for sid in list(names):
            data = self.get(sid)
            if data and isinstance(data.get("summary"), dict):
                out.append({**data["summary"], "id": sid})
        out.sort(key=lambda s: str(s.get("saved", "")), reverse=True)
        return out
