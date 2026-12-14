"""下單匣：00631L（元大台灣50正2）當沖的紀律與風控。

只負責算數與把關，不會下單。所有判斷都在程式端完成，前端只顯示結果；
就算前端被改，進場紀錄仍會被這裡擋下（除非以「違規補登」記錄）。

資料存在 ~/.txchart/discipline.json（可用環境變數 TXCHART_HOME 改位置）：
    {"version": 1, "cfg": {...}, "days": {"2026-12-14": {...}}, "trades": {"t...": {...}}}

價格一律以「分」為單位的整數（30.15 元 → 3015），金額以元為單位的整數，避免浮點誤差。
費率依 2026-11 制度：手續費 0.1425% × 折數（買賣各收、無條件捨去、單筆最低 20 元）；
00631L 屬槓反 ETF，賣出證交稅 0.1%（當沖不減半）；ETF 跳動單位 50 元以下 0.01、以上 0.05。
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .sessions import TAIPEI

log = logging.getLogger(__name__)

FEE_RATE = 0.001425
LOT = 1000
MAX_LOTS = 999

# 設定：鍵 → (預設, 型別, 最小, 最大)
CFG_SPEC: dict[str, tuple[Any, str, float, float]] = {
    "capital": (2_000_000, "int", 10_000, 1_000_000_000),
    "cash": (2_000_000, "int", 0, 1_000_000_000),
    "discount": (None, "float", 0.01, 1.0),  # None = 尚未設定，閘門會擋
    "min_fee": (20, "int", 0, 1000),
    "risk_pct": (0.5, "float", 0.05, 5.0),
    "day_pct": (1.0, "float", 0.1, 10.0),
    "week_pct": (3.0, "float", 0.1, 30.0),
    "month_pct": (6.0, "float", 0.1, 50.0),
    "max_trades": (3, "int", 1, 20),
    "loss_cool": (10, "int", 0, 240),
    "cool2": (30, "int", 0, 240),
    "stop_pct": (1.0, "float", 0.1, 10.0),
    "tp_pct": (2.0, "float", 0.1, 20.0),
    "slip": (1, "int", 0, 10),
    "max_lots": (0, "int", 0, MAX_LOTS),
    "no_new": ("13:15", "hm", 9 * 60, 13 * 60 + 30),
    "flat": ("13:25", "hm", 9 * 60, 13 * 60 + 30),
    "cap_lock": (True, "bool", 0, 0),
}
DEFAULT_CFG = {k: v[0] for k, v in CFG_SPEC.items()}

REGIMES = {
    "trend": ("趨勢日：開盤跳空大、在前日區間外", 1.0),
    "range": ("盤整日：開在前日區間內", 0.5),
    "event": ("事件日：有重大公布或結算", 0.5),
    "unclear": ("看不清楚：資料矛盾或缺漏", 0.0),
}
REASONS = {"STOP": "碰到停損", "TARGET": "碰到停利", "EOD": "收盤前出清", "MANUAL": "手動提前出場"}
SELF_VIOLATIONS = ("停損往不利方向移動", "攤平或加碼", "沒在券商端掛停損", "到停損價沒出場（扛單）")
MANUAL_CHECKS = {
    "rule": "訊號來自已經收完的 5 分K，完全符合我寫下的規則",
    "broker": "成交後馬上在券商端掛好停損與停利（券商主機觸發，不是本機）",
    "revenge": "這筆不是為了賺回剛才的虧損",
    "room": "進場方向到下一個支撐壓力的距離，至少是停損距離的 2 倍",
    "short": "我有「買賣現沖」資格，也知道漲停鎖死會有券差風險",
}
STRATEGIES = ("開盤區間突破", "VWAP 回測", "支撐壓力反彈", "其他")
OPEN_MIN = 9 * 60 + 5  # 09:00 那根 5 分K 要到 09:05 才收完
HM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def store_path() -> Path:
    home = os.environ.get("TXCHART_HOME")
    base = Path(home) if home else Path.home() / ".txchart"
    return base / "discipline.json"


# ---- 小工具 -----------------------------------------------------------------
def hm_to_min(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def third_wednesday(d: date) -> date:
    first = d.replace(day=1)
    return first + timedelta(days=(2 - first.weekday()) % 7 + 14)


def to_cents(v: Any) -> int:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(f) or f <= 0 or f >= 10_000:
        return 0
    return round(f * 100)


def _coerce(key: str, value: Any) -> Any:
    default, kind, lo, hi = CFG_SPEC[key]
    if kind == "bool":
        return value if isinstance(value, bool) else default
    if kind == "hm":
        if isinstance(value, str) and HM_RE.match(value) and lo <= hm_to_min(value) <= hi:
            return value
        return default
    if value is None or value == "":
        return default
    try:
        x = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(x) or x < lo or x > hi:
        return default
    return int(round(x)) if kind == "int" else x


def normalize_cfg(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    return {k: _coerce(k, raw.get(k, DEFAULT_CFG[k])) for k in CFG_SPEC}


# ---- 成本與價位 -------------------------------------------------------------
def tick(cents: float) -> int:
    return 1 if cents < 5000 else 5


def fee(amount: int, cfg: dict) -> int:
    return max(cfg["min_fee"], math.floor(amount * FEE_RATE * (cfg["discount"] or 1.0) + 1e-9))


def round_trip(side: str, entry: int, exit_: int, lots: int, cfg: dict) -> dict[str, int]:
    """一次當沖來回：先買後賣 side=long，先賣後買 side=short。"""
    long = side == "long"
    buy = (entry if long else exit_) * 10 * lots
    sell = (exit_ if long else entry) * 10 * lots
    fb, fs, tax = fee(buy, cfg), fee(sell, cfg), sell // 1000
    return {"gross": sell - buy, "cost": fb + fs + tax, "net": sell - buy - fb - fs - tax}


def _align(v: float, up: bool) -> int:
    t = tick(v)
    return (math.ceil(v / t - 1e-9) if up else math.floor(v / t + 1e-9)) * t


def levels(side: str, entry: int, cfg: dict) -> tuple[int, int]:
    """固定百分比停損停利，往對自己不利的方向對齊跳動單位（風險估大不估小）。"""
    long = side == "long"
    raw_stop = entry * (1 - cfg["stop_pct"] / 100) if long else entry * (1 + cfg["stop_pct"] / 100)
    raw_tp = entry * (1 + cfg["tp_pct"] / 100) if long else entry * (1 - cfg["tp_pct"] / 100)
    return (_align(raw_stop, up=not long), _align(raw_tp, up=long))


def worst_prices(side: str, entry: int, stop: int, cfg: dict) -> tuple[int, int]:
    s = cfg["slip"]
    if side == "long":
        return entry + s * tick(entry), stop - s * tick(stop)
    return entry - s * tick(entry), stop + s * tick(stop)


def loss_for(side: str, entry: int, stop: int, lots: int, cfg: dict) -> int:
    w_en, w_ex = worst_prices(side, entry, stop, cfg)
    return -round_trip(side, w_en, w_ex, lots, cfg)["net"]


# ---- 存檔與主要邏輯 ---------------------------------------------------------
class DisciplineStore:
    def __init__(self, path: Path | None = None, clock: Callable[[], datetime] | None = None):
        self.path = path or store_path()
        self.clock = clock or (lambda: datetime.now(TAIPEI))
        self._lock = threading.RLock()
        self._data = self._load()

    # 存取 --------------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        empty = {"version": 1, "cfg": dict(DEFAULT_CFG), "days": {}, "trades": {}}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return empty
        except (OSError, ValueError):
            # 日誌不能默默消失：壞檔改名保留，再從空白開始
            backup = self.path.with_name(f"discipline.corrupt-{int(time.time())}.json")
            try:
                os.replace(self.path, backup)
                log.error("下單匣紀錄 %s 讀取失敗，已改名為 %s 保留", self.path, backup.name)
            except OSError:
                log.exception("下單匣紀錄讀取失敗，也無法改名保留：%s", self.path)
            return empty
        if not isinstance(raw, dict):
            return empty
        days = raw.get("days") if isinstance(raw.get("days"), dict) else {}
        trades = raw.get("trades") if isinstance(raw.get("trades"), dict) else {}
        return {
            "version": 1,
            "cfg": normalize_cfg(raw.get("cfg")),
            "days": {k: v for k, v in days.items() if isinstance(v, dict)},
            "trades": {k: v for k, v in trades.items() if isinstance(v, dict) and "date" in v and "status" in v},
        }

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            log.exception("下單匣紀錄儲存失敗：%s", self.path)
            raise

    @property
    def cfg(self) -> dict[str, Any]:
        return self._data["cfg"]

    # 狀態 --------------------------------------------------------------
    def context(self, now: datetime | None = None) -> dict[str, Any]:
        now = now or self.clock()
        with self._lock:
            return self._ctx(now)

    def _ctx(self, now: datetime) -> dict[str, Any]:
        cfg, d = self.cfg, now.date()
        ds = d.isoformat()
        day = self._data["days"].get(ds)
        trades = list(self._data["trades"].values())
        real = [t for t in trades if t.get("mode") != "sim"]
        closed = [t for t in real if t["status"] == "closed"]
        tdy = [t for t in real if t["date"] == ds]
        tc = sorted((t for t in tdy if t["status"] == "closed"), key=lambda t: t["exit_time"])
        day_loss = sum(-t["net"] for t in tc if t["net"] < 0)
        consec = 0
        for t in reversed(tc):
            if t["net"] >= 0:
                break
            consec += 1
        last = tc[-1] if tc else None
        wk, mo = monday(d), ds[:7]
        in_week = lambda t: monday(date.fromisoformat(t["date"])) == wk  # noqa: E731
        week_net = sum(t["net"] for t in closed if in_week(t))
        month_net = sum(t["net"] for t in closed if t["date"][:7] == mo)
        week_viol = sum(1 for t in real if in_week(t) and t.get("viol"))
        prev = max((t["date"] for t in real if t["date"] < ds), default=None)
        prev_viol = sum(1 for t in real if t["date"] == prev and t.get("viol")) if prev else 0

        eq = day.get("equity") if day else None
        ready = bool(eq and day.get("regime") in REGIMES)
        base = (min(eq, cfg["capital"]) if cfg["cap_lock"] else eq) if eq else None
        lim = (
            {k: base * cfg[p] / 100 for k, p in (("trade", "risk_pct"), ("day", "day_pct"), ("week", "week_pct"), ("month", "month_pct"))}
            if base
            else None
        )
        settle = third_wednesday(d) == d
        no_new = "13:00" if settle and hm_to_min(cfg["no_new"]) > 780 else cfg["no_new"]
        mult = REGIMES[day["regime"]][1] if ready else 0.0
        pen = 0.5 if prev_viol else 1.0
        now_min = now.hour * 60 + now.minute + now.second / 60
        open_t = next((t for t in trades if t["status"] == "open"), None)

        st, why, until = "ok", "所有條件正常，照規則做", None
        if not ready:
            st, why = "wait", "先完成今天的盤前設定"
        elif week_net <= -lim["week"]:
            st, why = "halt", "本週淨虧損達上限，停到下週一"
        elif month_net <= -lim["month"]:
            st, why = "halt", "本月淨虧損達上限，停到下個月 1 日"
        elif day_loss >= lim["day"]:
            st, why = "halt", "今天的虧損額度用完了"
        elif consec >= 3:
            st, why = "halt", "連續虧損 3 筆，今天到此為止"
        elif len(tdy) >= cfg["max_trades"]:
            st, why = "halt", f"今天已做 {len(tdy)} 筆，達到上限"
        elif week_viol >= 2:
            st, why = "sim", "本週違規 2 次，剩下的交易日只能做模擬單"
        elif mult == 0:
            st, why = "halt", "盤勢看不清楚，今天不做"
        elif last and last["net"] < 0:
            end = hm_to_min(last["exit_time"]) + (cfg["cool2"] if consec >= 2 else cfg["loss_cool"])
            if now_min < end:
                st, until = "cool", end
                why = "連續虧損 2 筆，強制冷卻" if consec >= 2 else "剛停損，先冷卻"

        return {
            "date": ds, "weekday": "一二三四五六日"[d.weekday()], "now_min": now_min,
            "ready": ready, "equity": eq, "base": base, "limits": lim, "mult": mult, "pen": pen,
            "day_loss": day_loss, "consec": consec, "trades_today": len(tdy), "week_net": week_net,
            "month_net": month_net, "week_viol": week_viol, "prev_viol": prev_viol,
            "settle": settle, "no_new": no_new, "flat": cfg["flat"], "open": open_t,
            "state": st, "why": why, "until": until,
        }

    # 張數 --------------------------------------------------------------
    def calc(self, side: str, entry: int, ctx: dict) -> dict[str, Any] | None:
        cfg, lim = self.cfg, ctx["limits"]
        if entry <= 0 or lim is None:
            return None
        stop, tp = levels(side, entry, cfg)
        w_en, w_ex = worst_prices(side, entry, stop, cfg)

        def loss(n: int) -> int:
            return -round_trip(side, w_en, w_ex, n, cfg)["net"]

        parts = {
            "trade": lim["trade"] * ctx["mult"] * ctx["pen"],
            "day": lim["day"] - ctx["day_loss"],
            "week": lim["week"] + min(0, ctx["week_net"]),
            "month": lim["month"] + min(0, ctx["month_net"]),
        }
        budget = max(0, math.floor(min(parts.values())))
        n = budget // loss(1) if loss(1) > 0 else 0
        while n < MAX_LOTS and loss(n + 1) <= budget:
            n += 1
        while n > 0 and loss(n) > budget:
            n -= 1
        caps = []
        cash_cap = math.floor(cfg["cash"] / (w_en * 10 * (1 + FEE_RATE)))
        if cash_cap < n:
            n, caps = cash_cap, caps + ["交割現金"]
        if cfg["max_lots"] and cfg["max_lots"] < n:
            n, caps = cfg["max_lots"], caps + ["張數上限"]
        be = 0
        if n:
            t = tick(entry)
            for k in range(1, 400):
                ex = entry + k * t if side == "long" else entry - k * t
                if round_trip(side, entry, ex, n, cfg)["net"] > 0:
                    be = k + 2 * cfg["slip"]
                    break
        return {
            "stop": stop, "tp": tp, "lots": n, "budget": budget, "parts": parts, "caps": caps,
            "loss": loss(n) if n else loss(1), "tp_net": round_trip(side, entry, tp, n, cfg)["net"] if n else 0,
            "be_ticks": be, "settle_cash": math.ceil(n * w_en * 10 * (1 + FEE_RATE)),
        }

    def gate(self, req: dict, now: datetime | None = None, entry: int | None = None) -> dict[str, Any]:
        """回傳 {plan, checks, manual, go, fails}。req: side, mode, entry, signal, checks{...}。"""
        now = now or self.clock()
        with self._lock:
            ctx = self._ctx(now)
            side = "short" if req.get("side") == "short" else "long"
            sim = req.get("mode") == "sim"
            en = entry if entry is not None else to_cents(req.get("entry"))
            plan = self.calc(side, en, ctx)
            signal = str(req.get("signal") or "").strip()
            cfg = self.cfg
            checks = [
                ("fee", "手續費折數已設定", cfg["discount"] is not None, "到「設定」填入你的實際折數"),
                ("pre", "今天的盤前已完成", ctx["ready"], "先到「盤前」完成設定"),
                ("regime", "盤勢可以交易", ctx["mult"] > 0, "盤勢看不清楚，今天不做"),
                ("circuit", "模擬單不受熔斷限制" if sim else "熔斷狀態允許交易", sim or ctx["state"] == "ok", ctx["why"]),
                ("time", f"在可開新倉的時間內（09:05–{ctx['no_new']}）",
                 OPEN_MIN <= ctx["now_min"] < hm_to_min(ctx["no_new"]), "這個時間不能開新倉"),
                ("flat", "沒有未平倉部位", ctx["open"] is None, "先處理目前的持倉，不加碼、不攤平"),
                ("lots", "可做張數至少 1 張", bool(plan and plan["lots"] >= 1),
                 "預算不足 1 張就不做，不能縮小停損去湊" if plan else "先輸入預計進場價"),
                ("signal", "已寫下訊號依據", len(signal) >= 6, "寫清楚是哪一根K、什麼條件"),
            ]
            need = [k for k in MANUAL_CHECKS if k != "short" or side == "short"]
            got = req.get("checks") if isinstance(req.get("checks"), dict) else {}
            manual_ok = all(got.get(k) is True for k in need)
            fails = [h for _, _, ok, h in checks if not ok]
            if not manual_ok:
                fails.append("下單前的自我確認還沒全部勾選")
            return {
                "plan": plan,
                "checks": [{"key": k, "label": lab, "ok": bool(ok), "hint": h} for k, lab, ok, h in checks],
                "manual": [{"key": k, "label": MANUAL_CHECKS[k]} for k in need],
                "go": not fails, "fails": fails, "side": side, "mode": "sim" if sim else "real",
            }

    # 寫入動作 ------------------------------------------------------------
    def update_cfg(self, patch: dict) -> dict[str, Any]:
        with self._lock:
            merged = {**self.cfg, **{k: v for k, v in patch.items() if k in CFG_SPEC}}
            self._data["cfg"] = normalize_cfg(merged)
            self._save()
        return self.state()

    def save_day(self, req: dict, now: datetime | None = None) -> dict[str, Any]:
        now = now or self.clock()
        ds = now.date().isoformat()
        with self._lock:
            old = dict(self._data["days"].get(ds) or {"date": ds})
            if "equity" in req or "regime" in req:
                try:
                    eq = int(float(req.get("equity")))
                except (TypeError, ValueError):
                    raise ValueError("盤前淨值格式不對") from None
                if eq <= 0 or req.get("regime") not in REGIMES:
                    raise ValueError("請填盤前淨值並選擇盤勢")
                old.update(equity=eq, regime=req["regime"])
            for k in ("events", "levels", "review"):
                if k in req:
                    old[k] = str(req[k] or "")[:2000]
            for k in ("c1", "c2"):
                if k in req:
                    old[k] = bool(req[k])
            self._data["days"][ds] = old
            self._save()
        return self.state(now)

    def enter(self, req: dict, now: datetime | None = None) -> dict[str, Any]:
        """記錄進場。一般進場必須通過閘門；violation=True 為「違規補登」，照記但標記違規。"""
        now = now or self.clock()
        with self._lock:
            ctx = self._ctx(now)
            if ctx["open"]:
                raise ValueError("已經有持倉，先記錄出場")
            fill = to_cents(req.get("fill"))
            try:
                lots = int(req.get("lots"))
            except (TypeError, ValueError):
                lots = 0
            if fill <= 0 or not 1 <= lots <= MAX_LOTS:
                raise ValueError("請填實際成交價與張數")
            g = self.gate(req, now, entry=fill)
            plan, viol = g["plan"], []
            if req.get("violation"):
                viol.append("未經閘門")
            elif not g["go"]:
                raise ValueError("閘門未通過：" + "；".join(g["fails"]))
            if plan is None:
                viol.append("未完成盤前設定")
            elif lots > plan["lots"]:
                if not req.get("violation"):
                    raise ValueError(f"以成交價重算後最多 {plan['lots']} 張")
                viol.append("超過可做張數")
            side = g["side"]
            stop, tp = levels(side, fill, self.cfg)
            day = self._data["days"].get(ctx["date"]) or {}
            strategy = req.get("strategy") if req.get("strategy") in STRATEGIES else "其他"
            t = {
                "id": "t" + uuid.uuid4().hex[:12], "date": ctx["date"], "mode": g["mode"], "side": side,
                "strategy": strategy, "signal": str(req.get("signal") or "").strip()[:300],
                "regime": day.get("regime", ""), "entry_time": now.strftime("%H:%M"), "entry": fill,
                "stop": stop, "tp": tp, "lots": lots, "risk": loss_for(side, fill, stop, lots, self.cfg),
                "status": "open", "viol": viol, "gate_fails": g["fails"] if req.get("violation") else [],
            }
            self._data["trades"][t["id"]] = t
            self._save()
        return self.state(now)

    def exit(self, req: dict, now: datetime | None = None) -> dict[str, Any]:
        now = now or self.clock()
        with self._lock:
            t = next((x for x in self._data["trades"].values() if x["status"] == "open"), None)
            if t is None:
                raise ValueError("目前沒有持倉")
            ex = to_cents(req.get("price"))
            if ex <= 0:
                raise ValueError("請填出場價")
            tm = str(req.get("time") or now.strftime("%H:%M"))
            if not HM_RE.match(tm):
                raise ValueError("出場時間格式要像 10:35")
            if t["date"] == now.date().isoformat() and tm < t["entry_time"]:
                raise ValueError(f"出場時間不能早於進場時間 {t['entry_time']}")
            reason = req.get("reason") if req.get("reason") in REASONS else "MANUAL"
            viol = list(t.get("viol") or [])
            for v in req.get("violations") or []:
                if v in SELF_VIOLATIONS and v not in viol:
                    viol.append(v)
            gap = (self.cfg["slip"] + 1) * tick(t["stop"])
            beyond = ex < t["stop"] - gap if t["side"] == "long" else ex > t["stop"] + gap
            if beyond and "到停損價沒出場（扛單）" not in viol:
                viol.append("到停損價沒出場（扛單）")
            if hm_to_min(tm) > hm_to_min(self.cfg["flat"]) and "超過出清時間" not in viol:
                viol.append("超過出清時間")
            r = round_trip(t["side"], t["entry"], ex, t["lots"], self.cfg)
            t.update(
                status="closed", exit=ex, exit_time=tm, reason=reason, viol=viol,
                gross=r["gross"], cost=r["cost"], net=r["net"],
                r=round(r["net"] / t["risk"], 3) if t["risk"] else 0.0,
                note=str(req.get("note") or "").strip()[:500],
            )
            self._save()
        return self.state(now)

    def delete(self, trade_id: str) -> dict[str, Any]:
        with self._lock:
            if self._data["trades"].pop(str(trade_id), None) is None:
                raise ValueError("找不到這筆紀錄")
            self._save()
        return self.state()

    # 讀取 --------------------------------------------------------------
    def rules(self) -> list[str]:
        c = self.cfg
        cap = "，而且不超過本金基準" if c["cap_lock"] else ""
        return [
            f"沒有停損就不進場。停損固定為進場價 −{c['stop_pct']:g}%、停利 +{c['tp_pct']:g}%，成交後立刻在券商端掛單，停損只能往有利方向移。",
            f"風險用「盤前淨值」計算{cap}：單筆 {c['risk_pct']:g}%、單日 {c['day_pct']:g}%、單週 {c['week_pct']:g}%、單月 {c['month_pct']:g}%。盤中的獲利不會增加任何額度。",
            "張數由停損距離反推，無條件捨去；不足 1 張就不做，不能為了湊張數縮小停損。",
            f"一次只能有一筆持倉，不加碼、不攤平。每天最多 {c['max_trades']} 筆，{c['no_new']} 後不開新倉，{c['flat']} 前全部出清。",
            f"虧損出場後冷卻 {c['loss_cool']} 分；連虧 2 筆冷卻 {c['cool2']} 分；連虧 3 筆或達單日上限，今天停止。",
            "違規的代價：隔天單筆風險減半；同一週違規 2 次，剩下的交易日只能做模擬單。",
            "每筆都要記錄，收盤後寫檢討。每月看一次「違規・賺」，那是最需要戒掉的。",
        ]

    def state(self, now: datetime | None = None) -> dict[str, Any]:
        now = now or self.clock()
        with self._lock:
            ctx = self._ctx(now)
            real_closed = [t for t in self._data["trades"].values() if t.get("mode") != "sim" and t["status"] == "closed"]
            return json.loads(json.dumps({
                "cfg": self.cfg,
                "day": self._data["days"].get(ctx["date"]),
                "ctx": ctx,
                "rules": self.rules(),
                "regimes": {k: v[0] for k, v in REGIMES.items()},
                "reasons": REASONS,
                "self_violations": SELF_VIOLATIONS,
                "strategies": STRATEGIES,
                "equity_hint": self.cfg["capital"] + sum(t["net"] for t in real_closed),
                # Render 等雲端主機的硬碟在重啟或重新部署時會清空，紀錄留不住
                "ephemeral": bool(os.environ.get("RENDER")),
            }))

    def journal(self, scope: str = "month", now: datetime | None = None) -> dict[str, Any]:
        now = now or self.clock()
        d = now.date()
        wk, mo = monday(d), d.isoformat()[:7]
        with self._lock:
            closed = [dict(t) for t in self._data["trades"].values() if t["status"] == "closed"]
        def keep(t: dict) -> bool:
            if scope == "sim":
                return t.get("mode") == "sim"
            if t.get("mode") == "sim":
                return False
            if scope == "week":
                return monday(date.fromisoformat(t["date"])) == wk
            if scope == "month":
                return t["date"][:7] == mo
            return True
        rows = sorted((t for t in closed if keep(t)), key=lambda t: (t["date"], t["entry_time"]))
        wins = [t for t in rows if t["net"] > 0]
        losses = [t for t in rows if t["net"] <= 0]
        sw, sl = sum(t["net"] for t in wins), sum(t["net"] for t in losses)
        streak = best = 0
        for t in rows:
            streak = streak + 1 if t["net"] < 0 else 0
            best = max(best, streak)
        cost = sum(t["cost"] for t in rows)
        gross_pos = sum(t["gross"] for t in rows if t["gross"] > 0)
        n = len(rows)
        quad = {"ok_win": [0, 0], "ok_loss": [0, 0], "viol_win": [0, 0], "viol_loss": [0, 0]}
        for t in rows:
            k = ("viol_" if t.get("viol") else "ok_") + ("win" if t["net"] > 0 else "loss")
            quad[k][0] += 1
            quad[k][1] += t["net"]
        by_day: dict[str, int] = {}
        for t in closed:
            if t.get("mode") != "sim":
                by_day[t["date"]] = by_day.get(t["date"], 0) + t["net"]
        return {
            "scope": scope,
            "stats": {
                "n": n, "win_rate": len(wins) / n if n else None, "net": sw + sl,
                "avg_win": sw / len(wins) if wins else None, "avg_loss": sl / len(losses) if losses else None,
                "exp_r": sum(t.get("r", 0) for t in rows) / n if n else None,
                "pf": sw / -sl if sl else None, "max_streak": best, "cost": cost,
                "cost_ratio": cost / gross_pos if gross_pos else None,
                "compliance": sum(1 for t in rows if not t.get("viol")) / n if n else None,
            },
            "quad": quad,
            "days": [[k, by_day[k]] for k in sorted(by_day)[-20:]],
            "rows": list(reversed(rows))[:300],
        }

    def csv(self) -> str:
        head = ["日期", "模式", "方向", "策略", "訊號依據", "盤勢", "進場時間", "進場價", "停損", "停利", "張數",
                "出場時間", "出場價", "出場原因", "毛損益", "成本", "淨損益", "R", "違規", "備註"]
        q = lambda v: '"' + str("" if v is None else v).replace('"', '""') + '"'  # noqa: E731
        px = lambda c: f"{c / 100:.2f}" if c else ""  # noqa: E731
        with self._lock:
            trades = sorted(self._data["trades"].values(), key=lambda t: (t["date"], t["entry_time"]))
            lines = [",".join(head)]
            for t in trades:
                lines.append(",".join(q(v) for v in [
                    t["date"], "模擬" if t.get("mode") == "sim" else "實單", "先買後賣" if t["side"] == "long" else "先賣後買",
                    t.get("strategy"), t.get("signal"), t.get("regime"), t["entry_time"], px(t["entry"]), px(t["stop"]),
                    px(t["tp"]), t["lots"], t.get("exit_time"), px(t.get("exit")), REASONS.get(t.get("reason"), ""),
                    t.get("gross"), t.get("cost"), t.get("net"), t.get("r"), "；".join(t.get("viol") or []), t.get("note"),
                ]))
        return "﻿" + "\r\n".join(lines) + "\r\n"  # BOM 讓 Excel 正確顯示中文
