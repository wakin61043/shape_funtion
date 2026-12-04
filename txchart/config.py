"""設定讀取：API 金鑰只從環境變數或 .env 讀，不寫進程式碼。"""

from __future__ import annotations

import os

from dotenv import load_dotenv


class ConfigError(RuntimeError):
    pass


def get_api_key() -> str:
    load_dotenv()
    key = os.environ.get("FUGLE_API_KEY", "").strip()
    if not key or key == "your-api-key-here":
        raise ConfigError(
            "找不到 FUGLE_API_KEY。請把 .env.example 複製成 .env 並填入富果 API 金鑰，"
            "或設定同名環境變數。"
        )
    return key
