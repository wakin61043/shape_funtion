"""模擬用的歷史資料：近三年台指期近月（日盤＋夜盤）1 分 K，加上更早的日 K（給日 K 的長天期均線用）。

- 1 分 K 分月向富果下載，已結束的月份存在 ~/.txchart/cache/TXF_1m_YYYY-MM.json，之後不再下載。
- 某個月拿不到 1 分 K 時，改用看盤程式已經下載的 5 分 K（TXF_5m_…）；那段期間以 5 分鐘為最小單位播放。
- 內建資料版（TXReplay-offline.exe）把整理好的資料包在程式裡，不需要金鑰與網路；用 --pack 產生，見 packaging/txreplay.spec。
- 其他週期（5／10／60 分、日 K）都在瀏覽器由 1 分 K 逐步合成，畫面上不會出現「還沒發生」的價格。
"""

from __future__ import annotations

import json
import logging
import lzma
import sys
import threading
from array import array
from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta
from pathlib import Path

from txchart.daily_history import cached_daily_history, load_daily_history
from txchart.intraday_history import cache_dir, cached_month, load_month, months_between
from txchart.models import Bar
from txchart.sessions import TAIPEI, session_of

log = logging.getLogger(__name__)

YEARS = 3
WARMUP_DAYS = 45  # 起始日之前多載入的天數：60 分 K 的 240MA 約需 13 個交易日，連假也要夠
FINE, COARSE = 1, 5
EPOCH = datetime(1970, 1, 1)
BUNDLE = Path(__file__).resolve().parent / "bundle" / "data.xz"  # 內建資料；一般版本沒有這個檔案


def local_minute(dt: datetime) -> int:
    """台北時間從 1970-01-01 00:00 起的分鐘數（台灣沒有日光節約時間，直接用當地時間計算）。"""
    return int((dt.astimezone(TAIPEI).replace(tzinfo=None) - EPOCH).total_seconds() // 60)


def years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 2 月 29 日
        return day.replace(year=day.year - years, day=28)


class Dataset:
    """給瀏覽器的資料。minutes 是六欄 int32（時間、開、高、低、收、量）接在一起，依時間排序。"""

    def __init__(self, bars: Iterable[Bar], start: date, regular: dict | None = None, night: dict | None = None,
                 coarse: list[str] | None = None, missing: list[str] | None = None, demo: bool = False):
        cols = [array("i") for _ in range(6)]
        last = None
        for b in bars:
            if session_of(b.time) is None:
                continue
            t = local_minute(b.time)
            if last is not None and t <= last:
                continue
            last = t
            for col, value in zip(cols, (t, b.open, b.high, b.low, b.close, b.volume)):
                col.append(round(value))
        self.count = len(cols[0])
        if sys.byteorder != "little":
            for col in cols:
                col.byteswap()
        self.minutes = b"".join(col.tobytes() for col in cols)
        self.info = {
            "count": self.count,
            "start": start.isoformat(),  # 可以選的最早起始日；更早的 K 棒只用來算指標
            "daily": {"regular": _daily(regular), "night": _daily(night)},
            "coarse": coarse or [],  # 只有 5 分 K 的月份
            "missing": missing or [],  # 完全沒有資料的月份
            "demo": demo,
        }

    def save(self, path: Path) -> None:
        """存成一個檔案（xz 壓縮）：第一行是 info 的 JSON，後面是 minutes。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(lzma.compress(json.dumps(self.info, ensure_ascii=False).encode() + b"\n" + self.minutes))

    @classmethod
    def load(cls, path: Path) -> Dataset:
        info, minutes = lzma.decompress(path.read_bytes()).split(b"\n", 1)
        data = cls.__new__(cls)
        data.info, data.minutes = json.loads(info), minutes
        data.count = data.info["count"]
        if len(minutes) != data.count * 24:
            raise ValueError("內建資料不完整")
        return data


def _daily(bars: dict | None) -> list[list]:
    return [[d.isoformat(), *(round(v) for v in (b.open, b.high, b.low, b.close, b.volume))]
            for d, b in sorted((bars or {}).items())]


def load_dataset(gw, years: int = YEARS, today: date | None = None, directory: Path | None = None,
                 progress: Callable[[int, int, str], None] | None = None, **kw) -> Dataset:
    """下載（或讀快取）近 years 年的資料。kw 傳給 load_month（測試用：pause、sleep、waits）。"""
    today = today or datetime.now(TAIPEI).date()
    directory = directory or cache_dir()
    start = years_before(today, years)
    months = months_between(start - timedelta(days=WARMUP_DAYS), today)
    merged: dict[datetime, Bar] = {}
    coarse, missing = [], []
    broken: set[int] = set()  # 這次啟動已經下載失敗過的週期：不再硬抓，只讀快取，避免一直等重試

    def month_bars(month: date, tf: int) -> list[Bar]:
        if tf in broken:
            return cached_month(month, tf, directory, today) or []
        try:
            return load_month(gw, month, tf, directory, today, **kw)
        except Exception:  # noqa: BLE001
            log.exception("%s 分 K %s 下載失敗，下次啟動再補", tf, f"{month:%Y-%m}")
            broken.add(tf)
            return []

    for i, month in enumerate(months, 1):
        label = f"{month:%Y-%m}"
        if progress:
            progress(i - 1, len(months), label)
        bars = month_bars(month, FINE)
        if not bars:
            bars = month_bars(month, COARSE)
            (coarse if bars else missing).append(label)
        for b in bars:
            merged[b.time] = b
    if progress:
        progress(len(months), len(months), "日 K")
    try:
        # 1 分、5 分 K 都下載失敗：多半是斷線，日 K 也只讀快取，不要讓使用者空等重試
        regular, night = cached_daily_history() if broken >= {FINE, COARSE} else load_daily_history(gw)
    except Exception:  # noqa: BLE001（日 K 只影響開頭幾個月的長天期均線）
        log.exception("日 K 歷史載入失敗")
        regular, night = {}, {}
    return Dataset((merged[t] for t in sorted(merged)), start, regular, night, coarse, missing)


def demo_dataset(days: int = 200) -> Dataset:
    """隨機資料，用來預覽畫面與測試，不需要金鑰。"""
    from txchart.demo import generate_daily, generate_minutes

    end = datetime.now(TAIPEI).replace(hour=13, minute=45, second=0, microsecond=0)
    bars = generate_minutes(end, days + WARMUP_DAYS)
    regular, night = generate_daily(bars[0])
    return Dataset(bars, end.date() - timedelta(days=days), regular, night, demo=True)


class Loader:
    """背景載入，讓視窗先開起來顯示進度。"""

    def __init__(self, load: Callable[[Callable[[int, int, str], None]], Dataset]):
        self._load = load
        self.dataset: Dataset | None = None
        self._status = {"state": "loading", "done": 0, "total": 0, "label": ""}

    def start(self) -> None:
        threading.Thread(target=self.run, name="replay-load", daemon=True).start()

    def run(self) -> None:
        try:
            data = self._load(lambda done, total, label: self._set("loading", done, total, label))
            if not data.count:
                raise LookupError("沒有任何 K 棒資料，請確認網路與富果金鑰後再試一次")
            self.dataset = data
            self._set("ready")
        except Exception as exc:  # noqa: BLE001
            log.exception("歷史資料載入失敗")
            self._status = {"state": "error", "message": str(exc) or type(exc).__name__}

    def _set(self, state: str, done: int = 0, total: int = 0, label: str = "") -> None:
        self._status = {"state": state, "done": done, "total": total, "label": label}

    def status(self) -> dict:
        return dict(self._status)
