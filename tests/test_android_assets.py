"""Android App 內建檔案：網頁要能從電腦版轉過去，而且不缺檔案。"""

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "packaging"))

import android_assets  # noqa: E402

from txreplay.data import demo_dataset  # noqa: E402


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    return android_assets.build(demo_dataset(days=3), tmp_path_factory.mktemp("app") / "assets")


def test_page_references_exist(site):
    html = (site / "index.html").read_text(encoding="utf-8")
    refs = re.findall(r'<(?:script|link)[^>]*(?:src|href)="([^"]+)"', html)
    assert {"bridge.js", "layout.js", "app.css"} <= set(refs) and "narrow.css" not in refs
    for ref in refs:
        assert (site / ref.lstrip("/")).is_file(), ref


def test_bridge_loads_before_the_program(site):
    html = (site / "index.html").read_text(encoding="utf-8")
    assert [html.index(f'src="{name}.js"') for name in ("bridge", "layout", "core", "app")] == sorted(html.index(f'src="{name}.js"') for name in ("bridge", "layout", "core", "app"))


def test_data_files(site):
    info = json.loads((site / "data" / "info.json").read_text(encoding="utf-8"))
    assert info["count"] > 0 and (site / "data" / "minutes.bin").stat().st_size == info["count"] * 24


def test_page_change_is_noticed():
    with pytest.raises(ValueError):
        android_assets.app_page("<html></html>")


def test_no_network_permission():
    manifest = (android_assets.ROOT / "android/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    assert "uses-permission" not in manifest
