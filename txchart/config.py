"""設定讀取：API 金鑰只從環境變數或 .env 讀，不寫進程式碼。

.env 的搜尋順序：目前資料夾 → exe 所在資料夾（打包版）→ %USERPROFILE%\\.txchart\\.env。
打包版找不到金鑰時，會在視窗裡請使用者貼上，並存到 %USERPROFILE%\\.txchart\\.env。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

PLACEHOLDER = "your-api-key-here"


class ConfigError(RuntimeError):
    pass


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def user_dir() -> Path:
    home = os.environ.get("TXCHART_HOME")
    return Path(home) if home else Path.home() / ".txchart"


def env_candidates() -> list[Path]:
    paths = [Path.cwd() / ".env"]
    if is_frozen():
        paths.append(Path(sys.executable).resolve().parent / ".env")
    paths.append(user_dir() / ".env")
    return paths


def _valid(key: str | None) -> bool:
    return bool(key) and key.strip() != PLACEHOLDER


def get_api_key() -> str:
    key = os.environ.get("FUGLE_API_KEY", "").strip()
    if _valid(key):
        return key
    for path in env_candidates():
        if path.is_file():
            load_dotenv(path, override=True)
            key = os.environ.get("FUGLE_API_KEY", "").strip()
            if _valid(key):
                return key
    raise ConfigError(
        "找不到 FUGLE_API_KEY。請把 .env.example 複製成 .env 並填入富果 API 金鑰，"
        f"或放在 {user_dir() / '.env'}，或設定同名環境變數。"
    )


def save_api_key(key: str) -> Path:
    path = user_dir() / ".env"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"FUGLE_API_KEY={key.strip()}\n", encoding="utf-8")
    os.environ["FUGLE_API_KEY"] = key.strip()
    return path


def ask_api_key() -> str | None:
    """在主控台請使用者貼上金鑰（打包版第一次執行用）。取消或空白回傳 None。"""
    print("第一次使用：請貼上你的富果 API 金鑰後按 Enter（只會存在你這台電腦）。")
    print("直接按 Enter 則用示範資料開啟。")
    try:
        key = input("FUGLE_API_KEY = ").strip()
    except (EOFError, KeyboardInterrupt):
        return None
    if not key:
        return None
    path = save_api_key(key)
    print(f"已儲存到 {path}")
    return key
