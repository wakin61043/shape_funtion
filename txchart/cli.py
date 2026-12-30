"""命令列工具。

    txchart contract                 顯示目前近月合約
    txchart verify --days 5          比對自行合成的 5/10/15/30/60 分 K、日 K 與富果官方 K
    txchart history                  下載（補齊）近兩年 5～240 分 K 與日 K 歷史，列出各週期的筆數與起訖
    txchart product 台積電 F:CDF     搜尋商品並檢查歷史、交易時段、即時連線是否正常
    txchart watch --tf 5             即時顯示指定週期的 K 棒更新
    txchart app                      開啟看盤視窗（--demo 不需金鑰）
    txchart serve                    網頁版伺服器（雲端主機或讓手機連線，需設定 TXCHART_PASSWORD）
    txchart backtest --tf 10         背離組合回測（台指期 K → 00631L 當沖），--demo 不需金鑰
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from datetime import datetime

from .aggregate import resample
from .contracts import DISPLAY_SYMBOL, NEAR_MONTH
from .config import ConfigError, ask_api_key, ask_password, get_api_key, is_frozen
from .fugle_api import FugleGateway
from .history import fetch_history
from .intraday_history import HISTORY_DAYS
from .models import Bar
from .service import MarketDataService, resolve_front_month
from .periods import day_time, minutes_to_daily
from .sessions import TAIPEI, Session, parse_tf, session_of


def _fmt(bar: Bar) -> str:
    return (
        f"{bar.time:%Y-%m-%d %H:%M}  O {bar.open:>8.0f}  H {bar.high:>8.0f}  "
        f"L {bar.low:>8.0f}  C {bar.close:>8.0f}  V {bar.volume:>7.0f}"
    )


def compare(ours: list[Bar], theirs: list[Bar]) -> tuple[int, list[str]]:
    """回傳 (完全一致根數, 差異說明)。"""
    a = {b.time: b for b in ours}
    b = {x.time: x for x in theirs}
    diffs: list[str] = []
    same = 0
    for t in sorted(set(a) | set(b)):
        x, y = a.get(t), b.get(t)
        if x is None:
            diffs.append(f"{t:%m-%d %H:%M} 只有富果有")
        elif y is None:
            diffs.append(f"{t:%m-%d %H:%M} 只有合成有")
        elif (x.open, x.high, x.low, x.close, x.volume) != (y.open, y.high, y.low, y.close, y.volume):
            diffs.append(f"{t:%m-%d %H:%M} 合成 {_fmt(x)[18:]}\n{'':12}富果 {_fmt(y)[18:]}")
        else:
            same += 1
    return same, diffs


def cmd_contract(gw: FugleGateway, args) -> int:
    c = resolve_front_month(gw)
    print(f"商品 {DISPLAY_SYMBOL}（富果歷史 contractMonth={NEAR_MONTH}），目前近月合約：{c.symbol}（最後交易日 {c.end_date}）")
    return 0


def cmd_verify(gw: FugleGateway, args) -> int:
    c = resolve_front_month(gw)
    print(f"{DISPLAY_SYMBOL}（目前近月 {c.symbol}），比對最近 {args.days} 天")
    minutes = fetch_history(gw, args.days, timeframe=1)
    print(f"1 分 K：{len(minutes)} 根")
    ok = True
    official = {}
    for tf in (5, 10, 15, 30, 60):
        ours = resample(minutes, tf)
        theirs = official[tf] = fetch_history(gw, args.days, timeframe=tf)
        same, diffs = compare(ours, theirs)
        print(f"\n[{tf} 分 K] 一致 {same} 根，差異 {len(diffs)} 根（合成 {len(ours)}／富果 {len(theirs)}）")
        for d in diffs[: args.show]:
            print("  " + d)
        ok = ok and not diffs
    # 歷史分 K 只下載 5 分 K、其他週期由它合成：確認與富果官方各週期一致
    for tf in (10, 15, 30, 60):
        same, diffs = compare(resample(official[5], tf), official[tf])
        print(f"\n[{tf} 分 K ← 富果 5 分 K 合成] 一致 {same} 根，差異 {len(diffs)} 根")
        for d in diffs[: args.show]:
            print("  " + d)
        ok = ok and not diffs
    # 日 K：日盤、夜盤分開比對（夜盤可確認富果把夜盤算在哪一天，應為隔天的交易日）
    today = datetime.now(TAIPEI).date()
    start = min(b.time for b in minutes).date() if minutes else today
    for sess, label in ((Session.DAY, "日 K・日盤"), (Session.NIGHT, "日 K・夜盤")):
        part = [b for b in minutes if (w := session_of(b.time)) and w.session is sess]
        ours_map = minutes_to_daily(part, with_night=True)
        theirs_map = {b.time.date(): b for b in gw.historical_candles("TXF", NEAR_MONTH, start, today, "D", sess)}
        both = sorted(set(ours_map) & set(theirs_map))[1:]  # 第一天的夜盤可能沒抓齊，略過
        ours = [ours_map[d] for d in both]
        theirs = [Bar(day_time(d), *(getattr(theirs_map[d], k) for k in ("open", "high", "low", "close", "volume")))
                  for d in both]
        same, diffs = compare(ours, theirs)
        print(f"\n[{label}] 一致 {same} 天，差異 {len(diffs)} 天（共同日期 {len(both)} 天）")
        for d in diffs[: args.show]:
            print("  " + d)
        ok = ok and not diffs and bool(both)
    return 0 if ok else 1


def cmd_history(gw: FugleGateway, args) -> int:
    """下載（補齊）看盤程式用的歷史資料：近兩年 5 分 K（合成 5～240 分 K）與日 K。已下載的月份讀快取。"""
    from .daily_history import load_daily_history
    from .intraday_history import cache_dir, load_intraday_history
    from .store import CandleStore

    print(f"下載近 {args.days} 天的 5 分 K（已下載過的月份用快取，第一次約需兩三分鐘）…")

    def progress(i, n, month, count):
        print(f"  {month:%Y-%m}：{count} 根（{i}/{n}）", flush=True)

    bars5 = load_intraday_history(gw, days=args.days, progress=progress)
    print("下載日 K（2010 年起，已下載過的用快取，並補齊之前漏掉的區間）…")
    regular, night = load_daily_history(gw)
    store = CandleStore()
    store.set_daily_night(True)
    store.set_intraday_history(bars5)
    store.set_daily_history(regular, night)
    print(f"\n快取位置：{cache_dir()}")
    print(f"{'週期':<8}{'根數':>8}  起 ～ 訖")
    for tf in (5, 10, 15, 30, 60, 240, "D"):
        series = store.bars(tf)
        label = f"{tf} 分" if isinstance(tf, int) else "日 K"
        span = f"{series[0].time:%Y-%m-%d %H:%M} ～ {series[-1].time:%Y-%m-%d %H:%M}" if series else "（沒有資料）"
        print(f"{label:<8}{len(series):>8}  {span}")
    missing = _missing_days(bars5, regular)
    if missing:
        print(f"\n注意：有 {len(missing)} 個交易日（日 K 有、5 分 K 沒有）：{', '.join(map(str, missing[:10]))}"
              + ("…" if len(missing) > 10 else ""))
        print("可能是富果查詢太頻繁或暫時失敗，稍後再執行一次 txchart history 會自動補抓。")
        return 1
    print("\n5 分 K 與日 K 的交易日一致，沒有缺漏。")
    return 0


def cmd_product(gw: FugleGateway, args) -> int:
    """逐一檢查商品：交易時段、歷史 K 筆數與起訖、即時連線。確認富果權限與各類商品的資料格式。"""
    from .catalog import Catalog
    from .instruments import parse
    from .service import ProductService

    catalog = None
    ok = True
    for text in args.items:
        try:
            inst = parse(text)
        except ValueError:
            if catalog is None:
                catalog = Catalog(gw)
                print("下載商品清單…")
                catalog.refresh()
                print(f"共 {len(catalog)} 項" + (f"，下載失敗：{'、'.join(catalog.failed)}" if catalog.failed else ""))
            hits = catalog.search(text)["items"]
            print(f"\n搜尋「{text}」：")
            for it in hits[:8]:
                print(f"  {it['id']:<16}{it['name']}（{it['kind_label']}・{it['note']}）")
            if not hits:
                print("  找不到")
                ok = False
                continue
            inst = parse(hits[0]["id"])
        svc = ProductService(gw.api_key, inst, history_days=args.days, gateway=gw)
        print(f"\n[{inst.id}] 載入中…")
        try:
            svc._load_contract()
            regular, night = svc.history.daily()
        except Exception as exc:  # noqa: BLE001
            print(f"  失敗：{exc}")
            ok = False
            svc.stop()
            continue
        time.sleep(3)
        st = svc.status()
        sched = svc.store.schedule
        hours = f"日盤 {sched.day_open:%H:%M}–{sched.day_close:%H:%M}"
        if sched.has_night:
            hours += f"，夜盤 {sched.night_open:%H:%M}–{sched.night_close:%H:%M}"
        minutes = svc.store.bars(1)
        connected = bool(svc._feed and svc._feed.connected)
        print(f"  {st['name']}　{hours}　小數 {st['decimals']} 位　參考價 {st['reference']}")
        print(f"  1 分 K：{len(minutes)} 根；日 K：日盤 {len(regular)} 根、夜盤 {len(night)} 根；即時連線：{'正常' if connected else '沒連上'}")
        for b in minutes[-2:]:
            print(f"    {b.time:%Y-%m-%d %H:%M}  開 {b.open} 高 {b.high} 低 {b.low} 收 {b.close} 量 {b.volume:g}")
        ok = ok and bool(minutes or regular) and connected
        svc.stop()
    return 0 if ok else 1


def _missing_days(bars5: list[Bar], regular: dict) -> list:
    """5 分 K 範圍內，日 K（日盤）有成交、但 5 分 K 沒有任何日盤 K 棒的交易日。"""
    if not bars5:
        return []
    have = {b.time.date() for b in bars5 if (w := session_of(b.time)) and w.session is Session.DAY}
    first, last = bars5[0].time.date(), bars5[-1].time.date()
    return sorted(d for d in regular if first < d < last and d not in have)


def cmd_watch(gw: FugleGateway, args) -> int:
    svc = MarketDataService(get_api_key(), history_days=args.days, gateway=gw)

    def on_bar(tf: int | str, bar: Bar, is_new: bool) -> None:
        if tf == args.tf:
            mark = "新" if is_new else "  "
            print(f"[{datetime.now(TAIPEI):%H:%M:%S}] {mark} {_fmt(bar)}", flush=True)

    svc.store.subscribe(on_bar)
    svc.start()
    for bar in svc.store.bars(args.tf)[-5:]:
        print("   歷史 " + _fmt(bar))
    print(f"監看 {DISPLAY_SYMBOL}（{svc.contract.symbol}） {args.tf}{' 分' if isinstance(args.tf, int) else ''} K，Ctrl+C 結束")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        svc.stop()
    return 0


def _already_serving(port: int) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1) as r:
            return r.status == 200
    except OSError:
        return False


def _products(source, days: int) -> dict:
    """其他商品的開啟方式與商品清單（給 ChartServer）。所有商品共用同一個富果連線設定與查詢額度。"""
    from .demo import DemoCatalog, DemoService

    if isinstance(source, DemoService):
        def open_demo(inst):
            svc = DemoService(history_days=days, inst=inst)
            svc.start()
            return svc

        return {"opener": open_demo, "catalog": DemoCatalog()}

    from .catalog import Catalog
    from .service import ProductService

    def open_product(inst):
        svc = ProductService(source.api_key, inst, history_days=days, gateway=source.gw)
        svc.start_async()
        return svc

    return {"opener": open_product, "catalog": Catalog(source.gw)}


def _paper_path(source):
    """模擬下單帳戶的存檔位置。示範模式的價格是假的，不存檔，也不動到真行情的模擬帳戶。"""
    from .config import user_dir
    from .demo import DemoService

    return None if isinstance(source, DemoService) else user_dir() / "paper.json"


def cmd_app(args) -> int:
    from pathlib import Path

    from .app.launch import KEEP_ACTIVE_FLAGS, open_window
    from .app.server import ChartServer

    # 網頁版已經在背景常駐（例如開機自動啟動）：直接開視窗連過去，不再開第二條富果連線
    if not args.no_window and not args.demo and _already_serving(args.port):
        url = f"http://127.0.0.1:{args.port}/"
        print(f"看盤程式已在背景執行，直接開啟視窗：{url}")
        open_window(url, Path.home() / ".txchart" / "browser-profile", KEEP_ACTIVE_FLAGS)
        return 0

    if args.demo:
        from .demo import DemoService

        source = DemoService(history_days=args.days)
    else:
        try:
            key = get_api_key()
        except ConfigError as exc:
            key = ask_api_key() if is_frozen() else None
            if key is None and not is_frozen():
                print(exc, file=sys.stderr)
                print("沒有金鑰也可以先用 --demo 預覽畫面。", file=sys.stderr)
                return 2
        if key is None:
            from .demo import DemoService

            source = DemoService(history_days=args.days)
        else:
            source = MarketDataService(key, history_days=args.days)

    print("載入資料中…")
    try:
        source.start()
    except Exception as exc:  # noqa: BLE001
        print(f"啟動失敗：{exc}", file=sys.stderr)
        if is_frozen():
            input("按 Enter 關閉視窗…")
        return 1
    server = ChartServer(source, port=args.port, paper_path=_paper_path(source),
                         **_products(source, args.days))
    server.start()
    print(f"看盤程式已啟動：{server.url}（關閉視窗或按 Ctrl+C 結束）")
    chrome, opened = None, time.monotonic()
    if not args.no_window:
        chrome = open_window(server.url, Path.home() / ".txchart" / "browser-profile", KEEP_ACTIVE_FLAGS)
    try:
        while True:
            time.sleep(1)
            if chrome is not None and chrome.poll() is not None:
                # 一開就結束的，是把視窗交給已經開著的 Chrome；開了一陣子才結束，才是視窗都關了
                if time.monotonic() - opened > 10:
                    server.hub.forget_windows()
                chrome = None
            # 視窗全部關閉 10 秒後自動結束；縮到最小、被蓋住或視窗暫時斷線都不結束，富果連線照常保持
            if not args.no_window and server.hub.all_closed():
                print("視窗已關閉，結束程式")
                break
    except KeyboardInterrupt:
        pass
    server.stop()
    source.stop()
    return 0


MIN_PASSWORD = 8


def _lan_addresses() -> list[str]:
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))  # 不會真的送出封包，只是讓系統選出對外網卡
            return [s.getsockname()[0]]
    except OSError:
        return []


def cmd_serve(args) -> int:
    """網頁版：不開視窗、對外開放，給雲端主機或同一個 Wi-Fi 的手機使用。

    富果金鑰只留在這台主機（環境變數或 .env），瀏覽器只拿得到 K 棒與圖層；
    對外開放時一定要有密碼（TXCHART_PASSWORD），否則拒絕啟動。
    """
    import threading

    from .app.server import ChartServer

    key = None
    if not args.demo:
        try:
            key = get_api_key()  # 也會載入 .env，順便讀到裡面的 TXCHART_PASSWORD
        except ConfigError as exc:
            key = ask_api_key() if is_frozen() else None
            if key is None:
                print(exc, file=sys.stderr)
                return 2
    password = os.environ.get("TXCHART_PASSWORD", "").strip()
    if len(password) < MIN_PASSWORD and is_frozen():
        password = ask_password(MIN_PASSWORD) or ""
    # 網頁版是給手機（經由網路、通道）連的，一律要密碼；這台電腦自己開的視窗不用登入
    if len(password) < MIN_PASSWORD:
        print(
            f"網頁版需要至少 {MIN_PASSWORD} 個字的密碼：請設定環境變數 TXCHART_PASSWORD"
            "（或寫在 .env），避免別人看到你的畫面、用掉你的富果額度。",
            file=sys.stderr,
        )
        return 2

    if args.demo:
        from .demo import DemoService

        source = DemoService(history_days=args.days)
    else:
        source = MarketDataService(key, history_days=args.days)

    # 先開伺服器（雲端主機要求盡快開好埠號），資料在背景載入，載完前端會收到 reset 自動重畫
    server = ChartServer(source, host=args.host, port=args.port, password=password or None, fallback_port=False,
                         paper_path=_paper_path(source), **_products(source, args.days))
    server.start()

    def load() -> None:
        delay = 5
        while True:
            try:
                source.start()
                print("資料載入完成", flush=True)
                return
            except Exception as exc:  # noqa: BLE001
                print(f"資料載入失敗：{exc}；{delay} 秒後重試", file=sys.stderr, flush=True)
                time.sleep(delay)
                delay = min(delay * 2, 120)

    threading.Thread(target=load, name="load", daemon=True).start()
    port = server.httpd.server_address[1]
    print(f"網頁版已啟動，埠號 {port}（這個視窗保持開著；Ctrl+C 結束）", flush=True)
    print(f"這台電腦：http://127.0.0.1:{port}/（不用登入）", flush=True)
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        for ip in _lan_addresses():
            print(f"同一個 Wi-Fi 的手機：http://{ip}:{port}/", flush=True)
    if args.window:
        from pathlib import Path

        from .app.launch import KEEP_ACTIVE_FLAGS, open_window

        open_window(f"http://127.0.0.1:{port}/", Path.home() / ".txchart" / "browser-profile", KEEP_ACTIVE_FLAGS)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    server.stop()
    source.stop()
    return 0


def startup_script() -> "Path":
    from pathlib import Path

    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "TXChart-web.bat"


def cmd_startup(args) -> int:
    """在 Windows「啟動」資料夾放一個批次檔：開機登入後自動以最小化視窗執行網頁版。"""
    path = startup_script()
    if args.remove:
        if path.exists():
            path.unlink()
        print("已取消開機自動啟動")
        return 0
    if sys.platform != "win32":
        print("開機自動啟動目前只支援 Windows", file=sys.stderr)
        return 2
    exe = sys.executable if is_frozen() else f'"{sys.executable}" -m txchart'
    target = f'"{exe}"' if is_frozen() else exe
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'@echo off\r\ncd /d "{os.getcwd()}"\r\nstart "TXChart" /min {target} serve\r\n', encoding="utf-8"
    )
    print(f"已設定開機自動啟動：{path}")
    print("取消：同一個指令加上 --remove")
    return 0


def _txchart_home():
    from pathlib import Path

    home = os.environ.get("TXCHART_HOME")
    return Path(home) if home else Path.home() / ".txchart"


def cmd_backtest(args) -> int:
    from datetime import date, timedelta

    from . import backtest as bt

    cfg = bt.Config(
        tf=args.tf, lev=args.lev, etf_sl=args.sl, etf_tp=args.tp, cost=args.cost, rsi_period=args.rsi,
        swing=args.swing, tolerance_atr=args.tolerance, choch_wait=args.choch_wait, oos_frac=args.oos,
        stop_mode=args.stop, target_mode=args.target, target_r=args.target_r, buffer_atr=args.buffer,
        min_rr=args.min_rr, max_cost_frac=args.max_cost, risk_money=args.risk,
    )
    end = date.fromisoformat(args.end) if args.end else date.today()
    start = date.fromisoformat(args.start) if args.start else end - timedelta(days=730)
    if args.demo:
        from .demo import generate_minutes

        print("示範資料（隨機漫步，不代表真實行情），只用來確認程式能跑")
        bars = resample(generate_minutes(datetime.now(TAIPEI), days=min((end - start).days, 120), seed=11), args.tf)
    else:
        try:
            gw = FugleGateway(get_api_key())
        except ConfigError as exc:
            print(exc, file=sys.stderr)
            return 2
        print(f"下載台指期 {args.tf} 分 K：{start} ～ {end}（已下載過的月份會用快取）…")
        bars = bt.load_bars(gw, start, end, args.tf, cache_dir=_txchart_home() / "cache")
    if len(bars) < 200:
        print("資料太少，無法回測", file=sys.stderr)
        return 1
    print()
    if args.grid:
        result = bt.run_grid(bars, cfg)
        print("各組合：扣成本期望值R／毛期望值R（不扣成本）／筆數")
        bt.print_grid(result)
    else:
        result = bt.run(bars, cfg)
        print(cfg.label)
        bt.print_table(result)
    md, trades = bt.write_outputs(result, cfg, _txchart_home() / "backtest")
    print(f"\n報告：{md}\n交易明細：{trades}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="txchart", description="台指期資料層工具")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("contract", help="顯示近月合約")
    p = sub.add_parser("verify", help="比對合成 K 與富果官方 K")
    p.add_argument("--days", type=int, default=5)
    p.add_argument("--show", type=int, default=10, help="每個週期最多列出幾筆差異")
    p = sub.add_parser("history", help="下載（補齊）近兩年 5～240 分 K 與日 K 歷史")
    p.add_argument("--days", type=int, default=HISTORY_DAYS, help=f"分 K 要幾天，預設 {HISTORY_DAYS}（兩年）")
    p = sub.add_parser("product", help="檢查其他商品（股票、ETF、指數、期貨、選擇權、權證）的資料")
    p.add_argument("items", nargs="+", help="名稱、代碼或商品代號（例：台積電、S:2330、F:CDF）")
    p.add_argument("--days", type=int, default=5)
    p = sub.add_parser("watch", help="即時顯示 K 棒")
    p.add_argument("--tf", type=parse_tf, default=5, help="1、5、10、15、30、60、240，或 D、W、M")
    p.add_argument("--days", type=int, default=5)
    p = sub.add_parser("app", help="開啟看盤視窗")
    p.add_argument("--demo", action="store_true", help="用隨機資料預覽，不需要 API 金鑰")
    p.add_argument("--days", type=int, default=10, help="回補幾天的歷史 K")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-window", action="store_true", help="只啟動伺服器，不自動開視窗")
    p = sub.add_parser("serve", help="網頁版伺服器（手機／雲端用，需 TXCHART_PASSWORD）")
    p.add_argument("--demo", action="store_true", help="用隨機資料，不需要 API 金鑰")
    p.add_argument("--days", type=int, default=10, help="回補幾天的歷史 K")
    p.add_argument("--host", default="0.0.0.0", help="預設 0.0.0.0（對外開放）；127.0.0.1 只限本機")
    p.add_argument("--port", type=int, default=int(os.environ.get("PORT") or 8765), help="預設讀環境變數 PORT，否則 8765")
    p.add_argument("--window", action="store_true", help="同時在這台電腦開看盤視窗（關掉視窗伺服器照常運作）")
    p = sub.add_parser("backtest", help="背離組合回測（台指期 K → 00631L 當沖）")
    p.add_argument("--tf", type=int, choices=(5, 10, 15, 30, 60), default=10, help="K 線週期（分），預設 10")
    p.add_argument("--start", help="開始日期 YYYY-MM-DD，預設兩年前")
    p.add_argument("--end", help="結束日期 YYYY-MM-DD，預設今天")
    p.add_argument("--demo", action="store_true", help="用隨機資料確認程式能跑，不需要 API 金鑰")
    p.add_argument("--rsi", type=int, default=14, help="RSI 週期")
    p.add_argument("--swing", type=int, default=3, help="背離轉折左右各幾根")
    p.add_argument("--tolerance", type=float, default=0.25, help="關鍵價位容許（ATR 倍數）")
    p.add_argument("--choch-wait", type=int, default=6, help="CHoCH 最多等幾根")
    p.add_argument("--sl", type=float, default=1.0, help="00631L 停損 %%（含費用）")
    p.add_argument("--tp", type=float, default=2.0, help="00631L 停利 %%（扣費用）")
    p.add_argument("--cost", type=float, default=0.25, help="00631L 一趟來回成本 %%（手續費、證交稅、滑價）")
    p.add_argument("--lev", type=float, default=2.0, help="00631L 對台指期的倍數")
    p.add_argument("--oos", type=float, default=0.3, help="最後多少比例的交易日當樣本外")
    p.add_argument("--stop", choices=("pct", "prev", "sweep", "sr"), default="pct",
                   help="停損：pct 固定百分比、prev 前一根高低、sweep 掃流動性那根、sr 支撐壓力平台")
    p.add_argument("--target", choices=("r", "liq"), default="r", help="停利：r 固定倍數、liq 對面流動性")
    p.add_argument("--target-r", type=float, default=None, help="停利倍數（預設 2，即 --tp ÷ --sl）")
    p.add_argument("--buffer", type=float, default=0.3, help="結構停損外加的緩衝（ATR 倍數）")
    p.add_argument("--min-rr", type=float, default=1.0, help="對面流動性停利至少要幾倍風險才做")
    p.add_argument("--max-cost", type=float, default=None, help="成本超過 1R 的這個比例就不做，例如 0.25")
    p.add_argument("--risk", type=float, default=10_000, help="每筆固定虧損金額（元）")
    p.add_argument("--grid", action="store_true", help="一次比較 4 種停損 × 2 種停利")
    p = sub.add_parser("startup", help="Windows：設定開機自動啟動網頁版（--remove 取消）")
    p.add_argument("--remove", action="store_true")
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        argv = ["app"]  # 雙擊 exe（沒有參數）時直接開看盤視窗
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if args.cmd == "app":
        return cmd_app(args)
    if args.cmd == "serve":
        return cmd_serve(args)
    if args.cmd == "startup":
        return cmd_startup(args)
    if args.cmd == "backtest":
        return cmd_backtest(args)
    try:
        gw = FugleGateway(get_api_key())
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    handlers = {"contract": cmd_contract, "verify": cmd_verify, "watch": cmd_watch, "history": cmd_history,
                "product": cmd_product}
    return handlers[args.cmd](gw, args)


if __name__ == "__main__":
    sys.exit(main())
