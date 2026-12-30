"""本機圖表伺服器（只用標準函式庫）。

- GET /                    看盤頁面
下列有 * 的都可以加 s=商品代號（例 s=S:2330，見 instruments.py），沒給就是台指期。

- GET /api/search?q=台積電[&kind=stock]  搜尋商品（stock、etf、index、future、option、warrant）
- POST /api/open {"s": 商品代號, "c": 視窗代號}  切換商品：開始載入，並立刻釋放這個視窗原本看的商品
- POST /api/bye {"c": 視窗代號}  視窗關閉（連線斷掉但沒有這個通知，表示視窗還在背景，程式不結束）
- GET /api/bars*?tf=5[&limit=3000][&before=秒]  指定週期的 K 棒（tf：1、5、10、15、30、60、240 分，或 D、W、M＝日、週、月）；
                           有 limit 時只回最後 limit 根（before：只取早於這個時間的，往左拖時分批載入），more 表示更早還有
- GET /api/bar_pos*?tf=5&ref=秒&t=秒,秒  繪圖用：各時間落在哪根 K（相對 ref 那根的根數差、該根與下一根時間），
                           給畫在已載入範圍以左的圖形定位
- GET /api/overlays*?tf=5[&until=秒]  分析圖層；until 為畫面右緣 K 棒時間（拖回過去時）
- GET /api/status*         合約、連線狀態
- GET /api/depth*          最佳五檔與最近成交明細
- GET /api/stream*         Server-Sent Events：bars（只含變動的 K 棒）、reset、status、book、trades、tape
- GET/POST /login          網頁版密碼登入（有設定 TXCHART_PASSWORD 時）
- GET /healthz             健康檢查（雲端主機用，不需登入）
- GET /api/paper          模擬下單帳戶（台指期）：部位、委託、成交、損益
- POST /api/paper/order {"side": "buy|sell", "type": "market|limit|stop", "qty", "price", "tp_pts", "sl_pts"}
  POST /api/paper/cancel {"id"}、/close {}、/protect {"tp", "sl"}、/config {"product", "fee", "margin"}、/reset {"capital"}
                           都回傳更新後的帳戶；有變動時推送 paper（整份）與 paper_mark（只有隨價格變的數字）
- GET /api/order/quote?price=30&lots=5&side=long|short   下單匣：總金額、2% 停利價、1% 停損價（含手續費與證交稅）

桌面版只綁 127.0.0.1，外部連不進來；網頁版（txchart serve）對外開放時一定要設密碼。
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections import OrderedDict
from datetime import datetime
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlparse

from ..analysis import MODULES, run as run_analysis
from ..analysis.market import Market
from ..analysis.shapes import Box, HLine, Marker, Polyline, Text
from ..orderbox import quote as order_quote
from ..paper import OrderError, PaperBroker
from ..models import Bar
from ..sessions import ALL_TIMEFRAMES, TAIPEI, parse_tf
from ..settings import SettingsStore
from ..store import CandleStore
from .auth import PUBLIC_PATHS, Auth, is_direct_local, login_page
from .hub import Hub, HubFull, Room

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
TAIPEI_OFFSET = 8 * 3600
FLUSH_INTERVAL = 0.2
ANALYSIS_BARS = 1500  # 分析只看最近這麼多根，避免 1 分 K 太多拖慢
MAX_PAGE = 20000  # /api/bars 單次最多回傳幾根
MAX_BAR_POS = 2000  # /api/bar_pos 單次最多查幾個時間
# 跟商品有關的 API（s=商品代號）
ROOM_PATHS = {"/api/bars", "/api/bar_pos", "/api/overlays", "/api/status", "/api/depth", "/api/stream"}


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


def from_ts(value: int) -> datetime:
    """前端的「台北時間當 UTC」秒數 → 台北時間。"""
    return datetime.fromtimestamp(value - TAIPEI_OFFSET, TAIPEI)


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


def compute_overlays(bars: list[Bar], enabled: list[str], params: dict | None = None,
                     market: Market | None = None) -> dict[str, list[dict]]:
    result = run_analysis(bars[-ANALYSIS_BARS:], enabled, params, market)
    return {k: [shape_to_json(s) for s in v] for k, v in result.items()}


class OverlayCache:
    """同一週期、同一組 K 棒、同一版設定只算一次（多個視窗、重複請求、來回拖曳共用）。"""

    MAX_ENTRIES = 64

    def __init__(self, store: CandleStore, settings: SettingsStore, decimals=lambda: 0):
        """decimals：回傳商品報價的小數位（載入後才知道，所以是函式）。"""
        self.store = store
        self._decimals = decimals
        self.settings = settings
        self._lock = threading.Lock()
        self._cache: OrderedDict[tuple, tuple[tuple, dict]] = OrderedDict()

    def get(self, tf: int | str, until: int | None = None) -> dict[str, list[dict]]:
        # 只取分析需要的最後幾根（歷史分 K 有兩年，不要每次整串複製）
        newest = self.store.tail(tf, 2)  # 倒數第二根是最後一根已完成的 K
        done = self.store.tail(tf, ANALYSIS_BARS + 1, None if until is None else from_ts(until))
        if done and newest and done[-1].time >= newest[-1].time:
            done = done[:-1]  # 最後一根仍在變動，不納入
        done = done[-ANALYSIS_BARS:]
        # 拖到最新一根（或更右邊）就等同即時模式，共用同一份快取
        anchored = bool(done) and len(newest) == 2 and done[-1].time < newest[0].time
        slot = (tf, _ts(done[-1].time) if anchored else None)
        market = Market(self.store.schedule, self._decimals())
        key = (market, done[0].time if done else None, done[-1].time if done else None,
               done[-1].close if done else None, self.settings.version)
        with self._lock:
            hit = self._cache.get(slot)
            if hit and hit[0] == key:
                self._cache.move_to_end(slot)
                return hit[1]
        cfg = self.settings.get()
        data = compute_overlays(done, cfg["enabled"], cfg["params"], market)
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
        self._reset_tfs: set = set()  # 只有這些週期要重載
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._last_status: dict | None = None
        self._book: dict | None = None
        self._new_trades: list[dict] = []
        self._tape_reset = False
        tape = getattr(source, "tape", None)
        if tape is not None:
            tape.subscribe(self._on_tape)
        source.store.subscribe(self._on_bar)
        source.store.subscribe_reset(self._on_reset)
        source.store.subscribe_partial_reset(self._on_partial_reset)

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

    def _on_partial_reset(self, tfs: tuple) -> None:
        with self._lock:
            self._reset_tfs |= set(tfs)
            self._pending = {k: v for k, v in self._pending.items() if k[0] not in tfs}

    def _on_reset(self) -> None:
        with self._lock:
            self._reset = True
            self._pending.clear()

    # 連線管理
    def add_client(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=1000)
        with self._lock:
            self._clients.append(q)
        return q

    def remove_client(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._clients:
                self._clients.remove(q)
                try:
                    q.put_nowait(None)  # 還在推送的連線收到就結束
                except queue.Full:
                    pass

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

    def push(self, event: str, data: Any) -> None:
        self._send(event, data)

    def flush(self) -> None:
        with self._lock:
            reset, self._reset = self._reset, False
            reset_tfs, self._reset_tfs = ([] if reset else [t for t in ALL_TIMEFRAMES if t in self._reset_tfs]), set()
            pending = sorted(self._pending.values(), key=lambda b: (str(b["tf"]), b["time"]))
            self._pending.clear()
            book, self._book = self._book, None
            trades, self._new_trades = self._new_trades, []
            tape_reset, self._tape_reset = self._tape_reset, False
        if reset:
            self._send("reset", {})
        elif reset_tfs:
            self._send("reset", {"tfs": reset_tfs})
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


MAX_BODY = 1024 * 1024  # 手機記住的整份設定（含各商品的繪圖）補回時會比較大


def make_handler(hub: Hub, settings: SettingsStore, auth: Auth | None = None, catalog=None,
                 paper: PaperBroker | None = None):
    auth = auth or Auth(None)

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
            if url.path == "/api/search":
                q = parse_qs(url.query)
                if catalog is None:
                    return self._json({"items": [], "total": 0, "ready": True, "loading": False, "failed": []})
                return self._json(catalog.search(q.get("q", [""])[0][:60], q.get("kind", [""])[0]))
            if url.path in ROOM_PATHS:
                q = parse_qs(url.query)
                try:
                    room = hub.get(q.get("s", [""])[0])
                except HubFull as exc:
                    return self._json({"error": str(exc)}, HTTPStatus.CONFLICT)
                except ValueError as exc:
                    return self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                source = room.source
            if url.path == "/api/bars":
                try:
                    tf = parse_tf(q.get("tf", ["5"])[0])
                    limit = int(q["limit"][0]) if q.get("limit", [""])[0] else None
                    before = from_ts(int(q["before"][0])) if q.get("before", [""])[0] else None
                    if limit is None:
                        bars, more = source.store.bars(tf), False
                    else:
                        bars, more = source.store.page(tf, min(max(limit, 1), MAX_PAGE), before)
                except (ValueError, KeyError):
                    return self._json({"error": "tf 必須是 1、5、10、15、30、60、240、D、W 或 M"}, HTTPStatus.BAD_REQUEST)
                return self._json({"tf": tf, "bars": [bar_to_json(b) for b in bars], "more": more})
            if url.path == "/api/bar_pos":
                try:
                    tf = parse_tf(q.get("tf", ["5"])[0])
                    ref = from_ts(int(q["ref"][0]))
                    ts = [int(v) for v in q.get("t", [""])[0].split(",") if v][:MAX_BAR_POS]
                    found = source.store.locate(tf, ref, [from_ts(v) for v in ts])
                except (ValueError, KeyError):
                    return self._json({"error": "參數錯誤"}, HTTPStatus.BAD_REQUEST)
                pos = [None if f is None else [f[0], _ts(f[1]), _ts(f[2])] for f in found]
                return self._json({"tf": tf, "ref": int(q["ref"][0]), "t": ts, "pos": pos})
            if url.path == "/api/overlays":
                try:
                    tf = parse_tf(q.get("tf", ["5"])[0])
                    until = int(q["until"][0]) if q.get("until", [""])[0] else None
                    data = room.overlays.get(tf, until)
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
                return self._stream(room, q.get("c", [""])[0][:40], q.get("p", [""])[0][:40])
            if url.path == "/api/paper" and paper is not None:
                return self._json(paper.state())
            if url.path == "/api/order/quote":
                q = parse_qs(url.query)
                try:
                    return self._json(order_quote(q.get("price", [""])[0], q.get("lots", [""])[0], q.get("side", ["long"])[0]))
                except (ValueError, TypeError):
                    return self._json({"error": "請輸入正確的價格與張數"}, HTTPStatus.BAD_REQUEST)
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
                for room in hub.rooms():
                    room.source.store.set_daily_night(result["daily_night"])  # 有變才會重算日週月 K
                return self._json(result)
            if url.path == "/api/bye":
                hub.bye(str(body.get("c", ""))[:40] if isinstance(body, dict) else "")
                return self._json({"ok": True})
            if url.path == "/api/open":
                body = body if isinstance(body, dict) else {}
                hub.leave(str(body.get("c", ""))[:40])
                try:
                    return self._json(hub.get(str(body.get("s", ""))).source.status())
                except HubFull as exc:
                    return self._json({"error": str(exc)}, HTTPStatus.CONFLICT)
                except ValueError as exc:
                    return self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if url.path.startswith("/api/paper/") and paper is not None:
                return self._paper(url.path.removeprefix("/api/paper/"), body if isinstance(body, dict) else {})
            if url.path == "/api/settings/reset":
                return self._json(settings.reset_module(str(body.get("module", ""))))
            return self._json({"error": "找不到"}, HTTPStatus.NOT_FOUND)

        def _paper(self, action: str, body: dict) -> None:
            get = body.get
            try:
                if action == "order":
                    out = paper.order(get("side"), get("type"), get("qty"), get("price"), get("tp_pts"), get("sl_pts"))
                elif action == "cancel":
                    out = paper.cancel(get("id"))
                elif action == "close":
                    out = paper.close()
                elif action == "protect":
                    out = paper.protect(get("tp"), get("sl"))
                elif action == "config":
                    out = paper.configure(get("product"), get("fee"), get("margin"))
                elif action == "reset":
                    out = paper.reset(get("capital"))
                else:
                    return self._json({"error": "找不到"}, HTTPStatus.NOT_FOUND)
            except OrderError as exc:
                return self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return self._json(out)

        def _stream(self, room: Room, viewer: str, previous: str = "") -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")  # 雲端反向代理不要緩衝
            self.end_headers()
            q = hub.join(room, viewer, is_direct_local(self.client_address[0], self.headers), previous)
            try:
                first = f"event: status\ndata: {json.dumps(room.source.status(), ensure_ascii=False)}\n\n"
                self.wfile.write(first.encode())
                self.wfile.flush()
                while True:
                    try:
                        msg = q.get(timeout=15)
                    except queue.Empty:
                        msg = b": keep-alive\n\n"
                    if msg is None:  # 這個視窗改看別的商品
                        self.close_connection = True
                        return
                    self.wfile.write(msg)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            finally:
                hub.drop(room, q)

    return Handler


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128  # 預設 5：視窗重新連線、同時送出好幾個請求時，Windows 會直接拒絕排不進去的


class ChartServer:
    def __init__(
        self,
        source: DataSource,
        host: str = "127.0.0.1",
        port: int = 8765,
        settings: SettingsStore | None = None,
        password: str | None = None,
        fallback_port: bool = True,
        opener=None,
        catalog=None,
        paper_path: Path | None = None,
    ):
        """paper_path：模擬下單帳戶的存檔，沒給就只留在記憶體（示範模式）。opener(Instrument)：開啟其他商品的資料來源；catalog：商品清單（搜尋用）。都沒給就只能看台指期。"""
        self.source = source
        self.settings = settings or SettingsStore()
        self.catalog = catalog
        self.hub = Hub(source, self.settings, self._make_room, opener)
        source.store.set_daily_night(self.settings.get()["daily_night"])
        self.auth = Auth(password)
        self.paper = PaperBroker(source, paper_path)
        self.paper.subscribe(self._push_paper)
        handler = make_handler(self.hub, self.settings, self.auth, catalog, self.paper)
        try:
            self.httpd = _HTTPServer((host, port), handler)
        except OSError:
            if not fallback_port:
                raise
            log.warning("埠號 %d 已被占用，改用隨機埠號", port)
            self.httpd = _HTTPServer((host, 0), handler)

    def _push_paper(self, event: str, data: dict) -> None:
        for room in self.hub.rooms():  # 看別的商品時，模擬部位的損益也要更新
            room.broadcaster.push(event, data)

    def _make_room(self, sid: str, source) -> Room:
        overlays = OverlayCache(source.store, self.settings, lambda: source.status().get("decimals", 0))
        return Room(sid, source, Broadcaster(source), overlays)

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}/"

    def start(self) -> None:
        self.hub.start()
        self.paper.start()
        if self.catalog is not None:
            self.catalog.ensure()
        threading.Thread(target=self.httpd.serve_forever, name="http", daemon=True).start()

    def stop(self) -> None:
        self.paper.stop()
        self.hub.stop()
        self.httpd.shutdown()
