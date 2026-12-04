"""示範資料來源：不需要 API 金鑰，用隨機漫步產生台指期走勢，介面與 MarketDataService 相同。"""

from __future__ import annotations

import random
import threading
from datetime import datetime, timedelta

from .models import Bar
from .sessions import TAIPEI, TIMEFRAMES, bucket_start, session_of
from .store import CandleStore


def generate_minutes(end: datetime, days: int = 5, start_price: float = 23000.0, seed: int = 7) -> list[Bar]:
    rng = random.Random(seed)
    t = (end - timedelta(days=days)).replace(second=0, microsecond=0)
    price = start_price
    out: list[Bar] = []
    while t < end:
        win = session_of(t)
        weekend = win is not None and win.start.weekday() >= 5  # 週六、週日沒有開盤
        if win is not None and t < win.end and not weekend:
            o = price
            steps = [rng.gauss(0, 6) for _ in range(6)]
            path = [o]
            for d in steps:
                path.append(path[-1] + d)
            c = round(path[-1])
            out.append(Bar(t, round(o), round(max(path)), round(min(path)), c, rng.randint(20, 400)))
            price = c
        t += timedelta(minutes=1)
    return out


class DemoService:
    def __init__(self, history_days: int = 5, speed: float = 1.0):
        self.store = CandleStore(TIMEFRAMES)
        self.contract = type("DemoContract", (), {"symbol": "示範資料"})()
        self.history_days = history_days
        self.speed = speed
        self._stop = threading.Event()
        self._rng = random.Random()
        self._clock: datetime | None = None

    def start(self) -> None:
        now = datetime.now(TAIPEI)
        if session_of(now) is None:
            # 非交易時段：把示範時鐘放在最近一次日盤中段，才看得到即時跳動
            now = now.replace(hour=10, minute=30, second=0, microsecond=0)
            if now > datetime.now(TAIPEI):
                now -= timedelta(days=1)
        self._clock = now
        minutes = generate_minutes(now.replace(second=0, microsecond=0), self.history_days)
        self.store.load_minutes(minutes)
        threading.Thread(target=self._run, name="demo-ticks", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> dict:
        return {"symbol": self.contract.symbol, "state": "demo", "session": "demo"}

    def _run(self) -> None:
        last = self.store.last(1)
        price = last.close if last else 23000.0
        while not self._stop.wait(0.25):
            self._clock += timedelta(seconds=2 * self.speed)
            if bucket_start(self._clock, 1) is None:
                continue
            price = round(price + self._rng.gauss(0, 3))
            self.store.apply_trade(self._clock, price, self._rng.randint(1, 15))
