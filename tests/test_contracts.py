from datetime import date

import pytest

from txchart.contracts import contract_month_of, pick_front_month
from tests.conftest import tp

TICKERS = [
    {"symbol": "TXFL6", "endDate": "2026-12-16"},
    {"symbol": "TXFA7", "endDate": "2027-01-20"},
    {"symbol": "TXFB7", "endDate": "2027-02-17"},
    {"symbol": "TXFC7", "endDate": "2027-03-17"},
    {"symbol": "TXFL6/A7", "endDate": "2026-12-16"},
    {"symbol": "MXFL6", "endDate": "2026-12-16"},
]


def test_contract_month_codes():
    assert contract_month_of("TXFL6", 2026) == "202612"
    assert contract_month_of("TXFA7", 2027) == "202701"
    assert contract_month_of("TXFA0", 2029) == "203001"
    with pytest.raises(ValueError):
        contract_month_of("TXF1!", 2026)


def test_front_month_normal_day():
    c = pick_front_month(TICKERS, tp("2026-12-04 10:00"))
    assert c.symbol == "TXFL6" and c.contract_month == "202612" and c.end_date == date(2026, 12, 16)


def test_front_month_rolls_after_settlement_cutoff():
    assert pick_front_month(TICKERS, tp("2026-12-16 13:29")).symbol == "TXFL6"
    assert pick_front_month(TICKERS, tp("2026-12-16 13:30")).symbol == "TXFA7"
    assert pick_front_month(TICKERS, tp("2026-12-16 20:00")).symbol == "TXFA7"


def test_no_contract_raises():
    with pytest.raises(LookupError):
        pick_front_month([], tp("2026-12-04 10:00"))
