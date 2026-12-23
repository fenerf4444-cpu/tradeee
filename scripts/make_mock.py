"""data/mock altındaki 5 sabit CSV'yi üretir (tohumlu, tekrar üretilebilir). Fiyatlar temsilîdir."""
import csv
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent.parent / "data" / "mock"
N = 1600


def candles(path, seed, wick=0.004, volume=1000.0):
    rng = np.random.default_rng(seed)
    rows, prev = [], path[0]
    for i, c in enumerate(path):
        o = prev
        h = max(o, c) * (1 + wick * rng.uniform(0.3, 1))
        low = min(o, c) * (1 - wick * rng.uniform(0.3, 1))
        rows.append([i, o, h, low, c, volume * rng.uniform(0.7, 1.3)])
        prev = c
    return rows


def wave(n, start, end, amp, period, seed, noise=0.0015):
    rng = np.random.default_rng(seed)
    x = np.arange(n)
    base = np.linspace(start, end, n)
    return base * (1 + amp * np.sin(2 * np.pi * x / period) + noise * rng.standard_normal(n))


def save(name, rows):
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / f"{name}.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow("i o h l c v".split())
        w.writerows([r[0]] + [f"{v:.8g}" for v in r[1:]] for r in rows)


# BTC: sakin, hafif yükseliş
save("BTC", candles(wave(N, 80_000, 95_000, 0.006, 60, 1), 1))

# ETH: yükseliş, ardından dar bant ve hacimli kırılım (AL)
path = np.concatenate([wave(N - 41, 2500, 3300, 0.008, 70, 2), wave(40, 3300, 3300, 0.022, 20, 3), [3420.0]])
rows = candles(path, 2)
rows[-1][5] = 6000.0
save("ETH", rows)

# SOL: geniş yatay bant; fiyat desteğin biraz üstünde (DİP, bekleyen emir)
phase = 2 * np.pi * (np.arange(N) - (N - 1)) / 30
rng = np.random.default_rng(4)
path = 182 * (1 + 0.04 * np.sin(phase - 2.9) + 0.003 * rng.standard_normal(N))
save("SOL", candles(path, 4))

# AVAX: geniş yatay bant; fiyat dirence yakın (TEP, bekleyen emir)
rng = np.random.default_rng(5)
path = 36 * (1 + 0.04 * np.sin(phase + 0.3) + 0.003 * rng.standard_normal(N))
save("AVAX", candles(path, 5))

# LINK: çok dar bant; maliyet sonrası fırsat yok
save("LINK", candles(wave(N, 18, 18, 0.003, 40, 6), 6))
