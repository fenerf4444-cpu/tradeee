"""Bir tokenın mumlarını çeker, saklar ve doğrular. İleri doldurma yapılmaz."""
from __future__ import annotations

import pandas as pd

from . import quality
from .config import Config, TF_MS
from .sources import SourceError
from .store import Store


class Loader:
    def __init__(self, cfg: Config, store: Store, primary, secondary, third=None):
        self.cfg, self.store = cfg, store
        self.primary, self.secondary, self.third = primary, secondary, third

    async def _fetch(self, source, symbol, tf, since, now):
        tf_ms = TF_MS[tf]
        while since < now:
            rows = await source.ohlcv(symbol, tf, since, 1000)
            if not rows:
                break
            self.store.save_candles(symbol, tf, source.name, rows, now, tf_ms, now)
            nxt = int(rows[-1][0]) + tf_ms
            if nxt <= since:
                break
            since = nxt

    async def load(self, symbol: str, exchange_now: int) -> tuple[pd.DataFrame | None, str | None]:
        """(temiz 1s mumlar, None) ya da (None, neden)."""
        tf, tf_ms, window = "1h", TF_MS["1h"], self.cfg.window
        src = self.primary.name
        try:
            start = (exchange_now // tf_ms - window - 1) * tf_ms
            have = self.store.candles(symbol, tf, src, limit=window)
            if len(have) >= window * 0.9:
                start = int(have.t.iloc[-1]) + tf_ms
            await self._fetch(self.primary, symbol, tf, start, exchange_now)
            df = self.store.candles(symbol, tf, src, limit=window)
            if len(df) < 800:
                return None, "geçmiş veri yetersiz"
            problem = quality.order_problem(df, tf_ms)
            if problem:
                return None, problem
            missing = quality.gaps(df, tf_ms)
            if missing:
                await self._fetch(self.primary, symbol, tf, missing[0], exchange_now)
                df = self.store.candles(symbol, tf, src, limit=window)
                if quality.gaps(df, tf_ms):
                    return None, "eksik mum var"
            problem = quality.consistency_problem(df) or quality.stale_problem(df, tf_ms, exchange_now)
            if problem:
                return None, problem
            # İkinci kaynak: son kapanış ve aykırı mumlar.
            odd = quality.outliers(df)
            since = min(odd + [int(df.t.iloc[-1])])
            rows2 = quality.closed_only(await self.secondary.ohlcv(symbol, tf, since, 1000), tf_ms, exchange_now)
            other = {int(r[0]): r[4] for r in rows2}
            mine = dict(zip(df.t.astype(int), df.c))
            last = int(df.t.iloc[-1])
            if last not in other:
                return None, "ikinci kaynakta son mum yok"
            if quality.disagreement(mine[last], other[last]):
                return None, "iki borsanın fiyatı uyuşmuyor"
            for t in odd:
                if t not in other or quality.disagreement(mine[t], other[t]):
                    return None, "doğrulanamayan ani fiyat sıçraması (karantina)"
            if self.third is not None:
                ref = await self.third.last(symbol)
                ticker = await self.primary.ticker(symbol)
                if ref is not None and quality.disagreement(ticker["last"], ref):
                    return None, "üçüncü kaynakla uyuşmuyor"
            return df, None
        except SourceError as e:
            return None, f"kaynak hatası ({e})"
