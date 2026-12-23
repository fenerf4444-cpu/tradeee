"""YALNIZCA TESTLER: sentetik mumlar. Uygulama bu kaynakla açılamaz."""
import csv
import time
from pathlib import Path

from sinyal.config import HOUR, TF_MS, DAY
from sinyal.sources import SourceError

DATA = Path(__file__).resolve().parent / "fixtures"


class MockSource:
    """data/mock altındaki sabit CSV mumları. Zamanlar, son mum yeni kapanmış olacak şekilde kaydırılır."""

    name = "mock"

    def __init__(self, directory=DATA, clock=None):
        self.clock = clock or (lambda: int(time.time() * 1000))
        self.offset = 0                       # testlerde saati ileri almak için
        self.requests = 0
        self.funding: dict = {}
        self.settlements: dict = {}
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

    async def funding_rates(self) -> dict:
        return dict(self.funding)

    async def funding_history(self, symbol: str, since: int) -> list:
        return [(t, r) for t, r in self.settlements.get(symbol, []) if t >= since]

    async def close(self):
        pass
