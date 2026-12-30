"""開啟獨立的看盤視窗：用 Chrome 的 app 模式（沒有網址列、分頁，只有看盤畫面）。"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)


def _candidates() -> list[str]:
    if sys.platform == "win32":
        roots = [os.environ.get(k, "") for k in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
        return [str(Path(r) / r"Google\Chrome\Application\chrome.exe") for r in roots if r]
    if sys.platform == "darwin":
        return ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    return [p for p in (shutil.which(n) for n in ("google-chrome", "chromium")) if p]


# 即時看盤用：視窗縮到最小或被其他視窗蓋住時，Chrome 不要放慢計時器、降低優先權或當成背景分頁，畫面才會一直更新
KEEP_ACTIVE_FLAGS = (
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
)


def open_window(url: str, profile_dir: Path, flags: tuple[str, ...] = ()) -> subprocess.Popen | None:
    """回傳 Chrome 的程序；同一個 profile 已經有 Chrome 開著時，它會把網址交給那邊後馬上結束。"""
    for exe in _candidates():
        if Path(exe).exists():
            profile_dir.mkdir(parents=True, exist_ok=True)
            proc = subprocess.Popen(
                [exe, f"--app={url}", f"--user-data-dir={profile_dir}", "--window-size=1400,860", *flags],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            log.info("已用 %s 開啟看盤視窗", Path(exe).name)
            return proc
    print(f"找不到 Chrome，請自行用 Chrome 開啟 {url}")
    return None
