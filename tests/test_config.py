import sys

import pytest

from txchart import config


@pytest.fixture
def clean(monkeypatch, tmp_path):
    monkeypatch.delenv("FUGLE_API_KEY", raising=False)
    monkeypatch.setenv("TXCHART_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_missing_key_raises(clean):
    with pytest.raises(config.ConfigError):
        config.get_api_key()


def test_placeholder_is_not_a_key(clean):
    (clean / ".env").write_text("FUGLE_API_KEY=your-api-key-here\n", encoding="utf-8")
    with pytest.raises(config.ConfigError):
        config.get_api_key()


def test_saved_key_in_user_dir_is_found(clean, monkeypatch):
    path = config.save_api_key("  abc123  ")
    assert path == clean / "home" / ".env"
    monkeypatch.delenv("FUGLE_API_KEY")
    assert config.get_api_key() == "abc123"


def test_frozen_exe_dir_is_searched(clean, monkeypatch):
    exe_dir = clean / "desk"
    exe_dir.mkdir()
    (exe_dir / ".env").write_text("FUGLE_API_KEY=fromexe\n", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "TXChart.exe"))
    assert config.get_api_key() == "fromexe"


def test_ask_api_key_empty_means_demo(clean, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "")
    assert config.ask_api_key() is None
    monkeypatch.setattr("builtins.input", lambda _: "k1")
    assert config.ask_api_key() == "k1"
    assert (clean / "home" / ".env").read_text(encoding="utf-8").strip() == "FUGLE_API_KEY=k1"
