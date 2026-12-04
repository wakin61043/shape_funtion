from datetime import datetime

from txchart.aggregate import resample
from txchart.live import Trade
from txchart.service import MarketDataService
from tests.conftest import minute_bars, tp


class FakeGateway:
    pass


def test_backfill_drops_in_progress_minute_and_replays_buffer(monkeypatch):
    import txchart.service as svc_mod

    now = tp("2026-12-03 08:55:30")

    class FixedDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(svc_mod, "datetime", FixedDT)
    svc = MarketDataService("dummy", gateway=FakeGateway())
    minutes = minute_bars("2026-12-03 08:45", 11)  # 08:45 ~ 08:55，08:55 尚未收完
    svc._buffer = [
        Trade(tp("2026-12-03 08:55:10"), 30000, 2, "TXFL6"),
        Trade(tp("2026-12-03 08:55:20"), 29990, 1, "TXFL6"),
    ]
    svc._finish_backfill(minutes, replace_all=True)
    bars = svc.store.bars(1)
    assert bars[-1].time == tp("2026-12-03 08:55")
    assert (bars[-1].open, bars[-1].high, bars[-1].low, bars[-1].close, bars[-1].volume) == (30000, 30000, 29990, 29990, 3)
    assert svc._buffer is None
    for tf in (5, 10, 60):
        assert svc.store.bars(tf) == resample(bars, tf)
    # 回補完成後的成交直接進倉庫
    svc._on_trade(Trade(tp("2026-12-03 08:55:40"), 30010, 1, "TXFL6"))
    assert svc.store.last(1).close == 30010
