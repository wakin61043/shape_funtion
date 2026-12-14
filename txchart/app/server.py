"""本機圖表伺服器（只用標準函式庫）。

- GET /                    看盤頁面
- GET /api/bars?tf=5       指定週期全部 K 棒（tf：1、5、10、15、60 分，或 D、W、M＝日、週、月）
- GET /api/overlays?tf=5[&until=秒]  分析圖層；until 為畫面右緣 K 棒時間（拖回過去時）
- GET /api/status          合約、連線狀態
- GET /api/depth           最佳五檔與最近成交明細
- GET /api/stream          Server-Sent Events：bars（只含變動的 K 棒）、reset、status、book、trades、tape
- GET/POST /login          網頁版密碼登入（有設定 TXCHART_PASSWORD 時）
- GET /healthz             健康檢查（雲端主機用，不需登入）
- /api/order/...           下單匣（00631L 當沖紀律）：GET state、journal、export.csv；POST plan、config、day、enter、exit、delete

桌面版只綁 127.0.0.1，外部連不進來；網頁版（txchart serve）對外開放時一定要設密碼。
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections import OrderedDict
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlparse

from ..analysis import MODULES, run as run_analysis
from ..analysis.shapes import Box, HLine, Marker, Polyline, Text
from ..discipline import DisciplineStore
from ..models import Bar
from ..sessions import PERIODS, parse_tf
from ..settings import SettingsStore
from ..store import CandleStore
from .auth import PUBLIC_PATHS, Auth, is_direct_local, login_page

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
TAIPEI_OFFSET = 8 * 3600
FLUSH_INTERVAL = 0.2
ANALYSIS_BARS = 1500  # 分析只看最近這麼多根，避免 1 分 K 太多拖慢


class DataSource(Protocol):
    store: CandleStore

    def status(self) -> dict: ...


def bar_to_json(bar: Bar) -> dict[str, Any]:
    """Lightweight Charts 以 UTC 顯示時間，這裡先加 8 小時讓座標軸顯示台北時間。"""
    return {
        "time": int(bar.time.timestamp()) + TAIPEI_OFFSET,
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "volume": bar.volume,
    }


def _ts(dt) -> int | None:
    return None if dt is None else int(dt.timestamp()) + TAIPEI_OFFSET


def shape_to_json(shape) -> dict[str, Any]:
    if isinstance(shape, Box):
        return {"kind": "box", "start": _ts(shape.start), "end": _ts(shape.end), "top": shape.top,
                "bottom": shape.bottom, "style": shape.style, "label": shape.label, "faded": shape.faded}
    if isinstance(shape, HLine):
        return {"kind": "hline", "start": _ts(shape.start), "end": _ts(shape.end), "price": shape.price,
                "style": shape.style, "label": shape.label, "dashed": shape.dashed}
    if isinstance(shape, Polyline):
        return {"kind": "polyline", "points": [[_ts(t), p] for t, p in shape.points], "style": shape.style,
                "label": shape.label, "dashed": shape.dashed}
    if isinstance(shape, Marker):
        return {"kind": "marker", "time": _ts(shape.time), "price": shape.price, "above": shape.above,
                "style": shape.style, "text": shape.text}
    if isinstance(shape, Text):
        return {"kind": "text", "time": _ts(shape.time), "price": shape.price, "text": shape.text,
                "style": shape.style, "above": shape.above}
    raise TypeError(type(shape))


def completed_bars(series: list[Bar], until: int | None = None) -> list[Bar]:
    """已完成的 K 棒（最後一根仍在變動，不納入，避免圖形一直跳）。

    until（與前端相同的「台北時間當 UTC」秒數）表示使用者把圖拖回過去：只取到畫面右緣那根為止，
    圖層就像當時即時看盤一樣，從那個時間點往回分析。
    """
    done = series[:-1]
    if until is not None:
        done = [b for b in done if _ts(b.time) <= until]
    return done


def compute_overlays(bars: list[Bar], enabled: list[str], params: dict | None = None) -> dict[str, list[dict]]:
    result = run_analysis(bars[-ANALYSIS_BARS:], enabled, params)
    return {k: [shape_to_json(s) for s in v] for k, v in result.items()}


class OverlayCache:
    """同一週期、同一組 K 棒、同一版設定只算一次（多個視窗、重複請求、來回拖曳共用）。"""

    MAX_ENTRIES = 64

    def __init__(self, store: CandleStore, settings: SettingsStore):
        self.store = store
        self.settings = settings
        self._lock = threading.Lock()
        self._cache: OrderedDict[tuple, tuple[tuple, dict]] = OrderedDict()

    def get(self, tf: int | str, until: int | None = None) -> dict[str, list[dict]]:
        series = self.store.bars(tf)
        done = completed_bars(series, until)
        # 拖到最新一根（或更右邊）就等同即時模式，共用同一份快取
        anchored = len(done) < len(series) - 1
        slot = (tf, _ts(done[-1].time) if anchored and done else None)
        key = (len(done), done[-1].time if done else None, done[-1].close if done else None, self.settings.version)
        with self._lock:
            hit = self._cache.get(slot)
            if hit and hit[0] == key:
                self._cache.move_to_end(slot)
                return hit[1]
        cfg = self.settings.get()
        data = compute_overlays(done, cfg["enabled"], cfg["params"])
        with self._lock:
            self._cache[slot] = (key, data)
            self._cache.move_to_end(slot)
            while len(self._cache) > self.MAX_ENTRIES:
                self._cache.popitem(last=False)
        return data


class Broadcaster:
    """收集 K 棒變動，每 0.2 秒合併成一則 SSE 推給所有視窗。"""

    def __init__(self, source: DataSource):
        self.source = source
        self._clients: list[queue.Queue] = []
        self._pending: dict[tuple[int | str, int], dict] = {}
        self._reset = False
        self._period_reset = False  # 只有日週月 K 要重載
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._last_status: dict | None = None
        self.last_client_seen = time.monotonic()
        self.had_client = False
        self._book: dict | None = None
        self._new_trades: list[dict] = []
        self._tape_reset = False
        tape = getattr(source, "tape", None)
        if tape is not None:
            tape.subscribe(self._on_tape)
        source.store.subscribe(self._on_bar)
        source.store.subscribe_reset(self._on_reset)
        source.store.subscribe_period_reset(self._on_period_reset)

    # store 回呼（在資料執行緒）
    def _on_bar(self, tf: int | str, bar: Bar, is_new: bool) -> None:
        payload = bar_to_json(bar)
        with self._lock:
            self._pending[(tf, payload["time"])] = {"tf": tf, **payload}

    def _on_tape(self, kind: str, payload) -> None:
        with self._lock:
            if kind == "book":
                self._book = payload
            elif kind == "trade":
                self._new_trades.append(payload)
                del self._new_trades[:-100]
            elif kind == "reset":
                self._tape_reset = True
                self._new_trades.clear()

    def _on_period_reset(self) -> None:
        with self._lock:
            self._period_reset = True
            self._pending = {k: v for k, v in self._pending.items() if k[0] not in PERIODS}

    def _on_reset(self) -> None:
        with self._lock:
            self._reset = True
            self._pending.clear()

    # 連線管理
    def add_client(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=1000)
        with self._lock:
            self._clients.append(q)
            self.had_client = True
        return q

    def remove_client(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._clients:
                self._clients.remove(q)
            self.last_client_seen = time.monotonic()

    @property
    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)

    def _send(self, event: str, data: Any) -> None:
        msg = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()
        with self._lock:
            clients = list(self._clients)
        for q in clients:
            try:
                q.put_nowait(msg)
            except queue.Full:
                log.warning("前端跟不上推送，丟棄一則訊息")

    def flush(self) -> None:
        with self._lock:
            reset, self._reset = self._reset, False
            period_reset, self._period_reset = self._period_reset and not reset, False
            pending = sorted(self._pending.values(), key=lambda b: (str(b["tf"]), b["time"]))
            self._pending.clear()
            book, self._book = self._book, None
            trades, self._new_trades = self._new_trades, []
            tape_reset, self._tape_reset = self._tape_reset, False
        if reset:
            self._send("reset", {})
        elif period_reset:
            self._send("reset", {"tfs": list(PERIODS)})
        if pending:
            self._send("bars", pending)
        if tape_reset:
            self._send("tape", {})  # 成交明細整批換過：前端重抓 /api/depth
        elif trades:
            self._send("trades", trades)  # 舊→新
        if book is not None:
            self._send("book", book)
        status = self.source.status()
        if status != self._last_status:
            self._last_status = status
            self._send("status", status)

    def run(self) -> None:
        while not self._stop.wait(FLUSH_INTERVAL):
            try:
                self.flush()
            except Exception:  # noqa: BLE001
                log.exception("推送失敗")

    def stop(self) -> None:
        self._stop.set()


MAX_BODY = 64 * 1024


def make_handler(
    source: DataSource,
    broadcaster: Broadcaster,
    settings: SettingsStore,
    overlays: OverlayCache,
    auth: Auth | None = None,
    discipline: DisciplineStore | None = None,
):
    auth = auth or Auth(None)
    discipline = discipline or DisciplineStore()

    class Handler(SimpleHTTPRequestHandler):
        extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".webmanifest": "application/manifest+json"}

        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(WEB_DIR), **kwargs)

        def log_message(self, fmt, *args):  # 不要洗版
            log.debug("%s - " + fmt, self.address_string(), *args)

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

        def _json(self, data: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
            body = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _html(self, body: bytes, status: HTTPStatus = HTTPStatus.OK, cookie: str | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(body)

        def _redirect(self, where: str, cookie: str | None = None) -> None:
            self.send_response(HTTPStatus.SEE_OTHER)
            self.send_header("Location", where)
            self.send_header("Content-Length", "0")
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()

        def _gate(self, path: str) -> bool:
            """未登入時擋下：API 回 401，頁面導向登入頁。回傳 True 表示已處理（被擋）。"""
            if path in PUBLIC_PATHS or not auth.enabled or is_direct_local(self.client_address[0], self.headers):
                return False
            if auth.check_cookie(self.headers.get("Cookie")):
                return False
            if path.startswith("/api/"):
                self._json({"error": "請先登入"}, HTTPStatus.UNAUTHORIZED)
            else:
                self._redirect("/login")
            return True

        def _login(self) -> None:
            length = min(int(self.headers.get("Content-Length") or 0), 4096)
            form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
            if not auth.enabled:
                return self._redirect("/")
            if auth.check_password(form.get("password", [""])[0]):
                secure = self.headers.get("X-Forwarded-Proto", "") == "https"
                return self._redirect("/", cookie=auth.set_cookie_header(secure))
            return self._html(login_page("密碼錯誤"), HTTPStatus.UNAUTHORIZED)

        def do_HEAD(self):  # noqa: N802
            if self._gate(urlparse(self.path).path):
                return
            super().do_HEAD()

        def do_GET(self):  # noqa: N802
            url = urlparse(self.path)
            if url.path == "/healthz":
                return self._json({"ok": True})
            if url.path == "/login":
                return self._html(login_page()) if auth.enabled else self._redirect("/")
            if self._gate(url.path):
                return
            if url.path == "/api/bars":
                try:
                    tf = parse_tf(parse_qs(url.query).get("tf", ["5"])[0])
                    bars = source.store.bars(tf)
                except (ValueError, KeyError):
                    return self._json({"error": "tf 必須是 1、5、10、15、60、D、W 或 M"}, HTTPStatus.BAD_REQUEST)
                return self._json({"tf": tf, "bars": [bar_to_json(b) for b in bars]})
            if url.path == "/api/overlays":
                try:
                    q = parse_qs(url.query)
                    tf = parse_tf(q.get("tf", ["5"])[0])
                    until = int(q["until"][0]) if q.get("until", [""])[0] else None
                    data = overlays.get(tf, until)
                except (ValueError, KeyError):
                    return self._json({"error": "參數錯誤"}, HTTPStatus.BAD_REQUEST)
                return self._json({"tf": tf, "until": until, "overlays": data})
            if url.path == "/api/modules":
                return self._json([m.describe() for m in MODULES.values()])
            if url.path == "/api/settings":
                # fresh：主機上還沒有存過設定（雲端主機重啟後會這樣），前端可用手機上記住的設定補回
                return self._json({**settings.get(), "fresh": settings.fresh})
            if url.path == "/api/status":
                return self._json(source.status())
            if url.path == "/api/depth":
                tape = getattr(source, "tape", None)
                return self._json(tape.snapshot() if tape is not None else {"book": None, "trades": []})
            if url.path == "/api/stream":
                return self._stream()
            if url.path == "/api/order/state":
                return self._json(discipline.state())
            if url.path == "/api/order/journal":
                return self._json(discipline.journal(parse_qs(url.query).get("scope", ["month"])[0]))
            if url.path == "/api/order/export.csv":
                body = discipline.csv().encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="00631L_journal.csv"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return None
            return super().do_GET()

        def do_POST(self):  # noqa: N802
            url = urlparse(self.path)
            if url.path == "/login":
                return self._login()
            if self._gate(url.path):
                return
            # 只接受 JSON，瀏覽器跨站送不了（需要 CORS 預檢，而我們不回應），避免其他網頁改設定
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                return self._json({"error": "需要 application/json"}, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                return self._json({"error": "內容過大"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._json({"error": "JSON 格式錯誤"}, HTTPStatus.BAD_REQUEST)
            if url.path == "/api/settings":
                result = settings.update(body if isinstance(body, dict) else {})
                source.store.set_daily_night(result["daily_night"])  # 有變才會重算日週月 K
                return self._json(result)
            if url.path == "/api/settings/reset":
                return self._json(settings.reset_module(str(body.get("module", ""))))
            if url.path.startswith("/api/order/"):
                return self._order(url.path.removeprefix("/api/order/"), body if isinstance(body, dict) else {})
            return self._json({"error": "找不到"}, HTTPStatus.NOT_FOUND)

        def _order(self, action: str, body: dict) -> None:
            actions = {
                "plan": discipline.gate,
                "config": discipline.update_cfg,
                "day": discipline.save_day,
                "enter": discipline.enter,
                "exit": discipline.exit,
                "delete": lambda b: discipline.delete(str(b.get("id", ""))),
            }
            if action not in actions:
                return self._json({"error": "找不到"}, HTTPStatus.NOT_FOUND)
            try:
                return self._json(actions[action](body))
            except ValueError as exc:
                return self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except OSError:
                return self._json({"error": "紀錄存檔失敗，請檢查磁碟空間或權限"}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def _stream(self) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")  # 雲端反向代理不要緩衝
            self.end_headers()
            q = broadcaster.add_client()
            try:
                first = f"event: status\ndata: {json.dumps(source.status(), ensure_ascii=False)}\n\n"
                self.wfile.write(first.encode())
                self.wfile.flush()
                while True:
                    try:
                        msg = q.get(timeout=15)
                    except queue.Empty:
                        msg = b": keep-alive\n\n"
                    self.wfile.write(msg)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            finally:
                broadcaster.remove_client(q)

    return Handler


class ChartServer:
    def __init__(
        self,
        source: DataSource,
        host: str = "127.0.0.1",
        port: int = 8765,
        settings: SettingsStore | None = None,
        password: str | None = None,
        fallback_port: bool = True,
        discipline: DisciplineStore | None = None,
    ):
        self.source = source
        self.settings = settings or SettingsStore()
        self.discipline = discipline or DisciplineStore()
        self.broadcaster = Broadcaster(source)
        self.overlays = OverlayCache(source.store, self.settings)
        source.store.set_daily_night(self.settings.get()["daily_night"])
        self.auth = Auth(password)
        handler = make_handler(source, self.broadcaster, self.settings, self.overlays, self.auth, self.discipline)
        try:
            self.httpd = ThreadingHTTPServer((host, port), handler)
        except OSError:
            if not fallback_port:
                raise
            log.warning("埠號 %d 已被占用，改用隨機埠號", port)
            self.httpd = ThreadingHTTPServer((host, 0), handler)
        self.httpd.daemon_threads = True

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}/"

    def start(self) -> None:
        threading.Thread(target=self.broadcaster.run, name="sse-flush", daemon=True).start()
        threading.Thread(target=self.httpd.serve_forever, name="http", daemon=True).start()

    def stop(self) -> None:
        self.broadcaster.stop()
        self.httpd.shutdown()
