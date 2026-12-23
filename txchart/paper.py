"""模擬下單：用台指期的即時五檔與成交撮合虛擬委託，記錄部位、損益與保證金。不會送出任何真實委託。

撮合規則（寧可保守，不要比實際好成交）：
- 市價：吃對手方五檔，量超過五檔時其餘以第五檔成交；沒有五檔時用最新成交價再滑 1 點。
- 限價：下單當下就能成交時以對手價成交；掛著的單要對手方報價到價、或成交價「穿過」限價才成交
  （剛好成交在限價時不知道排隊輪不輪得到，不算）。
- 觸價：成交價碰到觸發價後以市價成交。
- 停利／停損跟著部位走：停利比照限價、停損比照觸價，沒平倉前一直有效。一般委託只在當盤有效，收盤自動取消。
- 程式關著或斷線期間，用回補的 1 分 K 補判斷；同一根同時碰到停利與停損當作先停損。
- 近月合約到期（結算日 13:30）自動平倉，以到期前最後成交價代替最後結算價。

小台、微台與大台同一個指數，價格一律用大台（TXF）的報價，只有每點金額、保證金、手續費不同。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time as _time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .contracts import SETTLEMENT_CUTOFF
from .sessions import TAIPEI, bucket_start, session_of

log = logging.getLogger(__name__)

PRODUCTS = {"TX": ("大台", 200), "MTX": ("小台", 50), "TMF": ("微台", 10)}  # 名稱、每點金額
DEFAULT_CAPITAL = 1_000_000
DEFAULT_MARGIN = 701_000  # 大台一口原始保證金（期交所 2026/08/12 公告）；小台為 1/4、微台為 1/20
DEFAULT_FEES = {"TX": 50, "MTX": 25, "TMF": 15}  # 每口單邊手續費，各期貨商不同，可在畫面上改
TAX_RATE = 2  # 期交稅：契約金額的十萬分之二，買賣都收
LIQUIDATION = 0.25  # 權益數低於原始保證金 25% 時代為沖銷
MAX_QTY = 100
MAX_ORDERS = 50
MAX_HISTORY = 1000
SHOWN_HISTORY = 100
BOOK_FRESH = 10.0  # 五檔超過幾秒沒更新就不拿來撮合
QUOTE_FRESH = 60.0  # 這麼久沒有報價視為休市或斷線
SAVE_SECONDS = 30.0
MINUTE = timedelta(minutes=1)

BUY, SELL = 1, -1


class OrderError(ValueError):
    """委託不合規則，訊息直接顯示給使用者。"""


def tax(price: float, point: int, qty: int) -> int:
    return int(price * point * qty * TAX_RATE / 100_000 + 0.5)


def _number(value: Any, name: str, lo: float, hi: float) -> int:
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise OrderError(f"請輸入正確的{name}") from None
    if isinstance(value, bool) or not lo <= num <= hi or num != int(num):
        raise OrderError(f"{name}必須是 {lo:,.0f}～{hi:,.0f} 的整數")
    return int(num)


def _optional(value: Any, name: str, hi: float) -> int | None:
    return None if value in (None, "") else _number(value, name, 1, hi)


def _dt(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(TAIPEI)


def _fresh_state() -> dict[str, Any]:
    return {
        "product": "TX", "fees": dict(DEFAULT_FEES), "margin": DEFAULT_MARGIN,
        "capital": DEFAULT_CAPITAL, "balance": DEFAULT_CAPITAL,
        "position": None, "orders": [], "fills": [], "trades": [],
        "last_seen": None, "last_price": None, "next_id": 1,
    }


class PaperBroker:
    """source 需要 store；有 tape（五檔）、contract（到期日）、now()（示範模式的時鐘）就會用上。

    path 為 None 時不存檔（示範模式、測試）。
    """

    def __init__(self, source, path: Path | None = None):
        self.source = source
        self.path = path
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._listeners: list[Callable[[str, dict], None]] = []
        self._dirty = False  # 委託、部位有變，還沒推給畫面
        self._sent_mark: dict | None = None
        self._last_save = 0.0
        self._price_at = float("-inf")  # 最近一筆即時成交是什麼時候收到的
        self._s = self._load()
        self._tape = getattr(source, "tape", None)
        source.store.subscribe_trade(self._on_trade)
        if self._tape is not None:
            self._tape.subscribe(self._on_tape)

    # ---- 存檔 ---------------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        state = _fresh_state()
        if self.path is None or not self.path.exists():
            return state
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            state.update({k: raw[k] for k in state if k in raw})
            state["fees"] = {**DEFAULT_FEES, **state["fees"]}
            if state["product"] not in PRODUCTS:
                raise ValueError(state["product"])
            for item in (*state["orders"], *([state["position"]] if state["position"] else [])):
                _dt(item["since"])
            return state
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            log.exception("模擬帳戶 %s 讀取失敗，另存備份並重新開始", self.path)
            try:
                os.replace(self.path, self.path.with_suffix(".bad.json"))
            except OSError:
                pass
            return _fresh_state()

    def _save(self) -> None:
        self._last_save = _time.monotonic()
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._s, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            log.exception("模擬帳戶存檔失敗")

    def _changed(self) -> None:
        self._dirty = True
        self._save()

    # ---- 時間與報價 ---------------------------------------------------------
    def _now(self) -> datetime:
        fn = getattr(self.source, "now", None)
        return fn() if fn else datetime.now(TAIPEI)

    def _mark(self) -> float | None:
        """目前價格：最新成交；程式剛開還沒有成交時用最後一根 K 的收盤。"""
        if self._s["last_price"] is not None and _time.monotonic() - self._price_at < QUOTE_FRESH:
            return self._s["last_price"]
        bar = self.source.store.last(1)
        return bar.close if bar else self._s["last_price"]

    def _book(self) -> tuple[list, list] | None:
        """可以拿來撮合的五檔（買, 賣）。試撮、過舊、上一盤留下的都不算。"""
        quote = self._tape.quote() if self._tape is not None else None
        if quote is None or _time.monotonic() - quote.received > BOOK_FRESH:
            return None
        win = session_of(self._now())
        got = session_of(quote.time)
        if win is None or got is None or win.start != got.start:
            return None
        return quote.bids, quote.asks

    def _open_now(self) -> bool:
        """現在有沒有在交易：在交易時段內，而且最近有即時報價（假日、斷線都沒有）。"""
        if session_of(self._now()) is None:
            return False
        return self._book() is not None or _time.monotonic() - self._price_at < QUOTE_FRESH

    def _market_price(self, side: int, qty: int, last: float) -> float:
        book = self._book()
        levels = (book[1] if side == BUY else book[0]) if book else None
        if not levels:
            return last + side
        left, amount = qty, 0.0
        for price, size in levels:
            take = min(left, size)
            amount += take * price
            left -= take
            if left <= 0:
                break
        amount += left * levels[-1][0]
        return round(amount / qty, 2)

    def _triggered_price(self, side: int, qty: int, trade: float) -> float:
        """觸價、停損觸發後的市價：五檔可能還沒跟上這筆成交，所以不會比觸發的成交價好。"""
        return (max if side == BUY else min)(self._market_price(side, qty, trade), trade)

    # ---- 帳戶計算 -----------------------------------------------------------
    @property
    def _point(self) -> int:
        return PRODUCTS[self._s["product"]][1]

    def _margin_per_lot(self) -> float:
        return self._s["margin"] * self._point / PRODUCTS["TX"][1]

    def _signed(self) -> int:
        pos = self._s["position"]
        return pos["side"] * pos["qty"] if pos else 0

    def _account(self) -> dict[str, Any]:
        pos, mark = self._s["position"], self._mark()
        unrealized = 0
        if pos and mark is not None:
            unrealized = round((mark - pos["avg"]) * pos["side"] * pos["qty"] * self._point)
        equity = self._s["balance"] + unrealized
        used = round(abs(self._signed()) * self._margin_per_lot())
        return {
            "last": mark,
            "unrealized": unrealized,
            "equity": equity,
            "used": used,
            "available": equity - used,
            "risk": round(equity / used * 100) if used else None,
        }

    def _check_margin(self, side: int, qty: int) -> None:
        """平倉不需要保證金；新增部位要夠。"""
        now = self._signed()
        after = abs(now + side * qty)
        if after <= abs(now):
            return
        need, equity = round(after * self._margin_per_lot()), self._account()["equity"]
        if equity < need:
            raise OrderError(f"保證金不足：這筆成交後需要 {need:,} 元，目前權益數 {equity:,} 元")

    # ---- 成交 ---------------------------------------------------------------
    def _fill(self, side: int, qty: int, price: float, when: datetime, reason: str,
              tp_pts: int | None = None, sl_pts: int | None = None) -> None:
        """成交一筆，先平反向部位，剩下的開新倉。"""
        s, point = self._s, self._point
        cost = s["fees"][s["product"]] * qty + tax(price, point, qty)
        s["balance"] -= cost
        pos = s["position"]
        left, pnl = qty, None
        if pos and pos["side"] != side:
            closing = min(qty, pos["qty"])
            gross = round((price - pos["avg"]) * pos["side"] * closing * point)
            entry_cost = round(pos["cost"] * closing / pos["qty"])
            exit_cost = round(cost * closing / qty)
            pnl = gross - entry_cost - exit_cost
            s["balance"] += gross
            s["trades"].append({
                "product": s["product"], "side": pos["side"], "qty": closing, "entry": pos["avg"], "exit": price,
                "entry_time": pos["time"], "exit_time": when.isoformat(), "pnl": pnl, "reason": reason,
            })
            pos["qty"] -= closing
            pos["cost"] -= entry_cost
            cost -= exit_cost
            left -= closing
            if pos["qty"] == 0:
                pos = s["position"] = None
        if left:
            contract = getattr(self.source, "contract", None)
            end = getattr(contract, "end_date", None)
            if pos is None:
                pos = s["position"] = {
                    "side": side, "qty": left, "avg": price, "cost": cost, "time": when.isoformat(),
                    "tp": None, "sl": None, "since": when.isoformat(),
                    "contract": getattr(contract, "symbol", None), "expiry": end.isoformat() if end else None,
                }
            else:
                pos["avg"] = round((pos["avg"] * pos["qty"] + price * left) / (pos["qty"] + left), 2)
                pos["qty"] += left
                pos["cost"] += cost
            if tp_pts:
                pos["tp"] = round(pos["avg"] + side * tp_pts)
            if sl_pts:
                pos["sl"] = round(pos["avg"] - side * sl_pts)
            if tp_pts or sl_pts:
                pos["since"] = when.isoformat()
        s["fills"].append({"product": s["product"], "side": side, "qty": qty, "price": price,
                           "time": when.isoformat(), "reason": reason, "pnl": pnl})
        del s["fills"][:-MAX_HISTORY]
        del s["trades"][:-MAX_HISTORY]
        self._changed()

    def _fill_order(self, order: dict, price: float, when: datetime) -> None:
        self._s["orders"].remove(order)
        try:
            self._check_margin(order["side"], order["qty"])
        except OrderError as exc:
            self._note(f"委託取消，{exc}")
            return
        label = {"market": "市價", "limit": "限價", "stop": "觸價"}[order["type"]]
        self._fill(order["side"], order["qty"], price, when, label, order["tp_pts"], order["sl_pts"])

    def _exit(self, price: float, when: datetime, reason: str) -> None:
        pos = self._s["position"]
        self._fill(-pos["side"], pos["qty"], price, when, reason)

    def _note(self, text: str) -> None:
        """自動發生、使用者可能沒看到的事，記在成交紀錄裡。"""
        self._s["fills"].append({"note": text, "time": self._now().isoformat()})
        self._changed()

    # ---- 撮合 ---------------------------------------------------------------
    def _on_trade(self, ts: datetime, price: float) -> None:
        try:
            with self._lock:
                minute = bucket_start(ts, 1)
                self._catch_up(minute)
                self._expire(ts)
                self._s["last_price"], self._price_at = price, _time.monotonic()
                self._s["last_seen"] = ts.isoformat()
                self._match_trade(ts, price)
                self._liquidate(ts)
        except Exception:  # noqa: BLE001（撮合出錯不能影響看盤）
            log.exception("模擬撮合失敗")

    def _match_trade(self, ts: datetime, price: float) -> None:
        pos = self._s["position"]
        if pos:
            side, sl, tp = pos["side"], pos["sl"], pos["tp"]
            if sl is not None and (price - sl) * side <= 0:
                self._exit(self._triggered_price(-side, pos["qty"], price), ts, "停損")
            elif tp is not None and (price - tp) * side > 0:
                self._exit(tp, ts, "停利")
        for o in list(self._s["orders"]):
            opening = o.pop("opening", False)
            if o["type"] == "limit" and (price - o["price"]) * o["side"] < 0:
                # 休市時掛的單，開盤價比限價好就成交在開盤價
                self._fill_order(o, price if opening else o["price"], ts)
            elif o["type"] == "stop" and (price - o["price"]) * o["side"] >= 0:
                self._fill_order(o, self._triggered_price(o["side"], o["qty"], price), ts)

    def _on_tape(self, kind: str, _payload) -> None:
        """五檔更新：對手方報價到價，掛著的限價單與停利就成交。"""
        if kind != "book" or not (self._s["orders"] or self._s["position"]):
            return
        try:
            with self._lock:
                book, seen = self._book(), self._s["last_seen"]
                ts = self._tape.quote().time if book else None
                # 斷線剛恢復、漏掉的 K 還沒補判斷前，先不要用五檔撮合
                if ts is None or seen is None or ts - _dt(seen) > MINUTE:
                    return
                bid, ask = (levels[0][0] if levels else None for levels in book)
                pos = self._s["position"]
                if pos and pos["tp"] is not None:
                    quote = bid if pos["side"] == BUY else ask
                    if quote is not None and (quote - pos["tp"]) * pos["side"] >= 0:
                        self._exit(pos["tp"], ts, "停利")
                for o in list(self._s["orders"]):
                    quote = ask if o["side"] == BUY else bid
                    if o["type"] == "limit" and o["session"] and quote is not None and (quote - o["price"]) * o["side"] <= 0:
                        self._fill_order(o, o["price"], ts)
        except Exception:  # noqa: BLE001
            log.exception("模擬撮合失敗")

    def _catch_up(self, before: datetime | None) -> None:
        """程式關著或斷線時沒收到成交：用這段期間的 1 分 K 補判斷。before 那一分鐘（含）以後不看。"""
        s = self._s
        if s["last_seen"] is None or before is None or not (s["position"] or s["orders"]):
            return
        since = _dt(s["last_seen"]).replace(second=0, microsecond=0)
        if before - since <= MINUTE:
            return
        span = int((before - since) / MINUTE) + 1
        for bar in self.source.store.tail(1, min(span, 50_000), before - MINUTE):
            if bar.time < since:
                continue
            self._expire(bar.time)
            pos = s["position"]
            if pos and bar.time >= _dt(pos["since"]):
                side, sl, tp = pos["side"], pos["sl"], pos["tp"]
                worst, best = (bar.low, bar.high) if side == BUY else (bar.high, bar.low)
                if sl is not None and (worst - sl) * side <= 0:
                    # 開盤就跳過停損價時，成交在開盤價
                    self._exit((min if side == BUY else max)(sl, bar.open) - side, bar.time, "停損")
                elif tp is not None and (best - tp) * side > 0:
                    self._exit(tp, bar.time, "停利")
            for o in list(s["orders"]):
                if bar.time < _dt(o["since"]):
                    continue
                opening = o.pop("opening", False)
                low, high = (bar.low, bar.high) if o["side"] == BUY else (bar.high, bar.low)
                if o["type"] == "limit" and (low - o["price"]) * o["side"] < 0:
                    better = (bar.open - o["price"]) * o["side"] < 0
                    self._fill_order(o, bar.open if opening and better else o["price"], bar.time)
                elif o["type"] == "stop" and (high - o["price"]) * o["side"] >= 0:
                    price = (max if o["side"] == BUY else min)(o["price"], bar.open) + o["side"]
                    self._fill_order(o, price, bar.time)
            s["last_seen"] = (bar.time + MINUTE).isoformat()
            s["last_price"] = bar.close

    def _expire(self, now: datetime, traded: bool = True) -> None:
        """收盤後取消當盤委託；合約到期平倉。traded：now 這個時間確實有成交（不是只看時鐘）。"""
        win = session_of(now)
        for o in list(self._s["orders"]):
            if now < _dt(o["since"]):
                continue
            if o["session"] is None:  # 休市時下的單：下一盤有成交（真的開盤）起算
                if win is not None and traded:
                    o["session"] = win.start.isoformat()
                    o["opening"] = True
            elif (win.start != _dt(o["session"])) if win else now > session_of(_dt(o["session"])).end + MINUTE:
                self._s["orders"].remove(o)
                self._note(f"{'買進' if o['side'] == BUY else '賣出'} {o['qty']} 口 {o['price']:,} 收盤未成交，已取消")
        pos = self._s["position"]
        if pos and pos["expiry"]:
            end = datetime.combine(datetime.fromisoformat(pos["expiry"]).date(), SETTLEMENT_CUTOFF, TAIPEI)
            if now >= end:
                bars = self.source.store.tail(1, 1, end - MINUTE)
                price = bars[0].close if bars and bars[0].time.date() == end.date() else self._s["last_price"] or pos["avg"]
                for o in list(self._s["orders"]):
                    self._s["orders"].remove(o)
                self._exit(price, end, "到期結算")

    def _liquidate(self, ts: datetime) -> None:
        pos = self._s["position"]
        if not pos:
            return
        acct = self._account()
        if acct["equity"] < acct["used"] * LIQUIDATION:
            self._s["orders"].clear()
            self._exit(self._triggered_price(-pos["side"], pos["qty"], acct["last"]), ts, "保證金不足強制平倉")

    # ---- 操作 ---------------------------------------------------------------
    def order(self, side: Any, type_: Any, qty: Any, price: Any = None, tp_pts: Any = None, sl_pts: Any = None) -> dict:
        if side not in ("buy", "sell"):
            raise OrderError("請選擇買進或賣出")
        if type_ not in ("market", "limit", "stop"):
            raise OrderError("不支援的委託種類")
        sign = BUY if side == "buy" else SELL
        with self._lock:
            qty = _number(qty, "口數", 1, MAX_QTY)
            tp_pts, sl_pts = _optional(tp_pts, "停利點數", 9999), _optional(sl_pts, "停損點數", 9999)
            last, live, now = self._mark(), self._open_now(), self._now()
            if last is None:
                raise OrderError("還沒有報價，稍後再試")
            if type_ == "market":
                if not live:
                    raise OrderError("目前沒有即時報價（休市或斷線），市價單無法成交")
                price = None
            else:
                price = _number(price, "價格", max(1, int(last * 0.8)), int(last * 1.2))
                if type_ == "stop" and (price - last) * sign <= 0:
                    where = "高於" if sign == BUY else "低於"
                    raise OrderError(f"觸價{'買進' if sign == BUY else '賣出'}的價格要{where}現價 {last:,.0f}")
            if len(self._s["orders"]) >= MAX_ORDERS:
                raise OrderError(f"最多同時掛 {MAX_ORDERS} 筆委託")
            self._check_margin(sign, qty)
            end = getattr(getattr(self.source, "contract", None), "end_date", None)
            if end and now >= datetime.combine(end, SETTLEMENT_CUTOFF, TAIPEI):
                raise OrderError("近月合約剛到期，正在換到下個月，請等一分鐘再下單")
            win = session_of(now) if live else None
            order = {
                "id": self._s["next_id"], "side": sign, "type": type_, "qty": qty, "price": price,
                "tp_pts": tp_pts, "sl_pts": sl_pts, "since": now.isoformat(),
                "session": win.start.isoformat() if win else None,
            }
            self._s["next_id"] += 1
            self._s["last_seen"] = self._s["last_seen"] or now.isoformat()
            self._s["orders"].append(order)
            if type_ == "market":
                self._fill_order(order, self._market_price(sign, qty, last), now)
            elif type_ == "limit" and live:
                # 限價買在賣一以上（或賣在買一以下）：馬上以對手價成交，不會比限價差
                fill = self._market_price(sign, qty, last)
                if (fill - price) * sign <= 0:
                    self._fill_order(order, fill, now)
            self._changed()
            return self.state()

    def cancel(self, order_id: Any) -> dict:
        with self._lock:
            found = [o for o in self._s["orders"] if o["id"] == order_id]
            if not found:
                raise OrderError("這筆委託已成交或已取消")
            self._s["orders"].remove(found[0])
            self._changed()
            return self.state()

    def close(self) -> dict:
        """市價平倉。"""
        with self._lock:
            pos = self._s["position"]
            if not pos:
                raise OrderError("目前沒有部位")
            if not self._open_now():
                raise OrderError("目前沒有即時報價（休市或斷線），無法平倉")
            self._exit(self._market_price(-pos["side"], pos["qty"], self._mark()), self._now(), "平倉")
            return self.state()

    def protect(self, tp: Any, sl: Any) -> dict:
        """設定部位的停利價、停損價；空白就是取消。"""
        with self._lock:
            pos = self._s["position"]
            if not pos:
                raise OrderError("目前沒有部位")
            side, last = pos["side"], self._mark()
            tp, sl = _optional(tp, "停利價", 999_999), _optional(sl, "停損價", 999_999)
            if tp is not None and (tp - last) * side <= 0:
                raise OrderError(f"停利價要{'高於' if side == BUY else '低於'}現價 {last:,.0f}")
            if sl is not None and (sl - last) * side >= 0:
                raise OrderError(f"停損價要{'低於' if side == BUY else '高於'}現價 {last:,.0f}")
            pos.update(tp=tp, sl=sl, since=self._now().isoformat())
            self._changed()
            return self.state()

    def configure(self, product: Any = None, fee: Any = None, margin: Any = None) -> dict:
        """切換大台／小台／微台，改手續費（目前商品每口單邊）與大台原始保證金。"""
        with self._lock:
            s = self._s
            if product is not None and product != s["product"]:
                if product not in PRODUCTS:
                    raise OrderError("不支援的商品")
                if s["position"] or s["orders"]:
                    raise OrderError("有部位或委託時不能切換大小台，請先平倉並取消委託")
            fee = s["fees"][product or s["product"]] if fee is None else _number(fee, "手續費", 0, 10_000)
            margin = s["margin"] if margin is None else _number(margin, "保證金", 1, 100_000_000)
            s["product"] = product or s["product"]
            s["fees"][s["product"]] = fee
            s["margin"] = margin
            self._changed()
            return self.state()

    def reset(self, capital: Any = None) -> dict:
        """清掉部位、委託與紀錄，用新的本金重新開始；手續費、保證金設定保留。"""
        with self._lock:
            capital = self._s["capital"] if capital is None else _number(capital, "本金", 1, 10_000_000_000)
            keep = {k: self._s[k] for k in ("product", "fees", "margin", "last_seen", "last_price")}
            self._s = {**_fresh_state(), **keep, "capital": capital, "balance": capital}
            self._changed()
            return self.state()

    # ---- 讀取 ---------------------------------------------------------------
    def state(self) -> dict[str, Any]:
        with self._lock:
            s = self._s
            wins = [t["pnl"] for t in s["trades"] if t["pnl"] > 0]
            losses = [t["pnl"] for t in s["trades"] if t["pnl"] <= 0]
            stats = {
                "count": len(s["trades"]),
                "win_rate": round(len(wins) / len(s["trades"]) * 100) if s["trades"] else None,
                "profit_factor": round(sum(wins) / -sum(losses), 2) if sum(losses) else None,
            }
            out = {
                **{k: s[k] for k in ("product", "margin", "capital", "balance", "position", "orders")},
                "fee": s["fees"][s["product"]],
                "point": self._point,
                "margin_per_lot": round(self._margin_per_lot()),
                "products": {k: v[0] for k, v in PRODUCTS.items()},
                "realized": s["balance"] - s["capital"],
                "fills": s["fills"][-SHOWN_HISTORY:][::-1],
                "stats": stats,
                **self._account(),
            }
            return json.loads(json.dumps(out))

    # ---- 背景執行 -----------------------------------------------------------
    def subscribe(self, listener: Callable[[str, dict], None]) -> None:
        """listener("paper", 完整狀態) 或 listener("paper_mark", 只有隨價格變的數字)。"""
        self._listeners.append(listener)

    def tick(self) -> None:
        """每半秒：休市時補判斷漏掉的 K、收盤取消委託，並把變動推給畫面。"""
        with self._lock:
            now = self._now()
            newest = self.source.store.last(1)
            if newest is not None:  # K 棒還沒載入前不處理，才不會漏判斷就先結算
                if _time.monotonic() - self._price_at > QUOTE_FRESH:
                    done = newest.time + MINUTE
                    self._catch_up(done if done <= now else newest.time)
                    self._expire(now, traded=False)
                if (self._s["position"] or self._s["orders"]) and _time.monotonic() - self._last_save > SAVE_SECONDS:
                    self._save()
            dirty, self._dirty = self._dirty, False
            if dirty:
                event, data = "paper", self.state()
                self._sent_mark = self._account()
            else:
                event, data = "paper_mark", self._account()
                if data == self._sent_mark:
                    return
                self._sent_mark = data
        for fn in self._listeners:
            fn(event, data)

    def start(self) -> None:
        threading.Thread(target=self._run, name="paper", daemon=True).start()

    def _run(self) -> None:
        while not self._stop.wait(0.5):
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                log.exception("模擬帳戶更新失敗")

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            self._save()
