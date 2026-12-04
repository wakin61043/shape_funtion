"""開啟獨立的看盤視窗：優先用 Edge／Chrome 的 app 模式（沒有網址列），找不到就用預設瀏覽器。"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

log = logging.getLogger(__name__)


def _candidates() -> list[str]:
    if sys.platform == "win32":
        roots = [os.environ.get(k, "") for k in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
        rel = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"]
        return [str(Path(r) / p) for p in rel for r in roots if r]
    if sys.platform == "darwin":
        return [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        ]
    return [p for p in (shutil.which(n) for n in ("google-chrome", "chromium", "microsoft-edge")) if p]


def open_window(url: str, profile_dir: Path) -> None:
    for exe in _candidates():
        if Path(exe).exists():
            profile_dir.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(
                [exe, f"--app={url}", f"--user-data-dir={profile_dir}", "--window-size=1400,860"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            log.info("已用 %s 開啟看盤視窗", Path(exe).name)
            return
    log.info("找不到 Edge／Chrome，改用預設瀏覽器")
    webbrowser.open(url)
