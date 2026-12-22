"""台指期合約代碼與近月判斷。

代碼格式：TXF + 月份字母（A=1 … L=12）+ 年份末碼，例如 TXFL6 = 2026 年 12 月。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time

from .sessions import TAIPEI, to_taipei

MONTH_CODES = "ABCDEFGHIJKL"
_SYMBOL_RE = re.compile(r"^(?P<root>[A-Z][A-Z0-9]{2})(?P<month>[A-L])(?P<year>\d)$")

# 結算日近月合約 13:30 收盤，之後改看下一個月份
SETTLEMENT_CUTOFF = time(13, 30)

# 看盤商品：台指期近月、日夜盤合併（XQ／三竹的 FITXN*1）。
# 富果沒有這個代碼，對應方式：歷史 K 用富果近月連續 contractMonth=1!（日盤＋夜盤），
# 即時與今日盤中資料用當下的近月合約（例：TXFL6）。
DISPLAY_SYMBOL = "FITXN*1"
NEAR_MONTH = "1!"


@dataclass(frozen=True, slots=True)
class Contract:
    symbol: str
    end_date: date

    @property
    def contract_month(self) -> str:
        """富果歷史 API 的 contractMonth（yyyyMM）。"""
        return contract_month_of(self.symbol, ref_year=self.end_date.year)


def contract_month_of(symbol: str, ref_year: int) -> str:
    m = _SYMBOL_RE.match(symbol)
    if not m:
        raise ValueError(f"不是單一月份期貨代碼：{symbol}")
    month = MONTH_CODES.index(m["month"]) + 1
    digit = int(m["year"])
    # 用參考年份補回十位數，取最接近的那個年份
    base = ref_year - ref_year % 10
    candidates = (base - 10 + digit, base + digit, base + 10 + digit)
    year = min(candidates, key=lambda y: abs(y - ref_year))
    return f"{year:04d}{month:02d}"


def is_monthly_future(symbol: str, root: str = "TXF") -> bool:
    m = _SYMBOL_RE.match(symbol)
    return bool(m) and m["root"] == root


def pick_front_month(
    tickers: list[dict], now: datetime | None = None, root: str = "TXF", cutoff: time = SETTLEMENT_CUTOFF
) -> Contract:
    """從富果 intraday/tickers 回傳的 data 中選出近月合約。"""
    now = to_taipei(now or datetime.now(TAIPEI))
    today = now.date()
    contracts: list[Contract] = []
    for item in tickers:
        sym = item.get("symbol", "")
        end = item.get("endDate") or item.get("settlementDate")
        if not end or not is_monthly_future(sym, root):
            continue
        contracts.append(Contract(sym, date.fromisoformat(end[:10])))

    def still_trading(c: Contract) -> bool:
        if c.end_date > today:
            return True
        if c.end_date == today:
            return now.timetz().replace(tzinfo=None) < cutoff
        return False

    live = sorted((c for c in contracts if still_trading(c)), key=lambda c: c.end_date)
    if not live:
        raise LookupError(f"找不到可交易的 {root} 月份合約")
    return live[0]
