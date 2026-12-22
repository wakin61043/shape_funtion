"""商品代號：看盤程式可以切換的每一種商品。

代號格式是「種類:富果代碼」，網址、設定檔、最近看過的清單都用它：

    F:TXF         期貨近月連續（TXF＝台指期、CDF＝台積電期…，自動換月）
    C:TXFC7       期貨單一月份
    O:TXO48000A7  選擇權單一履約價
    O:CDO25500XN  股票週選擇權（最後一碼是週別，沒有年份）
    S:2330        股票、ETF（上市、上櫃、興櫃）
    I:IX0001      指數
    W:030001      權證

歷史 K 的查法各不相同：期貨、選擇權用「商品＋到期月份（＋履約價、買賣權）」，股票類直接用代碼。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime

from .contracts import DISPLAY_SYMBOL, MONTH_CODES, NEAR_MONTH, contract_month_of
from .sessions import TAIPEI

KIND_LABELS = {"stock": "股票", "etf": "ETF", "index": "指數", "future": "期貨", "option": "選擇權", "warrant": "權證"}
DEFAULT_ID = "F:TXF"

_ID_RE = re.compile(r"^([FCOSIW]):([A-Z0-9]{2,12})$")
_FUT_RE = re.compile(r"^([A-Z][A-Z0-9]{2})([A-L])(\d)$")
_OPT_RE = re.compile(r"^([A-Z][A-Z0-9]{2})(\d{5})([A-X])([\dJ-N])$")
_NAME_STRIKE_RE = re.compile(r";(\d+(?:\.\d+)?)[買賣]權")
# 股票週選擇權（週三到期）代碼的最後一碼是週別。M、N 核對過富果的到期日，J～L 依順序推得；
# 載入時 with_details 會再用實際到期日確認
WEEK_CODES = "JKLMN"

# 週到期合約的代碼開頭 → 歷史 API 的（商品, 週別）。W＝週三到期、F＝週五到期
WEEKLY = {
    "MX1": ("MXF", "W1"), "MX2": ("MXF", "W2"), "MX4": ("MXF", "W4"), "MX5": ("MXF", "W5"),
    "TX1": ("TXO", "W1"), "TX2": ("TXO", "W2"), "TX4": ("TXO", "W4"), "TX5": ("TXO", "W5"),
    "TXU": ("TXO", "F1"), "TXV": ("TXO", "F2"), "TXX": ("TXO", "F3"), "TXY": ("TXO", "F4"), "TXZ": ("TXO", "F5"),
}


@dataclass(frozen=True, slots=True)
class Instrument:
    id: str
    kind: str  # KIND_LABELS 的鍵
    symbol: str  # 富果代碼；近月連續是商品代碼（TXF），即時資料另外找近月合約
    name: str = ""
    root: str = ""  # 期貨、選擇權：代碼前三碼（週合約與 product 不同，例如 TX1／TXO）
    product: str = ""  # 期貨、選擇權：歷史 API 的商品代碼
    contract_month: str = ""  # 1!（近月連續）、202701、202701W2…
    strikes: tuple[float, ...] = ()  # 選擇權履約價；代碼只有五位數字、小數點位置依商品而定，依序試
    call_put: str = ""  # CALL／PUT
    start: date | None = None  # 上市日（已知時，不必往更早查）

    @property
    def derivative(self) -> bool:
        return self.kind in ("future", "option")

    @property
    def continuous(self) -> bool:
        return self.contract_month == NEAR_MONTH

    @property
    def is_default(self) -> bool:
        return self.id == DEFAULT_ID

    @property
    def display(self) -> str:
        """左上角顯示的代碼。"""
        return DISPLAY_SYMBOL if self.is_default else self.symbol

    def renamed(self, name: str) -> "Instrument":
        return replace(self, name=name) if name else self


def option_month(letter: str, year_digit: str, ref_year: int) -> tuple[str, str]:
    """選擇權月份碼：A～L 買權 1～12 月、M～X 賣權 1～12 月 → (yyyyMM, CALL／PUT)。"""
    n = ord(letter) - ord("A")
    month = contract_month_of(f"TXF{MONTH_CODES[n % 12]}{year_digit}", ref_year)
    return month, "CALL" if n < 12 else "PUT"


def _nearest_month(month: int, today: date) -> str:
    """代碼沒有年份時，取離今天最近的那個月份 → yyyyMM。"""
    now = today.year * 12 + today.month - 1
    n = min((y * 12 + month - 1 for y in (today.year - 1, today.year, today.year + 1)), key=lambda m: abs(m - now))
    return f"{n // 12:04d}{n % 12 + 1:02d}"


def with_details(inst: Instrument, item: dict) -> Instrument:
    """用富果合約清單的內容補上名稱、上市日，並以實際的履約價、到期日取代從代碼推測的。"""
    changes: dict = {}
    if item.get("startDate"):
        changes["start"] = date.fromisoformat(item["startDate"][:10])
    if inst.kind == "option":
        if m := _NAME_STRIKE_RE.search(str(item.get("name") or "")):
            changes["strikes"] = (float(m[1]),)
        if inst.symbol[-1] in WEEK_CODES and item.get("endDate"):
            end = date.fromisoformat(item["endDate"][:10])
            if end.weekday() == 2:  # 遇假日順延時不是週三，算不出第幾週，沿用代碼的
                changes["contract_month"] = f"{end:%Y%m}W{(end.day - 1) // 7 + 1}"
    return replace(inst, **changes).renamed(str(item.get("name") or ""))


def parse(sid: str, today: date | None = None) -> Instrument:
    """代號 → Instrument。格式不對丟 ValueError（代碼會放進富果網址，只接受英數字）。"""
    m = _ID_RE.match(str(sid or DEFAULT_ID).strip().upper())
    if not m:
        raise ValueError(f"商品代號格式不對：{sid}")
    kind, symbol = m.groups()
    sid = f"{kind}:{symbol}"
    today = today or datetime.now(TAIPEI).date()
    year = today.year
    if kind == "S":
        return Instrument(sid, "etf" if symbol.startswith("00") else "stock", symbol)
    if kind == "I":
        return Instrument(sid, "index", symbol)
    if kind == "W":
        return Instrument(sid, "warrant", symbol)
    if kind == "F":
        if len(symbol) != 3:
            raise ValueError(f"期貨商品代碼是三碼：{symbol}")
        return Instrument(sid, "future", symbol, root=symbol, product=symbol, contract_month=NEAR_MONTH)
    if kind == "C":
        f = _FUT_RE.match(symbol)
        if not f:
            raise ValueError(f"不是單一月份期貨代碼：{symbol}")
        root = f[1]
        product, week = WEEKLY.get(root, (root, ""))
        return Instrument(sid, "future", symbol, root=root, product=product,
                          contract_month=contract_month_of(f"TXF{f[2]}{f[3]}", year) + week)
    o = _OPT_RE.match(symbol)
    if not o:
        raise ValueError(f"不是選擇權代碼：{symbol}")
    root = o[1]
    product, week = WEEKLY.get(root, (root, ""))
    if o[4] in WEEK_CODES:
        k = ord(o[3]) - ord("A")
        month, cp = _nearest_month(k % 12 + 1, today), "CALL" if k < 12 else "PUT"
        week = f"W{WEEK_CODES.index(o[4]) + 1}"
    else:
        month, cp = option_month(o[3], o[4], year)
    n = int(o[2])
    return Instrument(sid, "option", symbol, root=root, product=product, contract_month=month + week,
                      strikes=(n,) if product == "TXO" else (n / 10, n, n / 100), call_put=cp)


TXF = parse(DEFAULT_ID).renamed("臺股期貨")
