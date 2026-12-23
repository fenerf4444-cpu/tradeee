"""Token başına özellik tablosu ve kesitsel (tokenler arası) özellikler."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import indicators as ind
from .config import HOUR

FOUR = 4 * HOUR


def build(df: pd.DataFrame) -> pd.DataFrame:
    """Kapalı 1s mumlardan özellik tablosu (satır = mum)."""
    f = df[["t", "o", "h", "l", "c", "v"]].reset_index(drop=True).copy()
    f["ema20"], f["ema50"], f["ema200"] = ind.ema(f.c, 20), ind.ema(f.c, 50), ind.ema(f.c, 200)
    f["adx"] = ind.adx(f)
    f["rsi"] = ind.rsi(f.c)
    f["atr"] = ind.atr(f)
    f["atr_pct"] = f.atr / f.c
    f["bb_lo"], _, f["bb_hi"] = ind.bollinger(f.c)
    f["don_lo"], f["don_hi"] = ind.donchian(f)
    f["vol_z"] = ind.zscore(f.v, 48)
    f["sup"], f["res"] = ind.pivot_levels(f)
    f["low3"] = f.l.rolling(3).min()
    f["high3"] = f.h.rolling(3).max()

    # Aşırı oynak: ATR% kendi 30 günlük medyanının 2,5 katından büyük.
    wild = f.atr_pct > 2.5 * f.atr_pct.rolling(720, min_periods=200).median()
    f["regime"] = np.where(wild, "asiri", np.where(f.adx > 22, "trend", "yatay"))

    # 4s yönü: yalnızca t mumunun kapanışında tamamlanmış 4s mumları görünür.
    h4 = ind.resample_4h(f)
    if len(h4):
        e50 = ind.ema(h4.c, 50)
        adx4 = ind.adx(h4)
        e200 = ind.ema(h4.c, 200)
        d = np.where((h4.c > e50) & (e50 > e50.shift(3)), 1, np.where((h4.c < e50) & (e50 < e50.shift(3)), -1, 0))
        crash = (h4.c < e200) & (adx4 > 25) & (np.arange(len(h4)) >= 200)
        known = pd.DataFrame({"known": h4.t + FOUR, "dir4": d, "crash4": crash.astype(int)})
        merged = pd.merge_asof(pd.DataFrame({"known": f.t + HOUR}), known, on="known", direction="backward")
        f["dir4"] = merged.dir4.fillna(0).astype(int).to_numpy()
        f["crash4"] = merged.crash4.fillna(0).astype(bool).to_numpy()
    else:
        f["dir4"], f["crash4"] = 0, False
    return f


def returns_panel(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Sembol sütunlu kapanış tablosu (t indeksli)."""
    return pd.DataFrame({s: f.set_index("t").c for s, f in frames.items()}).sort_index()


def cross_section(closes: pd.DataFrame, btc: str = "BTC/USDT", member: pd.DataFrame | None = None) -> dict:
    """BTC'ye göre güç, korelasyon, beta ve evren içi momentum sırası.

    ``member`` (aynı şekilli bool tablo) verilirse sıralama yalnızca o anki evrende yapılır.
    """
    base = closes[btc]
    rs7 = closes.pct_change(168, fill_method=None).sub(base.pct_change(168, fill_method=None), axis=0)
    rs30 = closes.pct_change(720, fill_method=None).sub(base.pct_change(720, fill_method=None), axis=0)
    r = closes.pct_change(fill_method=None)
    rb = r[btc]
    corr = r.rolling(720, min_periods=240).corr(rb)
    beta = r.rolling(720, min_periods=240).cov(rb).div(rb.rolling(720, min_periods=240).var(), axis=0)
    mom = closes.pct_change(168, fill_method=None)
    if member is not None:
        mom = mom.where(member)
    rank = mom.rank(axis=1, pct=True)
    return {"rs7": rs7, "rs30": rs30, "corr": corr, "beta": beta, "mom_rank": rank}


def context_at(cs: dict, symbol: str, t: int) -> dict:
    out = {}
    for k, table in cs.items():
        v = table.at[t, symbol] if (t in table.index and symbol in table.columns) else np.nan
        out[k] = None if pd.isna(v) else float(v)
    return out
