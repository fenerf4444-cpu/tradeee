"""Göstergeler. Hepsi nedenseldir: t anındaki değer yalnızca t ve öncesini kullanır."""
from __future__ import annotations

import numpy as np
import pandas as pd


def ema(x: pd.Series, n: int) -> pd.Series:
    return x.ewm(span=n, adjust=False).mean()


def wilder(x: pd.Series, n: int) -> pd.Series:
    """Wilder yumuşatması: ilk değer n elemanın ortalaması."""
    a = x.to_numpy(float)
    out = np.full(len(a), np.nan)
    start = int(np.argmax(~np.isnan(a))) if len(a) else 0
    if len(a) - start < n:
        return pd.Series(out, index=x.index)
    prev = out[start + n - 1] = a[start:start + n].mean()
    for i in range(start + n, len(a)):
        prev = out[i] = (prev * (n - 1) + a[i]) / n
    return pd.Series(out, index=x.index)


def true_range(df: pd.DataFrame) -> pd.Series:
    pc = df.c.shift(1)
    tr = pd.concat([df.h - df.l, (df.h - pc).abs(), (df.l - pc).abs()], axis=1).max(axis=1)
    return tr


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    return wilder(true_range(df), n)


def rsi(c: pd.Series, n: int = 14) -> pd.Series:
    d = c.diff()
    up = wilder(d.clip(lower=0), n)
    down = wilder((-d).clip(lower=0), n)
    out = 100 - 100 / (1 + up / down.replace(0, np.nan))
    return out.where(down != 0, 100.0).where(up.notna())


def adx(df: pd.DataFrame, n: int = 14) -> pd.Series:
    up = df.h.diff()
    down = -df.l.diff()
    plus = up.where((up > down) & (up > 0), 0.0)
    minus = down.where((down > up) & (down > 0), 0.0)
    plus.iloc[:1] = minus.iloc[:1] = np.nan
    tr = true_range(df)
    tr.iloc[:1] = np.nan
    a = wilder(tr, n).replace(0, np.nan)
    pdi = 100 * wilder(plus, n) / a
    mdi = 100 * wilder(minus, n) / a
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return wilder(dx, n)


def bollinger(c: pd.Series, n: int = 20, k: float = 2.0):
    mid = c.rolling(n).mean()
    sd = c.rolling(n).std(ddof=0)
    return mid - k * sd, mid, mid + k * sd


def donchian(df: pd.DataFrame, n: int = 20):
    """Önceki n mumun tepe ve dibi (şimdiki mum hariç)."""
    return df.l.rolling(n).min().shift(1), df.h.rolling(n).max().shift(1)


def zscore(x: pd.Series, n: int = 48) -> pd.Series:
    """Şimdiki değerin, önceki n değere göre sapması."""
    m = x.rolling(n).mean().shift(1)
    s = x.rolling(n).std(ddof=1).shift(1)
    return (x - m) / s.replace(0, np.nan)


def pivot_levels(df: pd.DataFrame, k: int = 5, keep: int = 12):
    """Onaylanmış salınım dip/tepelerinden en yakın destek ve direnç.

    i mumundaki pivot ancak i+k kapandıktan sonra bilinir; bu yüzden geleceği görmez.
    """
    h, l, c = df.h.to_numpy(float), df.l.to_numpy(float), df.c.to_numpy(float)
    n = len(df)
    sup, res = np.full(n, np.nan), np.full(n, np.nan)
    levels: list[float] = []
    for t in range(n):
        i = t - k
        if i >= k:
            if l[i] == l[i - k:t + 1].min():
                levels.append(l[i])
            if h[i] == h[i - k:t + 1].max():
                levels.append(h[i])
            del levels[:-keep]
        below = [x for x in levels if x < c[t]]
        above = [x for x in levels if x > c[t]]
        if below:
            sup[t] = max(below)
        if above:
            res[t] = min(above)
    return pd.Series(sup, index=df.index), pd.Series(res, index=df.index)


def resample_4h(df: pd.DataFrame) -> pd.DataFrame:
    """1s mumlardan yalnızca tamamlanmış 4s mumları."""
    four = 4 * 3_600_000
    g = df.groupby(df.t // four * four)
    out = g.agg(o=("o", "first"), h=("h", "max"), l=("l", "min"), c=("c", "last"), v=("v", "sum"), n=("t", "size"))
    out = out[out.n == 4].drop(columns="n")
    out.index.name = "t"
    return out.reset_index()
