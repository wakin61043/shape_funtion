"""台指期歷史模擬交易。

    python -m txreplay              開啟模擬交易視窗（第一次會下載近三年 1 分 K，約需兩三分鐘）
    python -m txreplay --demo       用隨機資料預覽，不需要金鑰
    python -m txreplay --check      只下載並檢查資料，列出各月份的根數
    python -m txreplay --pack 檔案  把資料存成一個檔案，打包「內建資料版」用
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import urllib.request
from pathlib import Path

from txchart.config import ConfigError, ask_api_key, get_api_key, is_frozen, user_dir

from .data import BUNDLE, YEARS, Dataset, Loader, demo_dataset, load_dataset
from .saves import SaveStore
from .server import ReplayServer

PORT = 8777


def _running(port: int) -> bool:
    """模擬交易已經開著：直接再開一個視窗連過去就好。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1) as r:
            return json.load(r).get("app") == "txreplay"
    except (OSError, ValueError, AttributeError):
        return False


def _gateway(demo: bool):
    """富果連線；沒有金鑰（使用者直接按 Enter）時回傳 None，用隨機資料。"""
    if demo:
        return None
    from txchart.fugle_api import FugleGateway

    try:
        key = get_api_key()
    except ConfigError:
        if not is_frozen():
            raise
        key = ask_api_key()
    return FugleGateway(key) if key else None


def check(gw, years: int, pack: Path | None = None) -> int:
    from array import array
    from collections import Counter
    from datetime import datetime, timedelta

    data = load_dataset(gw, years, progress=lambda i, n, label: print(f"  {i}/{n} {label}", flush=True))
    minutes = array("i")
    minutes.frombytes(data.minutes[: data.count * 4])
    when = [datetime(1970, 1, 1) + timedelta(minutes=t) for t in minutes]
    for month, count in sorted(Counter(f"{t:%Y-%m}" for t in when).items()):
        note = "（只有 5 分 K）" if month in data.info["coarse"] else ""
        print(f"{month}  {count:>6} 根{note}")
    print(f"共 {data.count} 根" + (f"，{when[0]} ～ {when[-1]}" if when else ""))
    if data.info["missing"]:
        print("沒有資料的月份：" + "、".join(data.info["missing"]))
    ok = bool(data.count) and not data.info["missing"]
    if pack and ok:
        data.save(pack)
        print(f"已存成 {pack}（{pack.stat().st_size / 1e6:.1f} MB）")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="txreplay", description="台指期歷史模擬交易")
    parser.add_argument("--demo", action="store_true", help="用隨機資料預覽，不需要 API 金鑰")
    parser.add_argument("--check", action="store_true", help="只下載並檢查資料，不開視窗")
    parser.add_argument("--pack", type=Path, metavar="檔案", help="檢查資料並存成一個檔案，打包內建資料版用")
    parser.add_argument("--years", type=int, choices=range(1, 7), default=YEARS, help=f"要幾年的資料，預設 {YEARS}")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--no-window", action="store_true", help="只啟動伺服器，不自動開視窗")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(message)s")

    from txchart.app.launch import open_window

    profile = user_dir() / "replay-profile"
    if not args.no_window and not (args.check or args.pack) and _running(args.port):
        open_window(f"http://127.0.0.1:{args.port}/", profile)
        return 0
    bundled = BUNDLE.is_file() and not (args.demo or args.check or args.pack)
    try:
        gw = None if bundled else _gateway(args.demo)
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        print("沒有金鑰也可以先用 --demo 預覽畫面。", file=sys.stderr)
        return 2
    if args.check or args.pack:
        if gw is None:
            print("需要富果金鑰", file=sys.stderr)
            return 2
        return check(gw, args.years, args.pack)

    if bundled:
        loader = Loader(lambda progress: Dataset.load(BUNDLE))
    elif gw is None:
        loader = Loader(lambda progress: demo_dataset())
    else:
        loader = Loader(lambda progress: load_dataset(gw, args.years, progress=progress))
    loader.start()
    server = ReplayServer(loader, SaveStore(None if gw is None and not bundled else user_dir() / "replay"), port=args.port)
    server.start()
    print(f"歷史模擬交易已啟動：{server.url}（關閉視窗或按 Ctrl+C 結束）", flush=True)
    if not args.no_window:
        open_window(server.url, profile)
    try:
        while args.no_window or not server.windows.all_closed():
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    server.stop()
    return 0
