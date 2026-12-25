"""把歷史模擬的網頁與行情資料整理成 Android App 的內建檔案（android/app/build-assets/，不進版控）。

    python packaging/android_assets.py --data data.xz   真實行情；data.xz 由 python -m txreplay --pack 產生
    python packaging/android_assets.py --demo           隨機資料，只用來測試

行情資料不能公開散布：--data 做出來的檔案與 APK 只能自己用，不要放進 repo 或 Releases。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from txreplay.data import Dataset, demo_dataset  # noqa: E402
from txreplay.server import SHARED, SHARED_DIR, WEB_DIR  # noqa: E402

APP_WEB = ROOT / "android" / "web"
OUT = ROOT / "android" / "app" / "build-assets"


def app_page(html: str) -> str:
    """電腦版的 index.html 改成 App 版：換掉窄螢幕樣式，加上本機存取與摺疊版面。"""
    for old, new in (
        ('content="width=device-width, initial-scale=1"', 'content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no"'),
        ('<link rel="stylesheet" href="narrow.css">', '<link rel="stylesheet" href="app.css">'),
        ('<script src="/shared/lightweight-charts.js"></script>', '<script src="bridge.js"></script>\n<script src="layout.js"></script>\n<script src="/shared/lightweight-charts.js"></script>'),
    ):
        if html.count(old) != 1:
            raise ValueError(f"index.html 改過了，找不到（或不只一個）：{old}")
        html = html.replace(old, new)
    return html


def build(data: Dataset, out: Path = OUT) -> Path:
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(WEB_DIR, out, ignore=shutil.ignore_patterns("narrow.css", "index.html"))
    shutil.copytree(APP_WEB, out, dirs_exist_ok=True)
    (out / "index.html").write_text(app_page((WEB_DIR / "index.html").read_text(encoding="utf-8")), encoding="utf-8")
    for url, name in SHARED.items():
        target = out / url.lstrip("/")
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(SHARED_DIR / name, target)
    shutil.copyfile(SHARED_DIR / "vendor" / "LIGHTWEIGHT-CHARTS-LICENSE", out / "shared" / "LIGHTWEIGHT-CHARTS-LICENSE")
    (out / "data").mkdir()
    (out / "data" / "info.json").write_text(json.dumps(data.info, ensure_ascii=False), encoding="utf-8")
    (out / "data" / "minutes.bin").write_bytes(data.minutes)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="整理 Android App 的內建檔案")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--data", type=Path, help="python -m txreplay --pack 產生的檔案")
    source.add_argument("--demo", action="store_true", help="用隨機資料")
    args = parser.parse_args()
    data = demo_dataset() if args.demo else Dataset.load(args.data)
    print(f"{build(data)}：{data.count} 根，{data.info['start']} 起{'（隨機資料）' if data.info['demo'] else ''}")


if __name__ == "__main__":
    main()
