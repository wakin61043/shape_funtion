"""示範資料來源：不需要 API 金鑰，用隨機漫步產生台指期走勢，介面與 MarketDataService 相同。

預設是台指期；給 inst 就模擬那個商品（價位、交易時段、小數位），用來預覽商品搜尋與切換。
"""

from __future__ import annotations

import random
import threading
from datetime import datetime, timedelta

from .aggregate import resample
from .catalog import Item
from .instruments import TXF, Instrument, parse
from .models import Bar
from .service import describe
from .sessions import STOCK_SCHEDULE, TAIPEI, TIMEFRAMES, TX_SCHEDULE, Schedule, bucket_start, session_of
from .store import CandleStore
from .tape import MarketTape


HISTORY_EXTRA_DAYS = 45


def _round(price: float, decimals: int) -> float:
    return round(price, decimals) if decimals else round(price)


def generate_minutes(end: datetime, days: int = 5, start_price: float = 23000.0, seed: int = 7,
                     sched: Schedule = TX_SCHEDULE, decimals: int = 0) -> list[Bar]:
    rng = random.Random(seed)
    t = (end - timedelta(days=days)).replace(second=0, microsecond=0)
    price = start_price
    sigma = 6 * start_price / 23000.0  # 波動依價位等比例
    out: list[Bar] = []
    while t < end:
        win = session_of(t, sched)
        weekend = win is not None and win.start.weekday() >= 5  # 週六、週日沒有開盤
        if win is not None and t < win.end and not weekend:
            o = price
            steps = [rng.gauss(0, sigma) for _ in range(6)]
            path = [o]
            for d in steps:
                path.append(path[-1] + d)
            c = _round(path[-1], decimals)
            hi, lo = _round(max(path), decimals), _round(min(path), decimals)
            out.append(Bar(t, _round(o, decimals), hi, lo, c, rng.randint(20, 400)))
            price = c
        t += timedelta(minutes=1)
    return out


def generate_daily(first_minute: Bar, years: int = 4, seed: int = 11, decimals: int = 0) -> tuple[dict, dict]:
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
            sigma = 60 * price / 23000
            hi = max(o, c) + abs(rng.gauss(0, sigma))
            lo = min(o, c) - abs(rng.gauss(0, sigma))
            t = datetime.combine(day, datetime.min.time(), TAIPEI)
            store[day] = Bar(t, *(_round(v, decimals) for v in (o, hi, lo, c)), rng.randint(30000, 120000))
        prev = close
    return regular, night


# 示範用的商品：代號 → (名稱, 價位, 小數位, 備註)
DEMO_PRODUCTS = {
    "F:TXF": ("臺股期貨", 23000.0, 0, "近月連續"),
    "F:MXF": ("小型臺指期貨", 23000.0, 0, "近月連續"),
    "F:CDF": ("台積電期貨", 1085.0, 2, "近月連續"),
    "S:2330": ("台積電", 1085.0, 2, "上市"),
    "S:2303": ("聯電", 46.35, 2, "上市"),
    "S:2317": ("鴻海", 215.5, 2, "上市"),
    "S:5347": ("世界", 92.4, 2, "上櫃"),
    "S:0050": ("元大台灣50", 62.35, 2, "上市"),
    "S:00631L": ("元大台灣50正2", 30.15, 2, "上市"),
    "I:IX0001": ("發行量加權股價指數", 23012.35, 2, "上市"),
    "I:IX0043": ("櫃買指數", 251.42, 2, "上櫃"),
    "W:030001": ("台積電示範購01", 1.52, 2, "上市"),
    "O:TXO23000A7": ("臺指選擇權017", 420.0, 2, "2027/01 買權"),
}


class DemoCatalog:
    """示範模式的商品清單。"""

    def __init__(self):
        self._items = [Item(sid, sid[2:], name, parse(sid).kind, note) for sid, (name, _, _, note) in DEMO_PRODUCTS.items()]

    def ensure(self) -> None:
        pass

    def search(self, query: str, kind: str = "", limit: int = 50) -> dict:
        from .catalog import search_items

        hits = search_items(self._items, query, kind)
        return {"items": [it.to_json() for it in hits[:limit]], "total": len(hits), "ready": True, "loading": False, "failed": []}


class DemoService:
    def __init__(self, history_days: int = 5, speed: float = 1.0, inst: Instrument = TXF):
        name, self.price, self.decimals, _ = DEMO_PRODUCTS.get(inst.id, (inst.symbol, 100.0, 2, ""))
        self.inst = inst.renamed(name)
        sched = TX_SCHEDULE if inst.derivative else STOCK_SCHEDULE
        self.store = CandleStore(TIMEFRAMES, sched)
        self.tape = MarketTape(schedule=sched)
        self.contract = type("DemoContract", (), {"symbol": "示範資料"})()
        self.history_days = history_days
        self.speed = speed
        self._stop = threading.Event()
        self._rng = random.Random()
        self._clock: datetime | None = None

    def start(self) -> None:
        now = datetime.now(TAIPEI)
        sched = self.store.schedule
        if session_of(now, sched) is None or now.weekday() >= 5:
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
        everything = generate_minutes(now.replace(second=0, microsecond=0), span, self.price,
                                      sched=sched, decimals=self.decimals)
        cut = now - timedelta(days=self.history_days)
        minutes = [b for b in everything if b.time >= cut]
        self.store.load_minutes(minutes)
        self.store.set_intraday_history(resample([b for b in everything if b.time < cut], 5, sched))
        if everything:
            self.store.set_daily_history(*generate_daily(everything[0], decimals=self.decimals))
        threading.Thread(target=self._run, name="demo-ticks", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def now(self) -> datetime:
        """示範時鐘（比真實時間快，休市時也在走）。"""
        return self._clock or datetime.now(TAIPEI)

    def status(self) -> dict:
        symbol = self.contract.symbol if self.inst.is_default else self.inst.symbol
        return {"symbol": symbol, "state": "demo", "session": "demo", **describe(self.inst, self.store.schedule, self.decimals)}

    def _run(self) -> None:
        last = self.store.last(1)
        price = last.close if last else self.price
        step = 10.0 ** -self.decimals if self.price < 1000 else 1.0  # 示範的一檔
        sigma = max(3 * self.price / 23000, step)
        while not self._stop.wait(0.25):
            self._clock += timedelta(seconds=2 * self.speed)
            if bucket_start(self._clock, 1, self.store.schedule) is None:
                continue
            price = _round(max(price + self._rng.gauss(0, sigma), step), self.decimals)
            size = self._rng.randint(1, 15)
            if self.inst.kind != "index":  # 指數沒有五檔與成交明細
                # 示範五檔：買一／賣一夾著成交價，每檔掛量隨機
                bid = price - (0 if self._rng.random() < 0.5 else step)
                ask = bid + step
                level = lambda p: {"price": _round(p, self.decimals), "size": self._rng.randint(3, 80)}  # noqa: E731
                self.tape.set_book(self._clock, [level(bid - i * step) for i in range(5)],
                                   [level(ask + i * step) for i in range(5)])
                self.tape.add_trade(self._clock, price, size, bid, ask)
            self.store.apply_trade(self._clock, price, size)
