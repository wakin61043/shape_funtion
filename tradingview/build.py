"""把 src/ 的共用核心組成兩個可直接貼進 TradingView 的檔案。

    python tradingview/build.py

修改分析邏輯請改 src/core.pine，再執行這支程式重新產生
txchart_indicator.pine 與 txchart_strategy.pine（兩者核心完全相同）。
"""

from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "src"


def build() -> None:
    core = (SRC / "core.pine").read_text(encoding="utf-8")
    for name in ("indicator", "strategy"):
        head = (SRC / f"{name}_head.pine").read_text(encoding="utf-8")
        tail = (SRC / f"{name}_tail.pine").read_text(encoding="utf-8")
        (HERE / f"txchart_{name}.pine").write_text(head + core + tail, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    build()
