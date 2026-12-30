"""同時開著的商品：每個商品一組「資料服務＋推送＋圖層快取」。

- 台指期（預設商品）一直開著；其他商品在有人看時才連線，沒人看一段時間後關掉。
- 每個視窗／裝置可以看不同商品（電腦看台指期、手機看台積電）。
- 富果進階用戶最多 3 條 WebSocket 連線，所以同時最多開 MAX_OPEN 個商品；滿了就關掉最久沒人看的。
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from ..instruments import DEFAULT_ID, parse
from ..settings import SettingsStore

log = logging.getLogger(__name__)

MAX_OPEN = 3  # 含台指期
IDLE_SECONDS = 600  # 沒有視窗在看這麼久就關掉


class HubFull(RuntimeError):
    pass


class Room:
    """一個開著的商品。"""

    def __init__(self, sid: str, source, broadcaster, overlays):
        self.sid = sid
        self.source = source
        self.broadcaster = broadcaster
        self.overlays = overlays
        self.last_used = time.monotonic()


class Hub:
    def __init__(
        self,
        source,
        settings: SettingsStore,
        make_room: Callable[[str, Any], Room],
        opener: Callable[[Any], Any] | None = None,
        max_open: int = MAX_OPEN,
    ):
        """opener(Instrument) → 資料來源（已經開始在背景載入）。沒有給就只有預設商品。"""
        self.settings = settings
        self._make_room = make_room
        self._opener = opener
        self._max = max_open
        self._lock = threading.RLock()
        self.default = make_room(DEFAULT_ID, source)
        self._rooms: dict[str, Room] = {DEFAULT_ID: self.default}
        self._viewers: dict[str, tuple[Room, Any]] = {}  # 視窗代號 → 正在收的推送
        self._stop = threading.Event()
        self.last_client_seen = time.monotonic()
        self.had_client = False
        self._windows: set[str] = set()  # 這台電腦上還沒關掉的視窗（連線暫時斷了也算）

    # ---- 商品 ---------------------------------------------------------------
    def get(self, sid: str | None) -> Room:
        """取得商品，沒開就開。代號不對丟 ValueError；開滿了丟 HubFull。"""
        inst = parse(sid or DEFAULT_ID)
        with self._lock:
            room = self._rooms.get(inst.id)
            if room is None:
                if self._opener is None:
                    raise ValueError("這個模式只能看台指期")
                self._make_space()
                source = self._opener(inst)
                source.store.set_daily_night(self.settings.get()["daily_night"])
                room = self._rooms[inst.id] = self._make_room(inst.id, source)
                threading.Thread(target=room.broadcaster.run, name=f"sse-{inst.symbol}", daemon=True).start()
                log.info("開啟商品 %s", inst.id)
            room.last_used = time.monotonic()
            return room

    def _idle(self) -> list[Room]:
        """沒有視窗在看的商品（不含預設），最久沒用的在前。"""
        rooms = [r for r in self._rooms.values() if r is not self.default and r.broadcaster.client_count == 0]
        return sorted(rooms, key=lambda r: r.last_used)

    def _make_space(self) -> None:
        while len(self._rooms) >= self._max:
            idle = self._idle()
            if not idle:
                raise HubFull(f"同時最多看 {self._max} 個不同商品（富果的連線數限制），請先在其他視窗切回台指期或關掉視窗")
            self._close(idle[0])

    def _close(self, room: Room) -> None:
        self._rooms.pop(room.sid, None)
        room.broadcaster.stop()
        room.source.stop()
        log.info("關閉商品 %s", room.sid)

    def rooms(self) -> list[Room]:
        with self._lock:
            return list(self._rooms.values())

    def sweep(self) -> None:
        now = time.monotonic()
        with self._lock:
            for room in self._idle():
                if now - room.last_used > IDLE_SECONDS:
                    self._close(room)

    # ---- 視窗 ---------------------------------------------------------------
    def join(self, room: Room, viewer: str = "", local: bool = False, previous: str = ""):
        """視窗開始接收推送。同一個視窗先前看別的商品時，舊的那條立刻結束（不必等連線逾時才空出名額）。

        local：這台電腦上的視窗；previous：同一個視窗重新載入前的代號。
        """
        with self._lock:
            self.leave(viewer)
            q = room.broadcaster.add_client()
            if viewer:
                self._viewers[viewer] = (room, q)
                if local:
                    self._windows.discard(previous)
                    self._windows.add(viewer)
            self.had_client = True
            return q

    def leave(self, viewer: str) -> None:
        with self._lock:
            room, q = self._viewers.pop(viewer, (None, None))
            if room is not None:
                self.drop(room, q)

    def bye(self, viewer: str) -> None:
        """視窗真的關掉了（網頁關閉時通知）。"""
        with self._lock:
            self._windows.discard(viewer)
            self.leave(viewer)

    def forget_windows(self) -> None:
        """看盤用的 Chrome 整個結束了：來不及通知的視窗也算關掉。"""
        with self._lock:
            self._windows.clear()

    def all_closed(self, seconds: float = 10) -> bool:
        """視窗都關掉了嗎。

        只是連線斷掉不算：視窗在背景時可能被 Chrome 凍結、卸載，這時程式要繼續連著富果，等視窗回來。
        """
        with self._lock:
            return (self.had_client and not self._windows and self.client_count == 0
                    and time.monotonic() - self.last_client_seen > seconds)

    def drop(self, room: Room, q) -> None:
        """推送連線結束（視窗關了、或改看別的商品）。"""
        with self._lock:
            room.broadcaster.remove_client(q)
            room.last_used = self.last_client_seen = time.monotonic()
            for viewer, (_, other) in list(self._viewers.items()):
                if other is q:
                    del self._viewers[viewer]

    @property
    def client_count(self) -> int:
        return sum(r.broadcaster.client_count for r in self.rooms())

    # ---- 生命週期 -----------------------------------------------------------
    def start(self) -> None:
        threading.Thread(target=self.default.broadcaster.run, name="sse-flush", daemon=True).start()
        threading.Thread(target=self._run, name="hub", daemon=True).start()

    def _run(self) -> None:
        while not self._stop.wait(15):
            try:
                self.sweep()
            except Exception:  # noqa: BLE001
                log.exception("關閉閒置商品失敗")

    def stop(self) -> None:
        """關掉全部商品；預設商品的資料服務由呼叫端自己關。"""
        self._stop.set()
        with self._lock:
            for room in list(self._rooms.values()):
                if room is self.default:
                    room.broadcaster.stop()
                else:
                    self._close(room)
