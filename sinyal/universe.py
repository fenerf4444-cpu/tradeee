"""Günlük evren seçimi (bölüm 3). Elenen her tokenın nedeni kaydedilir."""
from __future__ import annotations

import asyncio
import statistics

from . import indicators as ind
from .config import Config, DAY, HOUR, LEVERAGE_SUFFIXES, STABLECOINS, WRAPPED
from .sources import SourceError
from .store import COLS

import pandas as pd


def name_exclusion(base: str, all_bases: set[str]) -> str | None:
    if base in STABLECOINS:
        return "stablecoin"
    if base in WRAPPED:
        return "wrapped token"
    for suf in LEVERAGE_SUFFIXES:
        stem = base[: -len(suf)]
        if base.endswith(suf) and len(stem) >= 2 and stem in all_bases:
            return "kaldıraçlı token"
    return None


def spread_of(t: dict) -> float | None:
    if not t.get("bid") or not t.get("ask"):
        return None
    return (t["ask"] - t["bid"]) / ((t["ask"] + t["bid"]) / 2)


def depth_within(book: dict, pct: float = 0.01) -> float:
    """Orta fiyatın ±%1 aralığında iki tarafın küçük olanı (USDT)."""
    if not book.get("bids") or not book.get("asks"):
        return 0.0
    mid = (book["bids"][0][0] + book["asks"][0][0]) / 2
    bids = sum(p * q for p, q, *_ in book["bids"] if p >= mid * (1 - pct))
    asks = sum(p * q for p, q, *_ in book["asks"] if p <= mid * (1 + pct))
    return min(bids, asks)


async def check_symbol(cfg: Config, primary, secondary_markets, symbol, market, ticker, now,
                       mock: bool) -> str | None:
    if symbol not in secondary_markets:
        return "ikinci borsada listeli değil"
    sp = spread_of(ticker)
    if sp is None or sp > cfg.max_spread:
        return "alış-satış farkı geniş"
    try:
        days = await primary.ohlcv(symbol, "1d", now - (cfg.min_history_days + 10) * DAY, 1000)
        if not mock and (not days or days[0][0] > now - cfg.min_history_days * DAY):
            return f"{cfg.min_history_days} günden yeni"
        recent = [r[4] * r[5] for r in days[-8:-1]]
        if recent and not mock:
            med = statistics.median(recent)
            if med <= 0 or not 0.1 <= ticker["quote_volume"] / med <= 10:
                return "hacim şüpheli (7 günlük ortancadan 10 kat farklı)"
        hours = await primary.ohlcv(symbol, "1h", now - 100 * HOUR, 100)
        atr = ind.atr(pd.DataFrame(hours, columns=COLS)).iloc[-1]
        if not atr > 0 or market["tick"] >= 0.01 * atr:
            return "fiyat adımı çok kaba"
        max_trade = cfg.start_equity / cfg.max_open
        if depth_within(await primary.order_book(symbol)) < cfg.depth_multiple * max_trade:
            return "emir defteri sığ"
    except SourceError as e:
        return f"veri alınamadı ({e})"
    return None


async def select(cfg: Config, primary, secondary, previous: list[str], open_symbols: set[str], now: int,
                 mock: bool = False) -> dict:
    markets = await primary.markets()
    second = await secondary.markets()
    tickers = await primary.tickers()
    bases = {m["base"] for m in markets.values()}
    excluded: dict[str, str] = {}
    pool = []
    for s, m in markets.items():
        why = name_exclusion(m["base"], bases) or (None if m["active"] else "işleme kapalı / kaldırılıyor")
        if why:
            excluded[s] = why
        elif s in tickers:
            pool.append(s)
    pool.sort(key=lambda s: -tickers[s]["quote_volume"])
    ranks = {s: i + 1 for i, s in enumerate(pool)}
    scope = pool[: cfg.universe_exit_rank]
    checks = await asyncio.gather(*[
        check_symbol(cfg, primary, second, s, markets[s], tickers[s], now, mock) for s in scope])
    members = []
    for s, why in zip(scope, checks):
        if why:
            excluded[s] = why
        elif ranks[s] <= cfg.universe_size or s in previous:
            members.append(s)
        else:
            excluded[s] = "ilk 100'ün dışında"
    # Açık pozisyonu olan token kapanana kadar izlenir.
    members += [s for s in open_symbols if s not in members and s in markets]
    if "BTC/USDT" not in members and "BTC/USDT" in markets:
        members.insert(0, "BTC/USDT")
    return {
        "members": members,
        "ranks": {s: ranks.get(s, len(pool)) for s in members},
        "steps": {s: markets[s]["step"] for s in members},
        "excluded": excluded,
    }
