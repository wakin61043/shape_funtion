from datetime import date

from txchart.history import fetch_history
from txchart.sessions import Session

from txchart.models import Bar

from conftest import tp


class FakeGw:
    def __init__(self):
        self.calls = []

    def historical_candles(self, product, contract_month, start, end, timeframe, session):
        self.calls.append((product, contract_month, timeframe, session))
        t = "2026-12-03 08:45" if session is Session.DAY else "2026-12-03 15:00"
        return [Bar(tp(t), 1, 2, 0, 1, 3)]


def test_history_uses_continuous_near_month_day_and_night():
    """FITXN*1：歷史用富果近月連續 1!，日盤與夜盤都抓。"""
    gw = FakeGw()
    bars = fetch_history(gw, days=10, today=date(2026, 12, 11))
    assert {c[1] for c in gw.calls} == {"1!"}
    assert {c[3] for c in gw.calls} == {Session.DAY, Session.NIGHT}
    assert [b.time for b in bars] == [tp("2026-12-03 08:45"), tp("2026-12-03 15:00")]


def test_live_feed_reconnects_when_silent_during_session(monkeypatch):
    """夜盤沒斷線卻收不到成交時，要主動斷線重連。"""
    import time as _time

    import txchart.live as live

    feed = live.LiveFeed("k", "TXFL6", lambda t: None)
    feed.stale_seconds = 0.05
    closed = []
    feed._client = type("C", (), {"disconnect": lambda self: closed.append(True)})()

    monkeypatch.setattr(live, "current_session", lambda *a: Session.NIGHT)
    feed._last_message = _time.monotonic()
    feed._wait_until_dead(poll=0.02)
    assert closed == [True] and feed.connected is False and feed._client is None

    # 休市時沒有訊息是正常的，不重連
    monkeypatch.setattr(live, "current_session", lambda *a: None)
    feed._last_message = 0
    assert not feed.is_stale()
