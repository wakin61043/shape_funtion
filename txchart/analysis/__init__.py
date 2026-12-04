"""分析模組註冊表：每個模組輸入 K 棒、輸出圖形（shapes.py）。

新增模組只要寫一個 shapes(bars, **params) 函式，並在 MODULES 加上參數定義。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from ..models import Bar
from . import fibonacci, order_blocks, patterns, sr_zones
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


def run(bars: Sequence[Bar], enabled: Sequence[str], params: dict[str, dict] | None = None) -> dict[str, list[Shape]]:
    params = params or {}
    out: dict[str, list[Shape]] = {}
    for key in enabled:
        mod = MODULES.get(key)
        if mod is None:
            continue
        out[key] = mod.fn(bars, **mod.clean(params.get(key)))
    return out
