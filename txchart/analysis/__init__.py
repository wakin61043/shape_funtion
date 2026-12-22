"""分析模組註冊表：每個模組輸入 K 棒、輸出圖形（shapes.py）。

新增模組只要寫一個 shapes(bars, **params) 函式，並在 MODULES 加上參數定義。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from ..models import Bar
from . import confluence, fibonacci, fvg, liquidity, order_blocks, patterns, premium_discount, sr_zones, structure, vwap
from .market import Market, use
from .shapes import Shape


@dataclass(frozen=True)
class Param:
    key: str
    label: str
    type: str  # "int" | "float" | "bool"
    default: Any
    min: float | None = None
    max: float | None = None
    step: float | None = None
    help: str = ""

    def coerce(self, value: Any) -> Any:
        """把外部輸入轉成正確型別並限制在範圍內；無法轉換時用預設值。"""
        try:
            if self.type == "bool":
                if isinstance(value, str):
                    return value.strip().lower() in ("1", "true", "yes", "on")
                return bool(value)
            v = int(round(float(value))) if self.type == "int" else float(value)
        except (TypeError, ValueError):
            return self.default
        if self.min is not None:
            v = max(v, type(v)(self.min))
        if self.max is not None:
            v = min(v, type(v)(self.max))
        return v


@dataclass(frozen=True)
class Module:
    key: str
    name: str
    fn: Callable[..., list[Shape]]
    params: tuple[Param, ...]

    @property
    def defaults(self) -> dict[str, Any]:
        return {p.key: p.default for p in self.params}

    def clean(self, values: dict[str, Any] | None) -> dict[str, Any]:
        values = values or {}
        return {p.key: p.coerce(values[p.key]) if p.key in values else p.default for p in self.params}

    def describe(self) -> dict[str, Any]:
        return {"key": self.key, "name": self.name, "params": [asdict(p) for p in self.params]}


SWING_HELP = "左右各幾根 K 都比它低（高）才算轉折點；越大越只抓大波段"

MODULES: dict[str, Module] = {
    m.key: m
    for m in (
        Module("ob", "訂單塊", order_blocks.shapes, (
            Param("swing", "轉折判定 K 數", "int", 5, 2, 20, 1, SWING_HELP),
            Param("max_each", "多空各顯示幾個", "int", 4, 1, 10, 1, "只顯示最近的幾個"),
            Param("show_broken", "顯示已失效的", "bool", False, help="已被收盤穿越的訂單塊以虛線淡色顯示"),
            Param("displacement_atr", "位移 K 門檻（ATR 倍數）", "float", 1.0, 0.0, 3.0, 0.1,
                  "突破段至少要有一根實體這麼大的同向 K 才算訂單塊；0 = 不過濾"),
            Param("show_breaker", "顯示破壞塊", "bool", True, help="被收盤穿越的訂單塊角色互換：多方 OB 變壓力、空方 OB 變支撐"),
        )),
        Module("ms", "市場結構", structure.shapes, (
            Param("swing", "轉折判定 K 數", "int", 5, 2, 20, 1, SWING_HELP),
            Param("max_events", "顯示幾次突破", "int", 6, 1, 20, 1, "BOS＝順勢突破，CHoCH＝逆勢突破（趨勢轉變）"),
            Param("close_break", "以收盤價判定突破", "bool", True, help="關閉則影線超過就算突破"),
            Param("show_swings", "標示 HH/HL/LH/LL", "bool", True),
        )),
        Module("fvg", "FVG 缺口", fvg.shapes, (
            Param("min_size_atr", "最小缺口（ATR 倍數）", "float", 0.3, 0.0, 3.0, 0.1, "小於這個大小的缺口不顯示"),
            Param("max_each", "多空各顯示幾個", "int", 3, 1, 10, 1, "只顯示最近、尚未回補的（IFVG 也套用）"),
            Param("show_ce", "顯示 50% 中線（CE）", "bool", True),
            Param("show_ifvg", "顯示反轉缺口（IFVG）", "bool", True, help="收盤穿過整個缺口後角色互換"),
            Param("merge", "合併連續缺口", "bool", True),
        )),
        Module("liq", "流動性", liquidity.shapes, (
            Param("swing", "轉折判定 K 數", "int", 3, 2, 20, 1, SWING_HELP),
            Param("tolerance_atr", "等高等低容許差（ATR 倍數）", "float", 0.25, 0.05, 2.0, 0.05),
            Param("max_levels", "多空各顯示幾條", "int", 4, 1, 10, 1),
            Param("show_sweeps", "標示掃蕩（假突破）", "bool", True, help="影線穿過轉折點但收盤收回"),
            Param("show_session", "顯示前一盤高低", "bool", True, help="日盤、夜盤各算一盤"),
        )),
        Module("pd", "溢價折價", premium_discount.shapes, (
            Param("swing", "轉折判定 K 數", "int", 5, 2, 20, 1, SWING_HELP),
            Param("show_pd", "顯示溢價／折價區", "bool", True, help="最近一段波段的上半部為溢價、下半部為折價"),
            Param("show_ote", "顯示 OTE（0.618～0.786）", "bool", True),
        )),
        Module("vwap", "VWAP", vwap.shapes, (
            Param("max_sessions", "顯示幾盤", "int", 2, 1, 10, 1, "日盤、夜盤各自從開盤重新累計"),
            Param("band1", "內通道（σ 倍數）", "float", 1.0, 0.0, 4.0, 0.5, "0 = 不顯示"),
            Param("band2", "外通道（σ 倍數）", "float", 2.0, 0.0, 4.0, 0.5, "0 = 不顯示"),
            Param("or_minutes", "開盤區間（分鐘）", "int", 30, 0, 120, 5, "0 = 不顯示"),
        )),
        Module("conf", "背離組合", confluence.shapes, (
            Param("rsi_period", "RSI 週期", "int", 14, 2, 50, 1, "建議與 RSI 副圖相同"),
            Param("swing", "轉折判定 K 數", "int", 3, 2, 10, 1, "背離的兩個轉折左右各幾根；越大訊號越少、越晚出現"),
            Param("need_sweep", "要求掃流動性", "bool", True, help="第二個低點刺破第一個低點、收盤又收回（頂背離鏡像）"),
            Param("need_level", "要求關鍵價位", "bool", True,
                  help="第二個低點碰到前一盤高低、前日日盤高低、開盤區間高低或 VWAP ±2σ"),
            Param("tolerance_atr", "關鍵價位容許（ATR 倍數）", "float", 0.25, 0.05, 1.0, 0.05),
            Param("need_choch", "要求 CHoCH 確認", "bool", True, help="背離確認後，收盤站上低點後的反彈高點（頂背離：跌破回落低點）才標"),
            Param("choch_wait", "CHoCH 最多等幾根", "int", 6, 1, 30, 1),
            Param("max_signals", "最多顯示幾個", "int", 8, 1, 30, 1),
        )),
        Module("fib", "斐波那契", fibonacci.shapes, (
            Param("lookback", "波段範圍（K 數）", "int", 120, 20, 1000, 10, "在最近幾根 K 內找最高與最低點"),
            Param("extensions", "顯示延伸位", "bool", False, help="加畫 1.272 與 1.618"),
        )),
        Module("sr", "支撐壓力", sr_zones.shapes, (
            Param("swing", "轉折判定 K 數", "int", 5, 2, 20, 1, SWING_HELP),
            Param("lookback", "統計範圍（K 數）", "int", 400, 50, 1500, 50, "只用最近幾根 K 的轉折點"),
            Param("tolerance_atr", "合併容許（ATR 倍數）", "float", 0.6, 0.1, 3.0, 0.1, "價差在此範圍內的轉折點歸為同一區，也決定區間厚度"),
            Param("min_touches", "最少觸及次數", "int", 2, 2, 10, 1),
            Param("max_zones", "最多顯示幾區", "int", 5, 1, 15, 1),
        )),
        Module("pattern", "型態", patterns.shapes, (
            Param("swing", "轉折判定 K 數", "int", 4, 2, 20, 1, SWING_HELP),
            Param("tolerance_atr", "兩頂（兩肩）容許差（ATR 倍數）", "float", 0.8, 0.1, 3.0, 0.1),
            Param("min_depth_atr", "最小深度（ATR 倍數）", "float", 1.5, 0.5, 5.0, 0.1, "頂與頸線的最小距離，太淺的不算"),
            Param("max_patterns", "最多顯示幾個", "int", 4, 1, 10, 1),
        )),
    )
}


def run(
    bars: Sequence[Bar], enabled: Sequence[str], params: dict[str, dict] | None = None, market: Market | None = None
) -> dict[str, list[Shape]]:
    """market：商品的交易時段與價格小數位，沒給就是台指期。"""
    params = params or {}
    out: dict[str, list[Shape]] = {}
    with use(market):
        for key in enabled:
            mod = MODULES.get(key)
            if mod is None:
                continue
            out[key] = mod.fn(bars, **mod.clean(params.get(key)))
    return out
