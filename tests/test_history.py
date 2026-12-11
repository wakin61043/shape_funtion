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
