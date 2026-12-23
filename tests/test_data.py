"""Bölüm 4: her veri kontrolü, bilerek bozulmuş veriyle."""
import pytest

from sinyal import quality, universe
from sinyal.config import HOUR
from sinyal.engine import Engine
from sinyal.sources import SourceError, with_backoff
from fake_source import MockSource
from conftest import NOW, run


class Broken(MockSource):
    """Seçilen sembolün mumlarını bozan kaynak."""

    def __init__(self, breaker=None, symbol="ETH/USDT", skew=0, **kw):
        super().__init__(clock=lambda: NOW)
        self.breaker, self.symbol, self.skew = breaker, symbol, skew

    async def server_time(self):
        return self.now_ms() + self.skew

    async def ohlcv(self, symbol, tf, since, limit=1000):
        rows = await super().ohlcv(symbol, tf, since, limit)
        if self.breaker and symbol == self.symbol and tf == "1h":
            rows = self.breaker([list(r) for r in rows])
        return rows


def scan(cfg, primary, secondary=None):
    e = Engine(cfg, primary, secondary or MockSource(clock=lambda: NOW))
    run(e.scan())
    return e


def drop_one(rows):
    return rows[:-10] + rows[-9:] if len(rows) > 10 else []


def spike(rows):
    if len(rows) > 3:
        rows[-3][4] = rows[-3][2] = rows[-3][4] * 1.4
    return rows


def spike_in_second(rows):
    return rows


def stale(rows):
    return [r for r in rows if r[0] < NOW - 4 * HOUR]


def inconsistent(rows):
    if rows:
        rows[-1][3] = rows[-1][2] * 2
    return rows


def nan(rows):
    if len(rows) > 5:
        rows[-5][4] = float("nan")
    return rows


@pytest.mark.parametrize("breaker,reason", [
    (drop_one, "eksik mum"), (spike, "sıçrama"), (stale, "veri eski"), (inconsistent, "tutarsız"),
])
def test_bad_token_is_skipped_with_reason(cfg, breaker, reason):
    cfg.universe_size = 100
    e = Engine(cfg, Broken(breaker), MockSource(clock=lambda: NOW))
    e.cfg = cfg
    df, why = run(e.loader.load("ETH/USDT", NOW))
    assert df is None and reason in why, why


def test_nan_is_never_stored_as_clean(cfg):
    e = Engine(cfg, Broken(nan), MockSource(clock=lambda: NOW))
    df, why = run(e.loader.load("ETH/USDT", NOW))
    assert df is None, why


def test_duplicate_or_unaligned_bars_detected():
    import pandas as pd
    df = pd.DataFrame({"t": [0, HOUR, HOUR], "c": [1, 1, 1]})
    assert "tekrar" in quality.order_problem(df, HOUR)
    df = pd.DataFrame({"t": [0, HOUR + 5], "c": [1, 1]})
    assert "sınırında" in quality.order_problem(df, HOUR)


def test_unclosed_bar_never_used(cfg):
    e = Engine(cfg, MockSource(clock=lambda: NOW), MockSource(clock=lambda: NOW))
    df, why = run(e.loader.load("ETH/USDT", NOW))
    assert why is None and int(df.t.iloc[-1]) + HOUR <= NOW
    assert quality.closed_only([[NOW - 600_000, 1, 1, 1, 1, 1]], HOUR, NOW) == []


def test_sources_disagree(cfg):
    def shifted(rows):
        for r in rows:
            r[1:5] = [x * 1.01 for x in r[1:5]]
        return rows
    e = Engine(cfg, MockSource(clock=lambda: NOW), Broken(shifted))
    df, why = run(e.loader.load("ETH/USDT", NOW))
    assert df is None and "uyuşmuyor" in why


def test_raw_data_is_kept_even_when_rejected(cfg):
    e = Engine(cfg, Broken(inconsistent), MockSource(clock=lambda: NOW))
    run(e.loader.load("ETH/USDT", NOW))
    assert e.store.db.execute("SELECT COUNT(*) FROM candles_raw").fetchone()[0] > 0


def test_universe_health_stops_scan(cfg):
    e = scan(cfg, Broken(stale))  # 5 tokenden 1'i = %20 > %10
    assert e.problem and e.cards == []


def test_bad_btc_stops_scan(cfg):
    e = scan(cfg, Broken(stale, symbol="BTC/USDT"))
    assert "BTC" in e.problem


def test_clock_skew(cfg):
    assert quality.clock_skew(0, 3_000)[0] == "uyar"
    e = scan(cfg, Broken(skew=11_000))
    assert "saat farkı" in e.problem


class Outage(MockSource):
    async def ohlcv(self, *a, **k):
        raise SourceError("borsa yanıt vermiyor")


def test_exchange_outage(cfg):
    e = scan(cfg, Outage(clock=lambda: NOW))
    assert e.problem and e.cards == []


class Limited(Exception):
    pass


def test_429_backs_off_then_gives_up():
    waits, calls = [], []

    async def sleep(s):
        waits.append(s)

    async def always():
        calls.append(1)
        raise Limited()

    with pytest.raises(SourceError):
        run(with_backoff(always, (Limited,), sleep))
    assert waits == [1, 2, 4, 8] and len(calls) == 5

    async def third_time():
        calls.append(1)
        if len(calls) < 8:
            raise Limited()
        return "ok"

    assert run(with_backoff(third_time, (Limited,), sleep)) == "ok"


def test_old_ticker_rejected():
    assert quality.ticker_problem({"bid": 1, "ask": 1, "ts": 0}, 11_000) == "anlık fiyat eski"


class Market:
    """Evren filtrelerini sınayan küçük sahte borsa."""

    def __init__(self):
        self.t = {s: {"quote_volume": v, "bid": 100.0, "ask": 100.05, "last": 100.0, "ts": NOW} for s, v in (
            ("BTC/USDT", 9e9), ("USDC/USDT", 8e9), ("BTCUP/USDT", 7e9), ("JUP/USDT", 6e9), ("WIDE/USDT", 5e9),
            ("NEW/USDT", 4e9), ("PUMP/USDT", 3e9), ("THIN/USDT", 2e9), ("ONLY/USDT", 1e9), ("WBTC/USDT", 9e8))}
        self.t["BTCUP/USDT"]["quote_volume"] = 7e9
        self.t["WIDE/USDT"]["ask"] = 101.0

    async def markets(self):
        return {s: {"base": s.split("/")[0], "active": True, "tick": 0.001, "step": 0.001} for s in self.t}

    async def has(self, symbol):
        return symbol in await self.markets()

    async def tickers(self):
        return self.t

    async def ohlcv(self, symbol, tf, since, limit=1000):
        if tf == "1d":
            start = NOW - (30 if symbol == "NEW/USDT" else 190) * 24 * HOUR
            vol = self.t[symbol]["quote_volume"] / 100 / (50 if symbol == "PUMP/USDT" else 1)
            return [[start + i * 24 * HOUR, 100, 101, 99, 100, vol] for i in range(190 if symbol != "NEW/USDT" else 30)]
        hourly = self.t[symbol]["quote_volume"] / 100 / 24
        return [[since + i * HOUR, 100, 101, 99, 100, hourly] for i in range(100)]

    async def order_book(self, symbol):
        size = 1 if symbol == "THIN/USDT" else 1e6
        return {"bids": [[99.9, size]], "asks": [[100.1, size]]}


def test_universe_filters_and_reasons(cfg):
    cfg.min_history_days = 180
    class Second(Market):
        async def markets(self):
            m = await super().markets()
            del m["ONLY/USDT"]
            return m

    out = run(universe.select(cfg, Market(), Second(), [], set(), NOW))
    # Taranır ama öneri verilmez: geniş fark, şüpheli hacim, sığ defter.
    assert out["members"] == ["BTC/USDT", "JUP/USDT", "WIDE/USDT", "PUMP/USDT", "THIN/USDT"]
    blocked = out["blocked"]
    assert "farkı" in blocked["WIDE/USDT"] and "şüpheli" in blocked["PUMP/USDT"] and "sığ" in blocked["THIN/USDT"]
    assert set(blocked) == {"WIDE/USDT", "PUMP/USDT", "THIN/USDT"}
    why = out["excluded"]
    assert why["USDC/USDT"] == "stablecoin" and why["WBTC/USDT"] == "wrapped token"
    assert why["BTCUP/USDT"] == "kaldıraçlı token"
    assert "yeni" in why["NEW/USDT"] and "ikinci" in why["ONLY/USDT"]


def test_blocked_token_is_watched_but_never_recommended(engine):
    day, body = engine.store.latest_universe()
    engine.store.save_universe(day, body | {"blocked": {"ETH/USDT": "emir defteri sığ"}})
    run(engine.scan())
    assert all(engine.proposals[c]["sembol"] != "ETH/USDT" for c in engine.cards)
    assert engine.info["ETH/USDT"]["state"].startswith("izleniyor")


def test_universe_hysteresis_and_open_position(cfg):
    cfg.universe_size, cfg.universe_exit_rank, cfg.min_history_days = 1, 2, 180
    fresh = run(universe.select(cfg, Market(), Market(), [], set(), NOW))
    assert fresh["members"] == ["BTC/USDT"]
    kept = run(universe.select(cfg, Market(), Market(), ["JUP/USDT"], set(), NOW))
    assert "JUP/USDT" in kept["members"]
    held = run(universe.select(cfg, Market(), Market(), [], {"THIN/USDT"}, NOW))
    assert "THIN/USDT" in held["members"]
