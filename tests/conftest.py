from datetime import datetime, timedelta

import pytest

from txchart.models import Bar
from txchart.sessions import TAIPEI


def tp(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=TAIPEI)


def minute_bars(start: str, n: int, base: float = 20000.0) -> list[Bar]:
    t0 = tp(start)
    out = []
    for i in range(n):
        o = base + i
        out.append(Bar(t0 + timedelta(minutes=i), o, o + 2, o - 1, o + 1, 10 + i))
    return out


@pytest.fixture
def tpz():
    return tp
