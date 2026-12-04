"""分析模組的共用輸出格式：前端只認得這幾種圖形。

style 是語意名稱（例如 "ob-bull"），顏色由前端決定，維持紅漲綠跌一致。
end=None 表示延伸到圖表最右側。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(slots=True)
class Box:
    start: datetime
    end: datetime | None
    top: float
    bottom: float
    style: str
    label: str = ""
    faded: bool = False
    kind: str = field(default="box", init=False)


@dataclass(slots=True)
class HLine:
    start: datetime
    end: datetime | None
    price: float
    style: str
    label: str = ""
    dashed: bool = False
    kind: str = field(default="hline", init=False)


@dataclass(slots=True)
class Polyline:
    points: list[tuple[datetime, float]]
    style: str
    label: str = ""
    dashed: bool = False
    kind: str = field(default="polyline", init=False)


@dataclass(slots=True)
class Marker:
    time: datetime
    price: float
    above: bool
    style: str
    text: str
    kind: str = field(default="marker", init=False)


@dataclass(slots=True)
class Text:
    """純文字標籤（例如 HH/HL），above=True 畫在價格上方。"""

    time: datetime
    price: float
    text: str
    style: str
    above: bool = True
    kind: str = field(default="text", init=False)


Shape = Box | HLine | Polyline | Marker | Text
