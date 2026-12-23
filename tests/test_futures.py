"""Vadeliye özgü davranışlar."""
import pytest

from sinyal import agents, signals
from sinyal.sources import CcxtSource, FallbackSource, SourceError
from conftest import NOW, run
from fake_source import MockSource


def fake_ccxt(name, symbols):
    src = CcxtSource(name)
    src._markets = {s: {"base": s.split("/")[0], "active": True, "tick": 0.001, "step": 1, "id": f"{s}:USDT"}
                    for s in symbols}
    return src


def test_1000_prefixed_contracts_map_to_other_exchange():
    async def go():
        okx = fake_ccxt("okx", ["PEPE/USDT"])
        assert await okx.resolve("1000PEPE/USDT") == ("PEPE/USDT:USDT", 1000.0)
        assert await okx.has("1000PEPE/USDT") and not await okx.has("1000FOO/USDT")
        with pytest.raises(SourceError):
            await okx.resolve("FOO/USDT")
        await okx.close()
    run(go())


def test_second_source_falls_back_when_first_is_empty():
    class Empty(MockSource):
        async def ohlcv(self, *a, **k):
            return []

    class Down(MockSource):
        async def ohlcv(self, *a, **k):
            raise SourceError("yok")

    for first in (Empty, Down):
        src = FallbackSource(first(clock=lambda: NOW), MockSource(clock=lambda: NOW))
        assert run(src.ohlcv("ETH/USDT", "1h", 0, 5))


def test_funding_is_paid_by_longs_and_survives_restart(engine, cfg):
    from sinyal.engine import Engine
    t = engine.book.open(NOW, {"id": "f", "symbol": "ETH/USDT", "direction": "AL", "setup_type": "kirilim",
                               "entry": 100.0, "stop": 95.0, "take_profit": 110.0, "qty": 2.0, "group": 0,
                               "beta": 1.0, "order_type": "market"}, 99.9, 100.1)
    before = engine.book.unrealized(t, 100.0)
    engine.book.on_funding("ETH/USDT", [(NOW + 1, 0.001)], 100.0)
    engine.book.on_funding("ETH/USDT", [(NOW + 1, 0.001)], 100.0)   # aynı ödeme iki kez yazılmaz
    assert t["funding"] == pytest.approx(0.2)
    assert engine.book.unrealized(t, 100.0) == pytest.approx(before - 0.2)
    again = Engine(cfg, engine.primary, engine.secondary)
    assert again.book.trades["i-1"]["funding"] == pytest.approx(0.2)


def test_high_funding_lowers_confidence_only_for_paying_side():
    c = signals.Candidate("A/USDT", "AL", "kirilim", 1, 0.9, 1.3, 2, 0.5, "k1", {})
    assert run(agents.funding_analyst(c, {"funding": 0.001}))["verdict"] == "çekince"
    c.direction = "SAT"
    assert run(agents.funding_analyst(c, {"funding": 0.001}))["verdict"] == "destek"
