"""分析模組註冊表：每個模組輸入 K 棒、輸出圖形（shapes.py）。

新增模組只要寫一個 shapes(bars, **params) 函式並加進 MODULES。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..models import Bar
from . import fibonacci, order_blocks, patterns, sr_zones
from .shapes import Shape


@dataclass(frozen=True)
class Module:
    key: str
    name: str
    fn: Callable[..., list[Shape]]
    defaults: dict[str, Any] = field(default_factory=dict)


MODULES: dict[str, Module] = {
    m.key: m
    for m in (
        Module("ob", "訂單塊", order_blocks.shapes, {"swing": 5, "max_each": 4, "show_broken": False}),
        Module("fib", "斐波那契", fibonacci.shapes, {"lookback": 120, "extensions": False}),
        Module("sr", "支撐壓力", sr_zones.shapes, {"swing": 5, "lookback": 400, "tolerance_atr": 0.6, "min_touches": 2, "max_zones": 5}),
        Module("pattern", "型態", patterns.shapes, {"swing": 4, "tolerance_atr": 0.8, "min_depth_atr": 1.5, "max_patterns": 4}),
    )
}


def run(bars: Sequence[Bar], enabled: Sequence[str], params: dict[str, dict] | None = None) -> dict[str, list[Shape]]:
    params = params or {}
    out: dict[str, list[Shape]] = {}
    for key in enabled:
        mod = MODULES.get(key)
        if mod is None:
            continue
        out[key] = mod.fn(bars, **{**mod.defaults, **params.get(key, {})})
    return out
