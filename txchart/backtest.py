"""背離組合回測：台指期 10 分 K 的訊號 → 00631L 當沖（先買後賣／先賣後買）。

比較五種組合（條件逐步加上去），看每加一層條件，扣掉成本後是否真的比較好：
    A 純 RSI 背離           B 背離＋CHoCH
    C 背離＋掃流動性         D 背離＋掃流動性＋關鍵價位      E 全部（D＋CHoCH）

交易規則（與下單匣一致）：
* 訊號那根 K 收完後，下一根開盤進場；只在日盤 09:05～13:15 進場（結算日 13:00 前），一次只持有一筆。
* 00631L 約為台灣50 的 2 倍：ETF 含費用虧 1% 停損、扣費用賺 2% 停利，換算成台指期要走
    停損 (1% − 成本) ÷ 2、停利 (2% + 成本) ÷ 2；成本預設 0.25%（手續費 2.8 折來回、證交稅 0.1%、進出各滑 1 檔）。
* 同一根同時碰到停損與停利，當作先停損（保守）；13:25 前沒出場就以 13:15 那根的收盤出清。
* 結果以 R 表示（1R＝停損 1%）。00631L 追蹤台灣50 而不是加權指數、且有折溢價，換算只是估計。
"""

from __future__ import annotations

import csv
import json
import logging
import time as _time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .analysis.confluence import Candidate, detect, passes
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


@dataclass(frozen=True)
class Config:
    tf: int = 10
    lev: float = 2.0
    etf_sl: float = 1.0  # %
    etf_tp: float = 2.0  # %
    cost: float = 0.25  # %，00631L 一趟來回
    entry_from: time = time(9, 5)
    no_new: time = time(13, 15)
    flat: time = time(13, 25)
    rsi_period: int = 14
    swing: int = 3
    tolerance_atr: float = 0.25
    choch_wait: int = 6
    oos_frac: float = 0.3  # 最後這個比例的交易日當樣本外


@dataclass
class Trade:
    variant: str
    bull: bool
    entry_time: datetime
    entry: float
    exit_time: datetime
    exit: float
    reason: str  # STOP / TARGET / EOD
    net_pct: float
    r: float
    level: str | None
    oos: bool = False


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


def simulate(
    bars: Sequence[Bar], cands: Sequence[Candidate], code: str, need: tuple[bool, bool, bool], cfg: Config
) -> list[Trade]:
    need_sweep, need_level, need_choch = need
    sl_pct = (cfg.etf_sl - cfg.cost) / cfg.lev / 100
    tp_pct = (cfg.etf_tp + cfg.cost) / cfg.lev / 100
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
        stop = entry * (1 - sl_pct) if c.bull else entry * (1 + sl_pct)
        target = entry * (1 + tp_pct) if c.bull else entry * (1 - tp_pct)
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
        move = (exit_px / entry - 1) * (1 if c.bull else -1)
        net = cfg.lev * move * 100 - cfg.cost
        trades.append(Trade(code, c.bull, bars[e].time, entry, bars[exit_i].time + step, exit_px, reason,
                            round(net, 4), round(net / cfg.etf_sl, 4), c.level))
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
        "total_r": sum(rs),
        "pf": sum(wins) / -sum(losses) if sum(losses) < 0 else None,
        "max_dd_r": dd,
        "max_streak": worst,
        "per_month": n / max(len(months), 1),
        "targets": sum(t.reason == "TARGET" for t in trades) / n,
        "stops": sum(t.reason == "STOP" for t in trades) / n,
    }


def run(bars: Sequence[Bar], cfg: Config) -> dict:
    cands = detect(bars, cfg.rsi_period, cfg.swing, tolerance_atr=cfg.tolerance_atr, choch_wait=cfg.choch_wait)
    days = sorted({b.time.date() for b in bars if session_of(b.time) and session_of(b.time).session is Session.DAY})
    split = days[int(len(days) * (1 - cfg.oos_frac))] if days else None
    result = {"bars": len(bars), "start": bars[0].time if bars else None, "end": bars[-1].time if bars else None,
              "split": split, "candidates": len(cands), "variants": []}
    for code, name, *need in VARIANTS:
        trades = simulate(bars, cands, code, tuple(need), cfg)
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


def summary_rows(result: dict) -> list[list[str]]:
    rows = []
    for v in result["variants"]:
        a, i, o = v["all"], v["is"], v["oos"]
        rows.append([
            f"{v['code']} {v['name']}", _fmt(a, "n", "int"), _fmt(a, "per_month", "1"), _fmt(a, "win_rate", "pct"),
            _fmt(a, "exp_r"), _fmt(a, "pf", "x"), _fmt(a, "total_r"), _fmt(a, "max_dd_r", "x"),
            _fmt(i, "exp_r"), _fmt(o, "exp_r"), _fmt(o, "n", "int"),
        ])
    return rows


HEAD = ["組合", "筆數", "每月", "勝率", "期望值R", "獲利因子", "總R", "最大回撤R", "樣本內R", "樣本外R", "樣本外筆數"]


def to_markdown(result: dict, cfg: Config) -> str:
    sl = (cfg.etf_sl - cfg.cost) / cfg.lev
    tp = (cfg.etf_tp + cfg.cost) / cfg.lev
    lines = [
        "# 背離組合回測（台指期 %d 分 K → 00631L 當沖）" % cfg.tf,
        "",
        f"- 資料：{result['start']:%Y-%m-%d %H:%M} ～ {result['end']:%Y-%m-%d %H:%M}，共 {result['bars']} 根；背離候選 {result['candidates']} 個",
        f"- 樣本外：{result['split']} 之後（最後 {cfg.oos_frac:.0%} 的交易日）",
        f"- ETF 停損 −{cfg.etf_sl}%（含費用）、停利 +{cfg.etf_tp}%（扣費用），成本 {cfg.cost}%，槓桿 {cfg.lev} 倍 "
        f"→ 台指期停損 {sl:.3f}%、停利 {tp:.3f}%",
        f"- RSI {cfg.rsi_period}、轉折左右各 {cfg.swing} 根、關鍵價位容許 {cfg.tolerance_atr} ATR、CHoCH 最多等 {cfg.choch_wait} 根",
        f"- 進場 {cfg.entry_from:%H:%M}～{cfg.no_new:%H:%M}（結算日 13:00 前），{cfg.flat:%H:%M} 前出清，一次一筆",
        "",
        "| " + " | ".join(HEAD) + " |",
        "|" + "---|" * len(HEAD),
    ]
    lines += ["| " + " | ".join(r) + " |" for r in summary_rows(result)]
    lines += ["", "## 多空分開", "", "| 組合 | 做多筆數 | 做多期望值R | 做空筆數 | 做空期望值R |", "|---|---|---|---|---|"]
    for v in result["variants"]:
        lines.append(f"| {v['code']} | {_fmt(v['long'], 'n', 'int')} | {_fmt(v['long'], 'exp_r')} | "
                     f"{_fmt(v['short'], 'n', 'int')} | {_fmt(v['short'], 'exp_r')} |")
    lines += [
        "",
        "## 怎麼看",
        "",
        "- 期望值R > 0 才代表扣掉成本後有優勢；1R＝一次停損（ETF 虧 1%）。打平所需勝率約 33%（賺 2R、賠 1R）。",
        "- 先看「樣本外R」：樣本內好、樣本外變差一半以上，通常是運氣或過度配適。",
        "- 樣本外筆數少於 30 筆時，結果的誤差很大，不要只憑這個下結論。",
        "- 00631L 追蹤台灣50 而不是加權指數，盤中也有折溢價；這裡用台指期漲跌 × 2 估算，實際會有差距。",
    ]
    return "\n".join(lines) + "\n"


def write_outputs(result: dict, cfg: Config, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(TAIPEI).strftime("%Y%m%d_%H%M")
    md = out_dir / f"report_{stamp}.md"
    md.write_text(to_markdown(result, cfg), encoding="utf-8")
    tr = out_dir / f"trades_{stamp}.csv"
    with tr.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["組合", "方向", "進場時間", "進場價", "出場時間", "出場價", "出場原因", "ETF淨報酬%", "R", "關鍵價位", "樣本外"])
        for v in result["variants"]:
            for t in v["trades"]:
                w.writerow([t.variant, "多" if t.bull else "空", f"{t.entry_time:%Y-%m-%d %H:%M}", t.entry,
                            f"{t.exit_time:%Y-%m-%d %H:%M}", round(t.exit, 1), t.reason, t.net_pct, t.r, t.level or "",
                            "是" if t.oos else ""])
    return md, tr


def _w(s: str) -> int:
    """終端機顯示寬度：中文字佔兩格。"""
    import unicodedata

    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)


def print_table(result: dict) -> None:
    rows = [HEAD] + summary_rows(result)
    width = [max(_w(r[i]) for r in rows) for i in range(len(HEAD))]
    for k, r in enumerate(rows):
        print("  ".join(c + " " * (width[i] - _w(c)) for i, c in enumerate(r)))
        if k == 0:
            print("  ".join("-" * w for w in width))


__all__ = ["Config", "Trade", "VARIANTS", "run", "simulate", "stats", "load_bars", "to_markdown", "write_outputs",
           "print_table"]
