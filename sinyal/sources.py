"""USDT-M sürekli vadeli piyasa verisi. Yalnızca herkese açık uçlar; anahtar alan ya da emir veren metot yoktur."""
from __future__ import annotations

import asyncio
import shutil
import json
import time

from .config import NON_CRYPTO

RETRY_WAITS = (1, 2, 4, 8)  # 429/418: en fazla 5 deneme


class SourceError(Exception):
    pass


async def with_backoff(call, retry_on: tuple, sleep=asyncio.sleep):
    for wait in (*RETRY_WAITS, None):
        try:
            return await call()
        except retry_on as e:
            if wait is None:
                raise SourceError(f"5 denemede yanıt yok: {type(e).__name__}") from e
            await sleep(wait)


class CcxtSource:
    """ccxt üzerinden herkese açık vadeli piyasa verisi. İçeride semboller "BTC/USDT" biçimindedir."""

    CLASSES = {"binance": "binanceusdm", "okx": "okx", "bybit": "bybit"}
    MAX_CANDLES = {"binance": 1000, "okx": 300, "bybit": 1000}

    def __init__(self, name: str, concurrency: int = 8):
        import ccxt.async_support as ccxt

        self.name = name
        opts = {"enableRateLimit": True, "timeout": 20_000}
        if name == "okx":
            opts["options"] = {"defaultType": "swap", "fetchMarkets": {"types": ["swap"]}}
        elif name == "bybit":
            opts["options"] = {"defaultType": "swap", "fetchMarkets": {"types": ["linear"]}}
        self._ex = getattr(ccxt, self.CLASSES[name])(opts)
        self._ex.aiohttp_trust_env = True
        self._retry = (ccxt.RateLimitExceeded, ccxt.DDoSProtection, ccxt.NetworkError)
        self._errors = ccxt.BaseError
        self._sem = asyncio.Semaphore(concurrency)
        self._markets: dict | None = None
        self.requests = 0

    def now_ms(self) -> int:
        return int(time.time() * 1000)

    async def _call(self, fn, *args, **kw):
        async def once():
            async with self._sem:
                self.requests += 1
                return await fn(*args, **kw)
        try:
            return await with_backoff(once, self._retry)
        except self._errors as e:
            raise SourceError(f"{self.name}: {type(e).__name__}") from e

    async def server_time(self) -> int:
        return await self._call(self._ex.fetch_time)

    async def markets(self) -> dict:
        """Yalnızca USDT teminatlı sürekli kripto kontratları."""
        if self._markets is None:
            raw = await self._call(self._ex.load_markets)
            out = {}
            for m in raw.values():
                if not (m.get("swap") and m.get("linear") and m.get("quote") == "USDT"):
                    continue
                info = m.get("info") or {}
                if self.name == "binance" and (info.get("contractType") != "PERPETUAL"
                                               or info.get("underlyingType") != "COIN"):
                    continue
                if m["base"] in NON_CRYPTO:
                    continue
                prec = m.get("precision") or {}
                out[f"{m['base']}/USDT"] = {"base": m["base"], "active": m.get("active") is not False,
                                            "tick": float(prec.get("price") or 0),
                                            "step": float(prec.get("amount") or 0), "id": m["symbol"]}
            self._markets = out
        return self._markets

    async def refresh_markets(self):
        self._markets = None
        self._ex.markets = None

    async def resolve(self, symbol: str) -> tuple[str, float]:
        """(borsadaki sembol, fiyat çarpanı). Binance'in 1000PEPE'si başka borsada PEPE olabilir."""
        markets = await self.markets()
        if symbol in markets:
            return markets[symbol]["id"], 1.0
        base = symbol.split("/")[0]
        for prefix, factor in (("1000000", 1e6), ("1000", 1e3)):
            plain = f"{base.removeprefix(prefix)}/USDT"
            if base.startswith(prefix) and plain in markets:
                return markets[plain]["id"], factor
        raise SourceError(f"{self.name}: {symbol} listeli değil")

    async def has(self, symbol: str) -> bool:
        try:
            await self.resolve(symbol)
            return True
        except SourceError:
            return False

    async def ohlcv(self, symbol: str, tf: str, since: int, limit: int = 1000) -> list:
        market, k = await self.resolve(symbol)
        rows = await self._call(self._ex.fetch_ohlcv, market, tf, since, min(limit, self.MAX_CANDLES[self.name]))
        return [[r[0], *(None if x is None else x * k for x in r[1:5]), r[5]] for r in rows]

    async def _book_top(self, symbols=None) -> dict:
        """Vadeli 24 saatlik özetinde alış/satış yoktur; en iyi fiyatlar ayrı uçtan gelir."""
        if not self._ex.has.get("fetchBidsAsks"):
            return {}
        return await self._call(self._ex.fetch_bids_asks, symbols)

    async def ticker(self, symbol: str) -> dict:
        market, k = await self.resolve(symbol)
        t = await self._call(self._ex.fetch_ticker, market)
        top = (await self._book_top([market])).get(market, {})
        last = t.get("last")
        if not last:
            raise SourceError(f"{self.name}: {symbol} anlık fiyatı yok")
        return {"bid": (top.get("bid") or t.get("bid") or last) * k, "ask": (top.get("ask") or t.get("ask") or last) * k,
                "last": last * k, "ts": self.now_ms()}

    async def tickers(self) -> dict:
        markets = await self.markets()
        raw = await self._call(self._ex.fetch_tickers)
        top = await self._book_top()
        now = self.now_ms()
        out = {}
        for s, m in markets.items():
            t, b = raw.get(m["id"]), top.get(m["id"], {})
            if t:
                out[s] = {"quote_volume": t.get("quoteVolume") or 0.0, "bid": b.get("bid") or t.get("bid"),
                          "ask": b.get("ask") or t.get("ask"), "last": t.get("last"), "ts": now}
        return out

    async def order_book(self, symbol: str) -> dict:
        market, k = await self.resolve(symbol)
        size = (self._ex.market(market).get("contractSize") or 1.0)
        depth = 400 if self.name == "okx" else 500
        book = await self._call(self._ex.fetch_order_book, market, depth)
        return {side: [[p * k, q * size / k] for p, q, *_ in book[side]] for side in ("bids", "asks")}

    async def funding_rates(self) -> dict[str, float]:
        """Şu anki fonlama oranları (pozitif: AL tarafı öder)."""
        markets = await self.markets()
        raw = await self._call(self._ex.fetch_funding_rates)
        return {s: raw[m["id"]]["fundingRate"] for s, m in markets.items()
                if m["id"] in raw and raw[m["id"]].get("fundingRate") is not None}

    async def funding_history(self, symbol: str, since: int) -> list[tuple[int, float]]:
        market, _ = await self.resolve(symbol)
        rows = await self._call(self._ex.fetch_funding_rate_history, market, since, 1000)
        return [(int(r["timestamp"]), float(r["fundingRate"])) for r in rows]

    async def close(self):
        await self._ex.close()


class FallbackSource:
    """İkinci kaynak boş dönerse sıradakine geçer (Vibe-Trading deseni), token başına."""

    def __init__(self, *sources):
        self.sources = sources
        self.name = sources[0].name

    @property
    def requests(self) -> int:
        return sum(s.requests for s in self.sources)

    async def _first(self, method: str, *args):
        error: SourceError | None = None
        for source in self.sources:
            try:
                out = await getattr(source, method)(*args)
                if out:
                    return out
            except SourceError as e:
                error = e
        if error:
            raise error
        return []

    async def markets(self) -> dict:
        merged: dict = {}
        failures = 0
        for source in self.sources:
            try:
                merged = {**await source.markets(), **merged}
            except SourceError:
                failures += 1
        if failures == len(self.sources):
            raise SourceError("ikinci kaynakların hiçbiri yanıt vermiyor")
        return merged

    async def refresh_markets(self):
        for s in self.sources:
            await s.refresh_markets()

    async def has(self, symbol: str) -> bool:
        for s in self.sources:
            if await s.has(symbol):
                return True
        return False

    async def ohlcv(self, symbol, tf, since, limit=1000):
        return await self._first("ohlcv", symbol, tf, since, limit)

    async def close(self):
        for s in self.sources:
            await s.close()


class KrakenCliCheck:
    """kraken-cli kuruluysa yalnızca fiyat okur (salt-okunur ``ticker``). Emir komutu çağırmaz."""

    @staticmethod
    def available() -> bool:
        return shutil.which("kraken") is not None

    async def last(self, symbol: str) -> float | None:
        pair = symbol.replace("/", "")
        proc = await asyncio.create_subprocess_exec(
            "kraken", "ticker", pair, "-o", "json",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 10)
            data = json.loads(out)
            return float(next(iter(data.values()))["c"][0])
        except (asyncio.TimeoutError, ValueError, KeyError, StopIteration, TypeError, AttributeError):
            return None
