"""Token başına veri kontrolleri (bölüm 4). Her fonksiyon sorun varsa kısa nedeni döndürür."""
from __future__ import annotations

import math

import pandas as pd

from . import indicators as ind

CLOCK_WARN_MS, CLOCK_HALT_MS = 2_000, 10_000
FRESH_EXTRA_MS = 90_000
TICKER_MAX_AGE_MS = 10_000
SOURCE_DIFF = 0.005
OUTLIER_ATR = 6.0


def clock_skew(local_ms: int, exchange_ms: int) -> tuple[str, int]:
    skew = abs(local_ms - exchange_ms)
    return ("dur" if skew > CLOCK_HALT_MS else "uyar" if skew > CLOCK_WARN_MS else "tamam"), skew


def closed_only(rows: list, tf_ms: int, exchange_now: int) -> list:
    return [r for r in rows if r[0] + tf_ms <= exchange_now]


def order_problem(df: pd.DataFrame, tf_ms: int) -> str | None:
    t = df.t.tolist()
    if any(b <= a for a, b in zip(t, t[1:])):
        return "zaman sırası bozuk ya da tekrar eden mum"
    if any(x % tf_ms for x in t):
        return "mum zamanı dilim sınırında değil"
    return None


def gaps(df: pd.DataFrame, tf_ms: int) -> list[int]:
    t = df.t.tolist()
    return [a + tf_ms for a, b in zip(t, t[1:]) if b - a > tf_ms]


def consistency_problem(df: pd.DataFrame) -> str | None:
    vals = df[["o", "h", "l", "c", "v"]]
    if vals.isna().any().any() or not all(map(math.isfinite, vals.to_numpy().ravel())):
        return "eksik değer (NaN)"
    if (df[["o", "h", "l", "c"]] <= 0).any().any():
        return "sıfır ya da eksi fiyat"
    if (df.v < 0).any():
        return "eksi hacim"
    if (df.l > df[["o", "c"]].min(axis=1)).any() or (df.h < df[["o", "c"]].max(axis=1)).any():
        return "tepe/dip değerleri tutarsız"
    return None


def outliers(df: pd.DataFrame, last_n: int = 48) -> list[int]:
    """Getirisi 6 × ATR(14)'ten büyük mumların açılış zamanları (ikinci kaynakla doğrulanmalı)."""
    if len(df) < 20:
        return []
    a = ind.atr(df).shift(1)
    move = (df.c - df.c.shift(1)).abs()
    bad = df[(move > OUTLIER_ATR * a)].tail(last_n)
    return [int(t) for t in bad.t if t >= df.t.iloc[-min(last_n, len(df))]]


def disagreement(a: float, b: float) -> bool:
    return abs(a - b) / a > SOURCE_DIFF


def stale_problem(df: pd.DataFrame, tf_ms: int, exchange_now: int) -> str | None:
    if df.empty:
        return "veri yok"
    if exchange_now - (int(df.t.iloc[-1]) + tf_ms) > tf_ms + FRESH_EXTRA_MS:
        return "veri eski"
    return None


def ticker_problem(ticker: dict, now: int) -> str | None:
    if not ticker.get("bid") or not ticker.get("ask") or ticker["bid"] <= 0 or ticker["ask"] <= 0:
        return "anlık fiyat yok"
    if now - ticker["ts"] > TICKER_MAX_AGE_MS:
        return "anlık fiyat eski"
    return None
