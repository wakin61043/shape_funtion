"""背離組合回測：台指期 K 棒的訊號 → 00631L 當沖（先買後賣／先賣後買）。

比較五種進場組合（條件逐步加上去）：
    A 純 RSI 背離           B 背離＋CHoCH
    C 背離＋掃流動性         D 背離＋掃流動性＋關鍵價位      E 全部（D＋CHoCH）

停損方式（stop_mode）：
    pct    固定百分比：00631L 含費用虧 etf_sl%（原本的做法）
    prev   訊號那根 K 的低點（做空：高點）再加緩衝
    sweep  背離第二個轉折（掃流動性那根）的低點（做空：高點）再加緩衝 ← 型態失效點
    sr     進場價下方最近的支撐平台（做空：上方壓力），再加緩衝
           支撐壓力＝已確認的轉折點（最近 200 根）與關鍵價位（前一盤高低、前日日盤高低、開盤區間、VWAP ±2σ）
    緩衝＝buffer_atr × ATR(14)，避免停在最常被掃的位置

停利方式（target_mode）：
    r      固定 target_r 倍風險（扣成本後）
    liq    進場方向上的流動性（前一盤／前日日盤高低、開盤區間、VWAP ±2σ、轉折點）中，
           扣成本後至少 min_rr 倍風險、離進場價最近的那個；都不到就不做（空間不足）

風險以 R 表示：1R＝打到停損時 00631L 的虧損（含成本）。張數用「每筆固定虧損金額 ÷ 1R」算，
所以停損遠就做少、停損近就做多，每筆輸的錢一樣。成本佔 1R 超過 max_cost_frac 的交易不做。

其他規則：訊號那根收完、下一根開盤進場；日盤 09:05～13:15 進場（結算日 13:00 前）；一次一筆；
同一根同時碰到停損與停利當作先停損；13:25 前出清。00631L 以台指期漲跌 × lev 估算。
"""

from __future__ import annotations

import csv
import json
import logging
import time as _time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .analysis.confluence import Candidate, _Levels, detect, passes
from .analysis.swings import atr, find_pivots
from .models import Bar
from .sessions import TAIPEI, Session, session_of

log = logging.getLogger(__name__)

VARIANTS = (
    ("A", "純 RSI 背離", False, False, False),
    ("B", "背離＋CHoCH", False, False, True),
    ("C", "背離＋掃流動性", True, False, False),
    ("D", "背離＋掃流動性＋關鍵價位", True, True, False),
    ("E", "全部（掃流動性＋關鍵價位＋CHoCH）", True, True, True),
)
STOP_MODES = {"pct": "固定百分比", "prev": "前一根高低點", "sweep": "掃流動性那根", "sr": "支撐壓力平台"}
TARGET_MODES = {"r": "固定倍數", "liq": "對面流動性"}


@dataclass(frozen=True)
class Config:
    tf: int = 10
    lev: float = 2.0
    etf_sl: float = 1.0  # %，stop_mode=pct 時用
    etf_tp: float = 2.0  # %，舊參數：stop_mode=pct 且 target_mode=r 時等於 target_r × etf_sl
    cost: float = 0.25  # %，00631L 一趟來回
    entry_from: time = time(9, 5)
    no_new: time = time(13, 15)
    flat: time = time(13, 25)
    rsi_period: int = 14
    swing: int = 3
    tolerance_atr: float = 0.25
    choch_wait: int = 6
    oos_frac: float = 0.3  # 最後這個比例的交易日當樣本外
    stop_mode: str = "pct"
    target_mode: str = "r"
    target_r: float | None = None  # None＝etf_tp ÷ etf_sl（預設 2）
    buffer_atr: float = 0.3
    min_rr: float = 1.0
    max_cost_frac: float | None = None  # 例如 0.25：成本超過 1R 的 25% 不做
    risk_money: float = 10_000  # 每筆固定虧損金額（元），只用來換算金額

    @property
    def rr(self) -> float:
        return self.target_r if self.target_r is not None else self.etf_tp / self.etf_sl

    @property
    def label(self) -> str:
        t = f"{TARGET_MODES[self.target_mode]}" + (f" {self.rr:g}R" if self.target_mode == "r" else "")
        return f"停損：{STOP_MODES[self.stop_mode]}／停利：{t}"


@dataclass
class Trade:
    variant: str
    bull: bool
    entry_time: datetime
    entry: float
    exit_time: datetime
    exit: float
    reason: str  # STOP / TARGET / EOD
    net_pct: float  # 00631L 淨報酬 %
    r: float  # 扣成本後的 R
    level: str | None
    oos: bool = False
    gross_r: float = 0.0  # 不扣成本的 R（看訊號本身有沒有優勢）
    stop_pts: float = 0.0  # 台指期停損點數
    cost_frac: float = 0.0  # 成本佔 1R 的比例
    stop: float = 0.0
    target: float = 0.0


class Context:
    """回測共用的指標：ATR、關鍵價位、轉折點（都只用到當下已知的資料）。"""

    def __init__(self, bars: Sequence[Bar], swing: int = 3):
        self.atr = atr(bars, 14)
        self.levels = _Levels(bars)
        self.swing = swing
        self.pivots = find_pivots(bars, swing, swing)

    def known_pivots(self, i: int, lookback: int = 200, high: bool | None = None):
        """第 i 根收完時已確認的轉折點（右邊 swing 根已收完）。"""
        for p in self.pivots:
            if p.index + self.swing <= i and p.index >= i - lookback and (high is None or p.high == high):
                yield p


def third_wednesday(d: date) -> date:
    first = d.replace(day=1)
    return first + timedelta(days=(2 - first.weekday()) % 7 + 14)


def _entry_ok(bar: Bar, cfg: Config) -> bool:
    win = session_of(bar.time)
    if win is None or win.session is not Session.DAY:
        return False
    t = bar.time.timetz().replace(tzinfo=None)
    cutoff = time(13, 0) if third_wednesday(bar.time.date()) == bar.time.date() else cfg.no_new
    return cfg.entry_from <= t < min(cutoff, cfg.no_new)


def stop_price(bars: Sequence[Bar], c: Candidate, e: int, cfg: Config, ctx: Context) -> float | None:
    """回傳台指期停損價；算不出合理位置（例如停損在進場價錯的一邊）回 None。"""
    entry, sig = bars[e].open, e - 1
    buf = cfg.buffer_atr * ctx.atr[sig]
    if cfg.stop_mode == "pct":
        d = (cfg.etf_sl - cfg.cost) / cfg.lev / 100
        return entry * (1 - d) if c.bull else entry * (1 + d)
    if cfg.stop_mode == "prev":
        px = bars[sig].low - buf if c.bull else bars[sig].high + buf
    elif cfg.stop_mode == "sweep":
        px = bars[c.p2].low - buf if c.bull else bars[c.p2].high + buf
    elif cfg.stop_mode == "sr":
        gap = 0.3 * ctx.atr[sig]  # 太貼近進場價的不算平台
        levels = list(ctx.levels.at(sig).values()) + [p.price for p in ctx.known_pivots(sig, high=not c.bull)]
        if c.bull:
            below = [x for x in levels if x < entry - gap]
            if not below:
                return None
            px = max(below) - buf
        else:
            above = [x for x in levels if x > entry + gap]
            if not above:
                return None
            px = min(above) + buf
    else:
        raise ValueError(f"未知的停損方式：{cfg.stop_mode}")
    return px if (px < entry if c.bull else px > entry) else None


def target_price(bars: Sequence[Bar], c: Candidate, e: int, one_r: float, cfg: Config, ctx: Context) -> float | None:
    """回傳台指期停利價；進場方向上沒有扣成本後至少 min_rr 倍風險的流動性時回 None。"""
    entry, sig = bars[e].open, e - 1
    sign = 1 if c.bull else -1
    if cfg.target_mode == "r":
        move = (cfg.rr * one_r + cfg.cost) / cfg.lev / 100
        return entry * (1 + sign * move)
    levels = list(ctx.levels.at(sig).values()) + [p.price for p in ctx.known_pivots(sig, high=c.bull)]
    def net_r(px: float) -> float:
        return (cfg.lev * abs(px / entry - 1) * 100 - cfg.cost) / one_r

    ok = [x for x in levels if (x > entry if c.bull else x < entry) and net_r(x) >= cfg.min_rr]
    if not ok:
        return None
    return min(ok) if c.bull else max(ok)  # 夠遠的裡面離進場價最近的那個


def simulate(
    bars: Sequence[Bar], cands: Sequence[Candidate], code: str, need: tuple[bool, bool, bool], cfg: Config,
    ctx: Context | None = None,
) -> list[Trade]:
    ctx = ctx or Context(bars, cfg.swing)
    need_sweep, need_level, need_choch = need
    step = timedelta(minutes=cfg.tf)
    trades: list[Trade] = []
    busy_until = -1
    picked = sorted(
        (c for c in cands if passes(c, need_sweep, need_level, need_choch)),
        key=lambda c: c.ready_at(need_choch),
    )
    for c in picked:
        e = c.ready_at(need_choch) + 1
        if e >= len(bars) or e <= busy_until or not _entry_ok(bars[e], cfg):
            continue
        entry = bars[e].open
        stop = stop_price(bars, c, e, cfg, ctx)
        if stop is None:
            continue
        stop_pct = abs(entry - stop) / entry * 100  # 台指期停損 %
        one_r = cfg.lev * stop_pct + cfg.cost  # 打到停損時 00631L 虧幾 %（含成本）
        cost_frac = cfg.cost / one_r
        if cfg.max_cost_frac is not None and cost_frac > cfg.max_cost_frac:
            continue
        target = target_price(bars, c, e, one_r, cfg, ctx)
        if target is None:
            continue
        day = bars[e].time.date()
        flat_at = datetime.combine(day, cfg.flat, TAIPEI)
        exit_i, exit_px, reason = None, None, None
        for j in range(e, len(bars)):
            b = bars[j]
            if b.time.date() != day:  # 資料缺漏：以前一根收盤出清
                exit_i, exit_px, reason = j - 1, bars[j - 1].close, "EOD"
                break
            gap = j > e and ((c.bull and b.open <= stop) or (not c.bull and b.open >= stop))
            hit_stop = (b.low <= stop) if c.bull else (b.high >= stop)
            hit_tp = (b.high >= target) if c.bull else (b.low <= target)
            if gap:
                exit_i, exit_px, reason = j, b.open, "STOP"
            elif hit_stop:
                exit_i, exit_px, reason = j, stop, "STOP"
            elif hit_tp:
                exit_i, exit_px, reason = j, target, "TARGET"
            elif b.time + step >= flat_at:
                exit_i, exit_px, reason = j, b.close, "EOD"
            if exit_i is not None:
                break
        if exit_i is None:
            break  # 資料尾端還沒結束的交易不算
        move = (exit_px / entry - 1) * (1 if c.bull else -1) * 100
        net = cfg.lev * move - cfg.cost
        trades.append(Trade(
            code, c.bull, bars[e].time, entry, bars[exit_i].time + step, exit_px, reason,
            round(net, 4), round(net / one_r, 4), c.level,
            gross_r=round(cfg.lev * move / one_r, 4), stop_pts=round(abs(entry - stop), 1),
            cost_frac=round(cost_frac, 4), stop=round(stop, 1), target=round(target, 1),
        ))
        busy_until = exit_i
    return trades


def stats(trades: Sequence[Trade]) -> dict:
    n = len(trades)
    if not n:
        return {"n": 0}
    rs = [t.r for t in trades]
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    eq = peak = dd = 0.0
    streak = worst = 0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        streak = streak + 1 if r <= 0 else 0
        worst = max(worst, streak)
    months = {t.entry_time.strftime("%Y-%m") for t in trades}
    return {
        "n": n,
        "win_rate": len(wins) / n,
        "exp_r": sum(rs) / n,
        "gross_r": sum(t.gross_r for t in trades) / n,
        "total_r": sum(rs),
        "pf": sum(wins) / -sum(losses) if sum(losses) < 0 else None,
        "max_dd_r": dd,
        "max_streak": worst,
        "per_month": n / max(len(months), 1),
        "targets": sum(t.reason == "TARGET" for t in trades) / n,
        "stops": sum(t.reason == "STOP" for t in trades) / n,
        "stop_pts": sum(t.stop_pts for t in trades) / n,
        "cost_frac": sum(t.cost_frac for t in trades) / n,
    }


def run(bars: Sequence[Bar], cfg: Config, cands: Sequence[Candidate] | None = None, ctx: Context | None = None) -> dict:
    if cands is None:
        cands = detect(bars, cfg.rsi_period, cfg.swing, tolerance_atr=cfg.tolerance_atr, choch_wait=cfg.choch_wait)
    ctx = ctx or Context(bars, cfg.swing)
    days = sorted({b.time.date() for b in bars if session_of(b.time) and session_of(b.time).session is Session.DAY})
    split = days[int(len(days) * (1 - cfg.oos_frac))] if days else None
    result = {"bars": len(bars), "start": bars[0].time if bars else None, "end": bars[-1].time if bars else None,
              "split": split, "candidates": len(cands), "variants": [], "label": cfg.label}
    for code, name, *need in VARIANTS:
        trades = simulate(bars, cands, code, tuple(need), cfg, ctx)
        for t in trades:
            t.oos = split is not None and t.entry_time.date() >= split
        result["variants"].append({
            "code": code, "name": name, "trades": trades,
            "all": stats(trades),
            "is": stats([t for t in trades if not t.oos]),
            "oos": stats([t for t in trades if t.oos]),
            "long": stats([t for t in trades if t.bull]),
            "short": stats([t for t in trades if not t.bull]),
        })
    return result


GRID = [(s, t) for s in ("pct", "prev", "sweep", "sr") for t in ("r", "liq")]


def run_grid(bars: Sequence[Bar], cfg: Config) -> list[dict]:
    """同一份訊號，換不同的停損／停利方式各跑一次。"""
    cands = detect(bars, cfg.rsi_period, cfg.swing, tolerance_atr=cfg.tolerance_atr, choch_wait=cfg.choch_wait)
    ctx = Context(bars, cfg.swing)
    return [run(bars, replace(cfg, stop_mode=s, target_mode=t), cands, ctx) for s, t in GRID]


# ---- 資料 -------------------------------------------------------------------
def load_bars(gw, start: date, end: date, tf: int = 10, cache_dir: Path | None = None, pause: float = 0.5) -> list[Bar]:
    """富果歷史 K（台指期近月連續 1!，日盤＋夜盤）。已結束的月份存快取，下次不用再抓。"""
    merged: dict[datetime, Bar] = {}
    month = date(start.year, start.month, 1)
    this_month = date.today().replace(day=1)
    while month <= end:
        nxt = (month + timedelta(days=32)).replace(day=1)
        s, e = max(month, start), min(nxt - timedelta(days=1), end)
        cache = cache_dir / f"TXF_{tf}m_{month:%Y-%m}.json" if cache_dir else None
        bars: list[Bar] | None = None
        if cache and month < this_month and cache.exists():
            try:
                bars = [Bar(datetime.fromisoformat(x[0]), *x[1:]) for x in json.loads(cache.read_text(encoding="utf-8"))]
            except (OSError, ValueError, TypeError):
                bars = None
        if bars is None:
            bars = []
            for session in (Session.DAY, Session.NIGHT):
                bars += gw.historical_candles("TXF", "1!", month, nxt - timedelta(days=1), tf, session)
                _time.sleep(pause)
            if cache and month < this_month:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps([[b.time.isoformat(), b.open, b.high, b.low, b.close, b.volume] for b in bars]),
                                 encoding="utf-8")
            log.info("下載 %s：%d 根", f"{month:%Y-%m}", len(bars))
        for b in bars:
            if s <= b.time.date() <= e + timedelta(days=1):  # 夜盤跨日到隔天凌晨
                merged[b.time] = b
        month = nxt
    return [merged[t] for t in sorted(merged)]


# ---- 報告 -------------------------------------------------------------------
def _fmt(s: dict, key: str, kind: str = "r") -> str:
    v = s.get(key)
    if v is None:
        return "—"
    if kind == "pct":
        return f"{v * 100:.0f}%"
    if kind == "int":
        return f"{v:.0f}"
    if kind == "1":
        return f"{v:.1f}"
    return f"{v:+.2f}" if kind == "r" else f"{v:.2f}"


HEAD = ["組合", "筆數", "每月", "勝率", "期望值R", "毛期望值R", "獲利因子", "總R", "最大回撤R",
        "樣本內R", "樣本外R", "樣本外筆數", "平均停損點", "成本佔1R"]


def summary_rows(result: dict) -> list[list[str]]:
    rows = []
    for v in result["variants"]:
        a, i, o = v["all"], v["is"], v["oos"]
        rows.append([
            f"{v['code']} {v['name']}", _fmt(a, "n", "int"), _fmt(a, "per_month", "1"), _fmt(a, "win_rate", "pct"),
            _fmt(a, "exp_r"), _fmt(a, "gross_r"), _fmt(a, "pf", "x"), _fmt(a, "total_r"), _fmt(a, "max_dd_r", "x"),
            _fmt(i, "exp_r"), _fmt(o, "exp_r"), _fmt(o, "n", "int"), _fmt(a, "stop_pts", "int"), _fmt(a, "cost_frac", "pct"),
        ])
    return rows


def _table(head: list[str], rows: list[list[str]]) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(r) + " |" for r in rows]


def _settings(result: dict, cfg: Config) -> list[str]:
    cost = f"成本 {cfg.cost}%（00631L 一趟來回），槓桿 {cfg.lev} 倍；每筆固定虧損 {cfg.risk_money:,.0f} 元＝1R"
    extra = [f"- 成本超過 1R 的 {cfg.max_cost_frac:.0%} 不做"] if cfg.max_cost_frac is not None else []
    return [
        f"- 資料：{result['start']:%Y-%m-%d %H:%M} ～ {result['end']:%Y-%m-%d %H:%M}，共 {result['bars']} 根；背離候選 {result['candidates']} 個",
        f"- 樣本外：{result['split']} 之後（最後 {cfg.oos_frac:.0%} 的交易日）",
        f"- {cost}",
        f"- 結構停損緩衝 {cfg.buffer_atr} ATR；對面流動性停利至少要 {cfg.min_rr:g}R 才做",
        f"- RSI {cfg.rsi_period}、轉折左右各 {cfg.swing} 根、關鍵價位容許 {cfg.tolerance_atr} ATR、CHoCH 最多等 {cfg.choch_wait} 根",
        f"- 進場 {cfg.entry_from:%H:%M}～{cfg.no_new:%H:%M}（結算日 13:00 前），{cfg.flat:%H:%M} 前出清，一次一筆",
    ] + extra


GUIDE = [
    "",
    "## 怎麼看",
    "",
    "- 期望值R：扣掉成本後每筆平均賺幾 R，> 0 才有優勢。1R＝打到停損時虧的錢（含成本）。",
    "- 毛期望值R：把成本加回去，看訊號本身有沒有預測力。接近 0 代表跟隨機進場差不多，換出場方式也救不了。",
    "- 先看「樣本外R」：樣本內好、樣本外變差一半以上，通常是運氣或過度配適；樣本外筆數少於 30 筆時誤差很大。",
    "- 成本佔1R：停損越近，成本吃掉的比例越高。超過 25% 時，訊號要很強才贏得過成本。",
    "- 00631L 追蹤台灣50 而不是加權指數，盤中也有折溢價；這裡用台指期漲跌 × 槓桿估算，實際會有差距。",
]


def to_markdown(result: dict, cfg: Config) -> str:
    lines = [f"# 背離組合回測（台指期 {cfg.tf} 分 K → 00631L 當沖）", "", f"**{result['label']}**", ""]
    lines += _settings(result, cfg) + [""] + _table(HEAD, summary_rows(result))
    lines += ["", "## 多空分開", ""]
    lines += _table(["組合", "做多筆數", "做多期望值R", "做空筆數", "做空期望值R"], [
        [v["code"], _fmt(v["long"], "n", "int"), _fmt(v["long"], "exp_r"), _fmt(v["short"], "n", "int"), _fmt(v["short"], "exp_r")]
        for v in result["variants"]
    ])
    return "\n".join(lines + GUIDE) + "\n"


def grid_markdown(results: list[dict], cfg: Config) -> str:
    """停損／停利方式比較：先一張總表，再各自的明細。"""
    lines = [f"# 停損方式比較：背離組合回測（台指期 {cfg.tf} 分 K → 00631L 當沖）", ""]
    lines += _settings(results[0], cfg) + ["", "## 總表（每格為 扣成本期望值R ／ 毛期望值R ／ 筆數）", ""]
    head = ["停損／停利"] + [v["code"] for v in results[0]["variants"]]
    rows = []
    for res in results:
        cells = []
        for v in res["variants"]:
            a = v["all"]
            cells.append("—" if not a.get("n") else f"{a['exp_r']:+.2f} ／ {a['gross_r']:+.2f} ／ {a['n']}")
        rows.append([res["label"].replace("停損：", "").replace("／停利：", "＋")] + cells)
    lines += _table(head, rows)
    best = [
        (v["oos"]["exp_r"], res["label"], v["code"], v["oos"]["n"])
        for res in results for v in res["variants"] if v["oos"].get("n", 0) >= 30
    ]
    lines += ["", "組合代號：" + "、".join(f"{c} {n}" for c, n, *_ in VARIANTS), ""]
    if best:
        r, label, code, n = max(best)
        lines.append(f"樣本外筆數 ≥ 30 的設定中，樣本外期望值最高的是「{label}」的 {code}：{r:+.2f}R（{n} 筆）。")
    else:
        lines.append("沒有任何設定的樣本外筆數達到 30 筆，結論可信度有限。")
    for res in results:
        lines += ["", f"## {res['label']}", ""] + _table(HEAD, summary_rows(res))
    return "\n".join(lines + GUIDE) + "\n"


TRADE_HEAD = ["設定", "組合", "方向", "進場時間", "進場價", "停損價", "停利價", "停損點數", "出場時間", "出場價", "出場原因",
              "ETF淨報酬%", "R", "毛R", "成本佔1R", "關鍵價位", "樣本外"]


def _trade_rows(result: dict):
    for v in result["variants"]:
        for t in v["trades"]:
            yield [result["label"], t.variant, "多" if t.bull else "空", f"{t.entry_time:%Y-%m-%d %H:%M}", t.entry, t.stop,
                   t.target, t.stop_pts, f"{t.exit_time:%Y-%m-%d %H:%M}", round(t.exit, 1), t.reason, t.net_pct, t.r,
                   t.gross_r, t.cost_frac, t.level or "", "是" if t.oos else ""]


def write_outputs(result: dict | list[dict], cfg: Config, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(TAIPEI).strftime("%Y%m%d_%H%M")
    results = result if isinstance(result, list) else [result]
    grid = isinstance(result, list)
    md = out_dir / f"{'grid' if grid else 'report'}_{stamp}.md"
    md.write_text(grid_markdown(results, cfg) if grid else to_markdown(result, cfg), encoding="utf-8")
    tr = out_dir / f"trades_{stamp}.csv"
    with tr.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(TRADE_HEAD)
        for res in results:
            w.writerows(_trade_rows(res))
    return md, tr


def _w(s: str) -> int:
    """終端機顯示寬度：中文字佔兩格。"""
    import unicodedata

    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)


def _print(rows: list[list[str]]) -> None:
    width = [max(_w(r[i]) for r in rows) for i in range(len(rows[0]))]
    for k, r in enumerate(rows):
        print("  ".join(c + " " * (width[i] - _w(c)) for i, c in enumerate(r)))
        if k == 0:
            print("  ".join("-" * w for w in width))


def print_table(result: dict) -> None:
    cols = [0, 1, 3, 4, 5, 9, 10, 11, 12, 13]  # 終端機只印重點欄位
    _print([[HEAD[i] for i in cols]] + [[r[i] for i in cols] for r in summary_rows(result)])


def print_grid(results: list[dict]) -> None:
    head = ["停損＋停利"] + [f"{v['code']} 淨／毛／筆" for v in results[0]["variants"]]
    rows = [head]
    for res in results:
        cells = [("—" if not v["all"].get("n") else f"{v['all']['exp_r']:+.2f}/{v['all']['gross_r']:+.2f}/{v['all']['n']}")
                 for v in res["variants"]]
        rows.append([res["label"].replace("停損：", "").replace("／停利：", "＋")] + cells)
    _print(rows)


__all__ = ["Config", "Trade", "Context", "VARIANTS", "STOP_MODES", "TARGET_MODES", "GRID", "run", "run_grid", "simulate",
           "stats", "load_bars", "to_markdown", "grid_markdown", "write_outputs", "print_table", "print_grid"]
