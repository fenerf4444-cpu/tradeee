"""Veri kaynakları. Yalnızca herkese açık uçlar; anahtar alan ya da emir veren metot yoktur."""
from __future__ import annotations

import asyncio
import csv
import shutil
import json
import time

from .config import HOUR, ROOT, TF_MS, DAY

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
    """ccxt üzerinden herkese açık piyasa verisi."""

    def __init__(self, name: str, concurrency: int = 8):
        import ccxt.async_support as ccxt

        self.name = name
        opts = {"enableRateLimit": True, "timeout": 20_000}
        if name == "binance":
            opts["options"] = {"defaultType": "spot", "fetchMarkets": {"types": ["spot"]}}
        self._ex = getattr(ccxt, name)(opts)
        self._ex.aiohttp_trust_env = True
        self._retry = (ccxt.RateLimitExceeded, ccxt.DDoSProtection, ccxt.NetworkError)
        self._errors = ccxt.BaseError
        self._sem = asyncio.Semaphore(concurrency)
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
        raw = await self._call(self._ex.load_markets)
        out = {}
        for s, m in raw.items():
            if m.get("spot") and m.get("quote") == "USDT":
                tick = (m.get("precision") or {}).get("price") or 0
                step = (m.get("precision") or {}).get("amount") or 0
                out[s] = {"base": m["base"], "active": m.get("active") is not False,
                          "tick": float(tick), "step": float(step)}
        return out

    async def has(self, symbol: str) -> bool:
        return symbol in await self.markets()

    async def ohlcv(self, symbol: str, tf: str, since: int, limit: int = 1000) -> list:
        return await self._call(self._ex.fetch_ohlcv, symbol, tf, since, limit)

    async def ticker(self, symbol: str) -> dict:
        t = await self._call(self._ex.fetch_ticker, symbol)
        return {"bid": t.get("bid") or t.get("last"), "ask": t.get("ask") or t.get("last"),
                "last": t.get("last"), "ts": t.get("timestamp") or self.now_ms()}

    async def tickers(self) -> dict:
        raw = await self._call(self._ex.fetch_tickers)
        now = self.now_ms()
        return {s: {"quote_volume": t.get("quoteVolume") or 0.0, "bid": t.get("bid"), "ask": t.get("ask"),
                    "last": t.get("last"), "ts": t.get("timestamp") or now} for s, t in raw.items()}

    async def order_book(self, symbol: str) -> dict:
        limit = 100  # kucoin 20 ya da 100 kabul eder
        return await self._call(self._ex.fetch_order_book, symbol, limit)

    async def close(self):
        await self._ex.close()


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


class MockSource:
    """data/mock altındaki sabit CSV mumları. Zamanlar, son mum yeni kapanmış olacak şekilde kaydırılır."""

    name = "mock"

    def __init__(self, directory=ROOT / "data" / "mock", clock=None):
        self.clock = clock or (lambda: int(time.time() * 1000))
        self.offset = 0                       # testlerde saati ileri almak için
        self.requests = 0
        self.price_override: dict[str, float] = {}
        rows = {}
        for path in sorted(directory.glob("*.csv")):
            with path.open() as fh:
                rows[path.stem + "/USDT"] = [[float(r[k]) for k in ("i", "o", "h", "l", "c", "v")]
                                             for r in csv.DictReader(fh)]
        if not rows:
            raise SourceError("mock veri bulunamadı")
        self._rows = rows
        # Çapa: başlangıç saatine sabit; saat ileri alınınca veri yerinde kalır.
        anchor = self.now_ms() // HOUR * HOUR
        four = 4 * HOUR
        anchor_open = anchor - HOUR
        self._base = {s: anchor_open - int(r[-1][0]) * HOUR for s, r in rows.items()}
        self._anchor_4h = four

    def now_ms(self) -> int:
        return self.clock() + self.offset

    async def server_time(self) -> int:
        return self.now_ms()

    async def markets(self) -> dict:
        return {s: {"base": s.split("/")[0], "active": True, "tick": 1e-8, "step": 1e-6} for s in self._rows}

    async def has(self, symbol: str) -> bool:
        return symbol in self._rows

    def _series(self, symbol: str) -> list:
        rows = self._rows[symbol]
        base = self._base[symbol]
        out = [[base + int(i) * HOUR, o, h, l, c, v] for i, o, h, l, c, v in rows]
        # Saat ileri alındıysa düz mumlarla devam et.
        last, price = out[-1][0], self.price_override.get(symbol, out[-1][4])
        t = last + HOUR
        while t <= self.now_ms():
            out.append([t, price, price * 1.001, price * 0.999, price, 100.0])
            t += HOUR
        return out

    async def ohlcv(self, symbol: str, tf: str, since: int, limit: int = 1000) -> list:
        self.requests += 1
        series = self._series(symbol)
        if tf != "1h":
            step = TF_MS.get(tf, DAY)
            if step < HOUR:
                series = [[t + k * step, o, h, l, c, v / 4] for t, o, h, l, c, v in series[-200:] for k in range(4)]
            else:
                grouped: dict[int, list] = {}
                for t, o, h, l, c, v in series:
                    key = t // step * step
                    g = grouped.get(key)
                    if g is None:
                        grouped[key] = [key, o, h, l, c, v]
                    else:
                        g[2], g[3], g[4], g[5] = max(g[2], h), min(g[3], l), c, g[5] + v
                series = list(grouped.values())
        return [r for r in series if r[0] >= since][:limit]

    def _last(self, symbol: str) -> float:
        return self.price_override.get(symbol) or self._rows[symbol][-1][4]

    async def ticker(self, symbol: str) -> dict:
        p = self._last(symbol)
        return {"bid": p * 0.9999, "ask": p * 1.0001, "last": p, "ts": self.now_ms()}

    async def tickers(self) -> dict:
        out = {}
        for s, rows in self._rows.items():
            t = await self.ticker(s)
            out[s] = {"quote_volume": sum(r[4] * r[5] for r in rows[-24:]), **t}
        return out

    async def order_book(self, symbol: str) -> dict:
        p = self._last(symbol)
        return {"bids": [[p * 0.999, 1e9 / p]], "asks": [[p * 1.001, 1e9 / p]]}

    async def close(self):
        pass
