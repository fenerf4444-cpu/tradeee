import asyncio
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sinyal.config import Config, HOUR       # noqa: E402
from fake_app import fake_engine             # noqa: E402

NOW = 1_800_000_000_000 // HOUR * HOUR + 600_000  # sabit saat: saat başını 10 dk geçe


def walk(n=3000, start=100.0, seed=0, vol=0.008, t0=1_600_000_000_000 // HOUR * HOUR):
    rng = np.random.default_rng(seed)
    c = start * np.exp(np.cumsum(vol * rng.standard_normal(n)))
    o = np.r_[start, c[:-1]]
    h = np.maximum(o, c) * (1 + vol * rng.random(n) / 2)
    low = np.minimum(o, c) * (1 - vol * rng.random(n) / 2)
    return pd.DataFrame({"t": t0 + HOUR * np.arange(n), "o": o, "h": h, "l": low, "c": c,
                         "v": 1000 * (0.5 + rng.random(n))})


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def cfg(tmp_path):
    return Config(var_dir=tmp_path, min_history_days=30)


@pytest.fixture
def engine(cfg):
    e = fake_engine(cfg, clock=lambda: NOW)
    run(e.scan())
    return e
