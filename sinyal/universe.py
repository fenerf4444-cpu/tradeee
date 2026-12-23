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


async def check_symbol(cfg: Config, primary, secondary, symbol, market, ticker, now) -> tuple[str | None, str | None]:
    """(doğrulanamaz nedeni, öneri engeli nedeni).

    Doğrulanamayan token taranmaz (ikinci borsada yok ya da çok yeni). Likidite filtresine takılan
    token taranır ve izlenir ama ona öneri verilmez.
    """
    if not await secondary.has(symbol):
        return "ikinci borsada listeli değil", None
    try:
        days = await primary.ohlcv(symbol, "1d", now - (cfg.min_history_days + 10) * DAY, 1000)
        if not days or days[0][0] > now - cfg.min_history_days * DAY:
            return f"{cfg.min_history_days} günden yeni", None
        sp = spread_of(ticker)
        if sp is None or sp > cfg.max_spread:
            return None, "alış-satış farkı geniş"
        hours = await primary.ohlcv(symbol, "1h", now - 100 * HOUR, 100)
        # İki taraf da mumlardan hesaplanır: hacim birimi borsadan borsaya değişir.
        recent = [r[4] * r[5] for r in days[-8:] if r[0] + DAY <= now][-7:]
        if recent:
            med = statistics.median(recent)
            today = sum(r[4] * r[5] for r in hours[-24:])
            if med <= 0 or not 0.1 <= today / med <= 10:
                return None, "hacim şüpheli (7 günlük ortancadan 10 kat farklı)"
        atr = ind.atr(pd.DataFrame(hours, columns=COLS)).median()
        if not atr > 0 or market["tick"] >= 0.01 * atr:
            return None, "fiyat adımı çok kaba"
        max_trade = cfg.start_equity / cfg.max_open
        if depth_within(await primary.order_book(symbol)) < cfg.depth_multiple * max_trade:
            return None, "emir defteri sığ"
    except SourceError as e:
        return f"veri alınamadı ({e})", None
    return None, None


async def select(cfg: Config, primary, secondary, previous: list[str], open_symbols: set[str], now: int) -> dict:
    markets = await primary.markets()
    await secondary.markets()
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
    scope = pool[: 2 * cfg.universe_size]     # doğrulanamayanların yerine sıradakiler girebilsin
    checks = await asyncio.gather(*[
        check_symbol(cfg, primary, secondary, s, markets[s], tickers[s], now) for s in scope])
    ranks, members, blocked = {}, [], {}
    for s, (unverifiable, block) in zip(scope, checks):
        if unverifiable:
            excluded[s] = unverifiable
            continue
        ranks[s] = len(ranks) + 1
        if block:
            blocked[s] = block
        if ranks[s] <= cfg.universe_size or (s in previous and ranks[s] <= cfg.universe_exit_rank):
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
        "blocked": {s: w for s, w in blocked.items() if s in members},
        "excluded": excluded,
    }
