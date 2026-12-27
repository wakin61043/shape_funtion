"""歷史模擬交易的核心與匯出（txreplay/web/core.js、export.js、import.js）：用 node 執行 tests/*.test.js，沒有 node 就略過。"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("name", ["replay_core", "replay_export", "replay_import"])
@pytest.mark.skipif(shutil.which("node") is None, reason="沒有安裝 node")
def test_replay_js(name):
    script = Path(__file__).with_name(f"{name}.test.js")
    res = subprocess.run(["node", "--test", str(script)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert res.returncode == 0, res.stdout + res.stderr
