"""模擬交易的本機伺服器：只對這台電腦（127.0.0.1）開放。

伺服器只提供網頁、歷史 K 棒與存檔；播放、撮合、指標都在瀏覽器執行（web/core.js），快轉時才不會卡在網路。
"""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import txchart

from .data import Loader
from .saves import SaveStore

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).resolve().parent / "web"
# 與看盤程式共用的檔案
SHARED_DIR = Path(txchart.__file__).resolve().parent / "web"
SHARED = {
    "/shared/theme.css": "theme.css",
    "/shared/trend-calc.js": "trend-calc.js",
    "/shared/draw.js": "draw.js",
    "/shared/draw.css": "draw.css",
    "/shared/lightweight-charts.js": "vendor/lightweight-charts.standalone.production.js",
    "/shared/icon.png": "icons/icon-192.png",
}
MAX_BODY = 32 * 1024 * 1024
LOCAL_HOSTS = {"127.0.0.1", "localhost"}


class Windows:
    """開著的視窗數（每個視窗掛一條長連線）：全部關掉後程式自動結束。"""

    def __init__(self):
        self._lock = threading.Lock()
        self.count = 0
        self.seen = False
        self.last = time.monotonic()

    def change(self, delta: int) -> None:
        with self._lock:
            self.count += delta
            self.seen = True
            self.last = time.monotonic()

    def all_closed(self, seconds: float = 10) -> bool:
        with self._lock:
            return self.seen and self.count == 0 and time.monotonic() - self.last > seconds


def make_handler(loader: Loader, saves: SaveStore, windows: Windows, stop: threading.Event):
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(WEB_DIR), **kwargs)

        def log_message(self, fmt, *args):
            log.debug("%s - " + fmt, self.address_string(), *args)

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

        def _send(self, body: bytes, kind: str, status: HTTPStatus = HTTPStatus.OK) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data, status: HTTPStatus = HTTPStatus.OK) -> None:
            self._send(json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8", status)

        def _local(self) -> bool:
            """只接受用本機網址開的頁面，避免其他網站把網域指到 127.0.0.1 來讀寫存檔。"""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            if host in LOCAL_HOSTS:
                return True
            self._json({"error": "只能在這台電腦使用"}, HTTPStatus.FORBIDDEN)
            return False

        def do_GET(self):  # noqa: N802
            if not self._local():
                return
            path = urlparse(self.path).path
            if path == "/healthz":
                return self._json({"app": "txreplay"})
            if path == "/api/status":
                return self._json(loader.status())
            if path in ("/api/data", "/api/minutes"):
                data = loader.dataset
                if data is None:
                    return self._json({"error": "資料還在載入"}, HTTPStatus.CONFLICT)
                if path == "/api/data":
                    return self._json(data.info)
                return self._send(data.minutes, "application/octet-stream")
            if path == "/api/prefs":
                return self._json(saves.prefs())
            if path == "/api/sessions":
                return self._json(saves.list())
            if path.startswith("/api/sessions/"):
                data = saves.get(path.removeprefix("/api/sessions/"))
                return self._json(data) if data else self._json({"error": "找不到這場模擬"}, HTTPStatus.NOT_FOUND)
            if path == "/api/alive":
                return self._alive()
            if path in SHARED:
                file = SHARED_DIR / SHARED[path]
                return self._send(file.read_bytes(), self.guess_type(str(file)))
            return super().do_GET()

        def do_HEAD(self):  # noqa: N802
            if self._local():
                super().do_HEAD()

        def do_POST(self):  # noqa: N802
            if not self._local():
                return
            # 只接受 JSON：其他網站的跨站請求需要 CORS 預檢，而我們不回應
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                return self._json({"error": "需要 application/json"}, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                return self._json({"error": "內容過大"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._json({"error": "JSON 格式錯誤"}, HTTPStatus.BAD_REQUEST)
            if not isinstance(body, dict):
                return self._json({"error": "格式錯誤"}, HTTPStatus.BAD_REQUEST)
            path = urlparse(self.path).path
            try:
                if path == "/api/prefs":
                    saves.save_prefs(body)
                elif path.startswith("/api/sessions/") and path.endswith("/delete"):
                    saves.delete(path.removeprefix("/api/sessions/").removesuffix("/delete"))
                elif path.startswith("/api/sessions/"):
                    saves.put(path.removeprefix("/api/sessions/"), body)
                else:
                    return self._json({"error": "找不到"}, HTTPStatus.NOT_FOUND)
            except ValueError:
                return self._json({"error": "代號不正確"}, HTTPStatus.BAD_REQUEST)
            except OSError as exc:
                log.exception("存檔失敗")
                return self._json({"error": f"存檔失敗：{exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return self._json({"ok": True})

        def _alive(self) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.close_connection = True
            windows.change(1)
            try:
                while not stop.is_set():
                    self.wfile.write(b": alive\n\n")
                    self.wfile.flush()
                    stop.wait(2)
            except OSError:
                pass
            finally:
                windows.change(-1)

    return Handler


class HTTPServer(ThreadingHTTPServer):
    # 預設只排 5 個連線。剛啟動時主程式忙著讀歷史資料，來不及接，Windows 會直接拒絕多出來的連線，網頁就缺檔案
    request_queue_size = 128
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):  # 視窗關掉或重新整理時連線中斷是正常的
            super().handle_error(request, client_address)


class ReplayServer:
    def __init__(self, loader: Loader, saves: SaveStore, port: int = 8777):
        self.windows = Windows()
        self._stop = threading.Event()
        handler = make_handler(loader, saves, self.windows, self._stop)
        try:
            self.httpd = HTTPServer(("127.0.0.1", port), handler)
        except OSError:
            log.warning("埠號 %d 已被占用，改用隨機埠號", port)
            self.httpd = HTTPServer(("127.0.0.1", 0), handler)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/"

    def start(self) -> None:
        threading.Thread(target=self.httpd.serve_forever, name="replay-http", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self.httpd.shutdown()
        self.httpd.server_close()
