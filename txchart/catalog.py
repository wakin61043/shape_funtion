"""商品清單與搜尋：富果行情 API 看得到的股票、ETF、指數、權證、期貨、選擇權。

清單每天向富果下載一次（約十幾次盤中 API 查詢，與歷史行情的額度分開），存在 ~/.txchart/cache/catalog.json；
其中一類下載失敗（例如方案沒有權限）時沿用上次的，不影響其他類。
富果清晨會先清空當天的股票清單（2026-12-24 06:59 實測：上市、上櫃 0 筆、興櫃 1 筆，而且回傳的是成功），所以：
- 每天 08:30 才換新清單，在那之前沿用前一天的；
- 某一部分（例如上市股票）是空的或突然少一半以上，就算沒下載完整：沿用上次的，稍後自動再試。
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path

from .config import user_dir
from .contracts import is_monthly_future
from .instruments import DEFAULT_ID, KIND_LABELS, WEEKLY, parse, with_details
from .sessions import TAIPEI, Session

log = logging.getLogger(__name__)

VERSION = 3  # 清單的抓法改變時加一，舊快取就會重新下載
READY_AT = timedelta(hours=8, minutes=30)  # 每天這個時間起才下載當天的清單
RETRY_SECONDS = 60  # 一份清單都還沒有時
RETRY_EMPTY_SECONDS = 300  # 有哪一部分回傳空清單時
RETRY_PARTIAL_SECONDS = 1800  # 只有部分類別失敗（多半是方案權限）時
KIND_ORDER = {k: i for i, k in enumerate(KIND_LABELS)}
# 常用俗名，富果的名稱裡沒有
ALIASES = {
    "F:TXF": "大台 台指期 台指近 台指近月 FITXN*1", "F:MXF": "小台 小型台指期", "F:TMF": "微台 微型台指期",
    "I:IX0001": "大盤 加權指數 台股 TAIEX", "I:IX0043": "櫃買指數 OTC",
}
POPULAR = ("F:TXF", "F:MXF", "F:TMF", "I:IX0001", "S:2330", "S:0050", "F:CDF")


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text)).upper().replace("臺", "台")


class Item:
    __slots__ = ("id", "symbol", "name", "kind", "note", "_symbol", "_name", "_text", "_rank")

    def __init__(self, id: str, symbol: str, name: str, kind: str, note: str = "", extra: str = ""):
        self.id, self.symbol, self.name, self.kind, self.note = id, symbol, name, kind, note
        self._symbol, self._name = normalize(symbol), normalize(name)
        self._text = normalize(" ".join((symbol, name, note, KIND_LABELS[kind], extra, ALIASES.get(id, ""))))
        # 同分時：股票、ETF、指數、期貨（近月連續優先）、選擇權、權證，再依代碼
        self._rank = (KIND_ORDER[kind], 0 if id.startswith("F:") else 1, symbol)

    def score(self, tokens: list[str]) -> tuple | None:
        if not all(t in self._text for t in tokens):
            return None
        q = tokens[0]
        if q == self._symbol:
            s = 0
        elif q == self._name:
            s = 1
        elif self._symbol.startswith(q):
            s = 2
        elif self._name.startswith(q):
            s = 3
        elif q in self._name:
            s = 4
        else:
            s = 5
        return (s, *self._rank)

    def to_json(self) -> dict:
        return {"id": self.id, "symbol": "FITXN*1" if self.id == DEFAULT_ID else self.symbol, "name": self.name,
                "kind": self.kind, "kind_label": KIND_LABELS[self.kind], "note": self.note}


def search_items(items: Iterable[Item], query: str, kind: str = "") -> list[Item]:
    """空白分隔的每個詞都要符合；沒輸入時列出常用商品（有選種類就列該種類）。"""
    tokens = normalize(query).split()
    pool = [it for it in items if not kind or it.kind == kind]
    if tokens:
        found = [(s, it) for it in pool if (s := it.score(tokens)) is not None]
        return [it for _, it in sorted(found, key=lambda x: x[0])]
    if kind:
        return sorted(pool, key=lambda it: it._rank)
    by_id = {it.id: it for it in pool}
    return [by_id[k] for k in POPULAR if k in by_id]


class Incomplete(Exception):
    """富果回傳成功，但有幾部分是空的或明顯不足。rows 是可用的，missing 是不足的那幾部分（備註欄的文字）。"""

    def __init__(self, rows: list[list[str]], missing: list[str]):
        super().__init__(f"富果回傳的{'、'.join(missing)}清單是空的或不完整")
        self.rows, self.missing = rows, missing


# ---- 富果回傳 → [id, symbol, name, kind, note, extra] -------------------------
def _stocks(gw) -> list[list[str]]:
    rows, missing = [], []
    # 上櫃、興櫃一定要連 exchange 一起給，只給 market 會回傳空清單
    for label, where in (("上市", {"market": "TSE"}), ("創新板", {"market": "TIB"}),
                         ("上櫃", {"market": "OTC", "exchange": "TPEx"}), ("興櫃", {"market": "ESB", "exchange": "TPEx"})):
        items = gw.stock_tickers("EQUITY", **where)
        if not items:
            missing.append(label)
        for it in items:
            sym = it.get("symbol", "")
            rows.append([f"S:{sym}", sym, it.get("name", ""), "etf" if sym.startswith("00") else "stock", label, ""])
    if missing:
        raise Incomplete(rows, missing)
    return rows


def _by_exchange(gw, type_: str, prefix: str, kind: str) -> list[list[str]]:
    rows, missing = [], []
    for exchange, label in (("TWSE", "上市"), ("TPEx", "上櫃")):
        items = gw.stock_tickers(type_, exchange=exchange)
        if not items:
            missing.append(label)
        for it in items:
            sym = it.get("symbol", "")
            rows.append([f"{prefix}:{sym}", sym, it.get("name", ""), kind, label, ""])
    if missing:
        raise Incomplete(rows, missing)
    return rows


def _month_label(contract_month: str) -> str:
    """202701 → 2027/01；202701W2 → 2027/01 第2週（三）；F 為週五到期。"""
    out = f"{contract_month[:4]}/{contract_month[4:6]}"
    if len(contract_month) > 6:
        out += f" 第{contract_month[7:]}週（{'三' if contract_month[6] == 'W' else '五'}）"
    return out


def _derivatives(gw, type_: str) -> list[list[str]]:
    prefix = "O" if type_ == "OPTION" else "C"
    products = {p.get("symbol", ""): p for p in gw.products(type_)}
    tickers = gw.tickers(None, Session.DAY, type_) or gw.tickers(None, Session.NIGHT, type_)
    rows, months, skipped = [], {}, []
    for it in tickers:
        sym = it.get("symbol", "")
        try:
            inst = parse(f"{prefix}:{sym}")
        except ValueError:
            if "/" not in sym:  # 價差合約（TXFA7/B7）本來就不列
                skipped.append(sym)
            continue
        inst = with_details(inst, it)
        product = products.get(inst.root) or products.get(inst.product) or {}
        name = str(it.get("name") or product.get("name") or sym)
        note = _month_label(inst.contract_month)
        extra = f"{product.get('name', '')} {product.get('underlyingSymbol') or ''}"
        if type_ == "OPTION":
            note += " 買權" if inst.call_put == "CALL" else " 賣權"
            extra += f" {inst.strikes[0]:g} {inst.call_put}"
        elif is_monthly_future(sym, inst.root) and inst.root not in WEEKLY:
            months.setdefault(inst.root, (product.get("name") or name.rstrip("0123456789"), extra))
        rows.append([inst.id, sym, name, inst.kind, note, extra])
    if skipped:
        log.warning("商品清單：略過 %d 個看不懂的合約代碼，例如 %s", len(skipped), "、".join(skipped[:5]))
    near = [[f"F:{root}", root, name, "future", "近月連續", extra] for root, (name, extra) in months.items()]
    return near + rows


GROUPS = {
    "stock": _stocks,
    "index": lambda gw: _by_exchange(gw, "INDEX", "I", "index"),
    "warrant": lambda gw: _by_exchange(gw, "WARRANT", "W", "warrant"),
    "future": lambda gw: _derivatives(gw, "FUTURE"),
    "option": lambda gw: _derivatives(gw, "OPTION"),
}
BY_MARKET = ("stock", "index", "warrant")  # 備註欄是市場別（上市、上櫃…）的種類


def _check_shrunk(rows: list[list[str]], old: list[list[str]], missing: list[str]) -> None:
    """某個市場比上次少一半以上，不會是正常下市：當作沒下載完整。"""
    now, before = Counter(r[4] for r in rows), Counter(r[4] for r in old)
    short = [label for label, n in before.items() if now[label] * 2 < n]
    if missing := list(dict.fromkeys((*missing, *short))):
        raise Incomplete([r for r in rows if r[4] not in short], missing)


_SAFE_ID = re.compile(r"^[FCOSIW]:[A-Z0-9]{2,12}$")


class Catalog:
    def __init__(self, gw, path: Path | None = None):
        self.gw = gw
        self.path = path or user_dir() / "cache" / "catalog.json"
        self._lock = threading.Lock()
        self._day: str | None = None
        self._groups: dict[str, list[list[str]]] = {}
        self._items: dict[str, Item] = {}
        self._loading = False
        self._next_try = 0.0
        self.failed: list[str] = []
        self._empty = False  # 上次下載有哪一部分是空的
        self._read()

    # ---- 下載與快取 ---------------------------------------------------------
    def _read(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self._set(raw["groups"], raw["day"] if raw.get("version") == VERSION else None)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            log.warning("商品清單快取損毀，重新下載")

    def _set(self, groups: dict[str, list[list[str]]], day: str | None) -> None:
        items: dict[str, Item] = {}
        for rows in groups.values():
            for row in rows:
                if _SAFE_ID.match(row[0]):
                    items.setdefault(row[0], Item(*row))
        with self._lock:
            self._groups, self._items, self._day = groups, items, day

    def refresh(self) -> None:
        """重新下載全部清單（同步）。"""
        groups = dict(self._groups)
        failed = []
        self._empty = False
        for key, load in GROUPS.items():
            try:
                missing: list[str] = []
                try:
                    rows = load(self.gw)
                except Incomplete as exc:
                    rows, missing = exc.rows, exc.missing
                if key in BY_MARKET:
                    _check_shrunk(rows, groups.get(key, []), missing)
                elif not rows:
                    raise Incomplete([], [KIND_LABELS[key]])
                groups[key] = rows
            except Incomplete as exc:
                if key in BY_MARKET:  # 不足的市場沿用上次的，其他的照樣更新
                    groups[key] = exc.rows + [r for r in groups.get(key, []) if r[4] in exc.missing]
                log.warning("商品清單（%s）不完整：%s，先沿用上次的", key, exc)
                failed.append(key)
                self._empty = True
            except Exception as exc:  # noqa: BLE001
                log.warning("商品清單（%s）下載失敗：%s", key, exc)
                failed.append(key)
        self.failed = failed
        complete = not failed
        self._set(groups, self._today() if complete else self._day)
        log.info("商品清單：%d 項%s", len(self._items), "" if complete else f"（{'、'.join(failed)} 沒有更新）")
        if groups:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps({"version": VERSION, "day": self._day or "", "groups": groups}, ensure_ascii=False), encoding="utf-8")
                tmp.replace(self.path)
            except OSError:
                log.warning("商品清單快取寫入失敗")

    @staticmethod
    def _today() -> str:
        """清單的日期：08:30 換日。"""
        return (datetime.now(TAIPEI) - READY_AT).date().isoformat()

    def ensure(self) -> None:
        """清單不是今天的就在背景更新；失敗過的話隔一段時間才再試。"""
        with self._lock:
            if self._loading or self._day == self._today() or time.monotonic() < self._next_try:
                return
            self._loading = True

        def run() -> None:
            try:
                self.refresh()
            finally:
                with self._lock:
                    self._loading = False
                    wait = RETRY_SECONDS if not self._items else RETRY_EMPTY_SECONDS if self._empty else RETRY_PARTIAL_SECONDS
                    self._next_try = time.monotonic() + wait

        threading.Thread(target=run, name="catalog", daemon=True).start()

    # ---- 搜尋 ---------------------------------------------------------------
    def __len__(self) -> int:
        return len(self._items)

    def search(self, query: str, kind: str = "", limit: int = 50) -> dict:
        self.ensure()
        with self._lock:
            items, loading = self._items, self._loading
        hits = search_items(items.values(), query, kind)
        return {"items": [it.to_json() for it in hits[:limit]], "total": len(hits), "ready": bool(items),
                "loading": loading, "failed": [KIND_LABELS[k] for k in self.failed]}
