"""示範資料來源：不需要 API 金鑰，用隨機漫步產生台指期走勢，介面與 MarketDataService 相同。"""

from __future__ import annotations

import random
import threading
from datetime import datetime, timedelta

from .aggregate import resample
from .models import Bar
from .sessions import TAIPEI, TIMEFRAMES, bucket_start, session_of
from .store import CandleStore
from .tape import MarketTape


HISTORY_EXTRA_DAYS = 45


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


def generate_daily(first_minute: Bar, years: int = 4, seed: int = 11) -> tuple[dict, dict]:
    """示範用歷史日 K（日盤、夜盤分開），接在 1 分 K 資料之前，最後收在 1 分 K 的開盤價附近。"""
    rng = random.Random(seed)
    end = first_minute.time.date()
    d = end - timedelta(days=365 * years)
    steps = []
    while d < end:
        if d.weekday() < 5:
            steps.append(d)
        d += timedelta(days=1)
    # 先往回走：從 1 分 K 開盤價倒推，最後一天剛好銜接
    price = first_minute.open
    closes = []
    for _ in steps:
        closes.append(price)
        price = price / (1 + rng.gauss(0.0004, 0.012))
    closes.reverse()
    regular: dict = {}
    night: dict = {}
    prev = price
    for day, close in zip(steps, closes):
        mid = prev + (close - prev) * rng.uniform(0.2, 0.6)
        for store, o, c in ((night, prev, mid), (regular, mid, close)):
            hi = max(o, c) + abs(rng.gauss(0, 60))
            lo = min(o, c) - abs(rng.gauss(0, 60))
            t = datetime.combine(day, datetime.min.time(), TAIPEI)
            store[day] = Bar(t, round(o), round(hi), round(lo), round(c), rng.randint(30000, 120000))
        prev = close
    return regular, night


class DemoService:
    def __init__(self, history_days: int = 5, speed: float = 1.0):
        self.store = CandleStore(TIMEFRAMES)
        self.tape = MarketTape()
        self.contract = type("DemoContract", (), {"symbol": "示範資料"})()
        self.history_days = history_days
        self.speed = speed
        self._stop = threading.Event()
        self._rng = random.Random()
        self._clock: datetime | None = None

    def start(self) -> None:
        now = datetime.now(TAIPEI)
        if session_of(now) is None or now.weekday() >= 5:
            # 非交易時段（含週末）：把示範時鐘放在最近一次平日日盤中段，才看得到即時跳動
            now = now.replace(hour=10, minute=30, second=0, microsecond=0)
            if now > datetime.now(TAIPEI):
                now -= timedelta(days=1)
            while now.weekday() >= 5:
                now -= timedelta(days=1)
        self._clock = now
        # 1 分 K 只放最近 history_days 天；更早的 HISTORY_EXTRA_DAYS 天當作「富果歷史 5 分 K」，
        # 模擬正式版的兩段資料（往左拖可以分批載入更早的 K 棒）
        span = self.history_days + HISTORY_EXTRA_DAYS
        everything = generate_minutes(now.replace(second=0, microsecond=0), span)
        cut = now - timedelta(days=self.history_days)
        minutes = [b for b in everything if b.time >= cut]
        self.store.load_minutes(minutes)
        self.store.set_intraday_history(resample([b for b in everything if b.time < cut], 5))
        if everything:
            self.store.set_daily_history(*generate_daily(everything[0]))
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
            size = self._rng.randint(1, 15)
            # 示範五檔：買一／賣一夾著成交價，每檔掛量隨機
            bid = price - (0 if self._rng.random() < 0.5 else 1)
            ask = bid + 1
            rnd = lambda: self._rng.randint(3, 80)  # noqa: E731
            self.tape.set_book(self._clock, [{"price": bid - i, "size": rnd()} for i in range(5)],
                               [{"price": ask + i, "size": rnd()} for i in range(5)])
            self.tape.add_trade(self._clock, price, size, bid, ask)
            self.store.apply_trade(self._clock, price, size)
