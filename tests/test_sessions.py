from datetime import date

import pytest

from txchart.sessions import Session, bucket_start, session_of, trading_day
from tests.conftest import tp


@pytest.mark.parametrize(
    "ts,tf,expected",
    [
        ("2026-12-03 08:45:00", 5, "2026-12-03 08:45"),
        ("2026-12-03 08:49:59", 5, "2026-12-03 08:45"),
        ("2026-12-03 08:50:00", 5, "2026-12-03 08:50"),
        ("2026-12-03 08:54:30", 10, "2026-12-03 08:45"),
        ("2026-12-03 08:55:00", 10, "2026-12-03 08:55"),
        ("2026-12-03 09:44:59", 60, "2026-12-03 08:45"),
        ("2026-12-03 09:45:00", 60, "2026-12-03 09:45"),
        ("2026-12-03 13:44:30", 60, "2026-12-03 12:45"),
        # 收盤集合競價（13:45:00）併入最後一根
        ("2026-12-03 13:45:00", 1, "2026-12-03 13:44"),
        ("2026-12-03 13:45:00", 5, "2026-12-03 13:40"),
        ("2026-12-03 13:45:00", 60, "2026-12-03 12:45"),
        # 夜盤
        ("2026-12-03 15:00:00", 60, "2026-12-03 15:00"),
        ("2026-12-03 23:59:59", 60, "2026-12-03 23:00"),
        ("2026-12-04 00:10:00", 10, "2026-12-04 00:10"),
        ("2026-12-04 04:59:00", 60, "2026-12-04 04:00"),
        ("2026-12-04 05:00:00", 5, "2026-12-04 04:55"),
    ],
)
def test_bucket_start(ts, tf, expected):
    assert bucket_start(tp(ts), tf) == tp(expected)


@pytest.mark.parametrize("ts", ["2026-12-03 05:00:01", "2026-12-03 08:44:59", "2026-12-03 13:45:01", "2026-12-03 14:59:59"])
def test_outside_session(ts):
    assert session_of(tp(ts)) is None
    assert bucket_start(tp(ts), 5) is None


def test_night_session_window():
    win = session_of(tp("2026-12-04 02:00"))
    assert win.session is Session.NIGHT
    assert win.start == tp("2026-12-03 15:00")
    assert win.minutes == 840


def test_trading_day_friday_night_is_monday():
    # 2026-12-04 是週五
    assert trading_day(tp("2026-12-04 10:00")) == date(2026, 12, 4)
    assert trading_day(tp("2026-12-04 20:00")) == date(2026, 12, 7)
    assert trading_day(tp("2026-12-05 03:00")) == date(2026, 12, 7)
    assert trading_day(tp("2026-12-02 20:00")) == date(2026, 12, 3)


def test_utc_input_is_converted():
    from datetime import timezone, datetime
    utc = datetime(2026, 12, 3, 0, 46, tzinfo=timezone.utc)  # 台北 08:46
    assert bucket_start(utc, 5) == tp("2026-12-03 08:45")
