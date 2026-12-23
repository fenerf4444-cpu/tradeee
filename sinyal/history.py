"""Doğrulama için Binance USDT-M vadeli geçmişi: Binance'in herkese açık arşivi (data.binance.vision).

Sonradan kaldırılan kontratlar da arşivde durur; hayatta kalma yanlılığı bu yüzden küçüktür.
Anahtar gerekmez. Yarıda kalırsa tekrar çalıştırın, biten dosyalar atlanır.
"""
from __future__ import annotations

import argparse
import asyncio
import io
import logging
import re
import zipfile
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree

import httpx
import pandas as pd

from .config import Config, NON_CRYPTO
from .store import COLS
from .universe import name_exclusion

log = logging.getLogger("sinyal")

BASE = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"


async def get(client, url, **kw) -> bytes | None:
    for wait in (1, 2, 4, 8, None):
        try:
            r = await client.get(url, **kw)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.content
        except httpx.HTTPError:
            if wait is None:
                raise
            await asyncio.sleep(wait)


async def list_symbols(client) -> list[str]:
    out, marker = [], ""
    while True:
        body = await get(client, BASE, params={"delimiter": "/", "prefix": "data/futures/um/monthly/klines/",
                                               "marker": marker})
        root = ElementTree.fromstring(body)
        out += [e.text.rstrip("/").split("/")[-1] for e in root.iter(f"{NS}Prefix") if e.text.count("/") == 6]
        if root.findtext(f"{NS}IsTruncated") != "true":
            return out
        marker = root.findtext(f"{NS}NextMarker")


def read_zip(content: bytes) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        text = z.read(z.namelist()[0]).decode()
    header = None if text[:1].isdigit() else 0
    return pd.read_csv(io.StringIO(text), header=header)


def months_back(n: int, now: datetime) -> list[str]:
    y, m = now.year, now.month
    out = []
    for _ in range(n):
        m -= 1
        if not m:
            y, m = y - 1, 12
        out.append(f"{y}-{m:02d}")
    return out[::-1]


async def symbol_history(client, sem, symbol: str, months: list[str], days: list[str], out, funding_dir):
    base = symbol.removesuffix("USDT")

    async def fetch(path):
        async with sem:
            return await get(client, f"{BASE}/{path}")

    async def series(kind: str, names: list[str]):
        return [c for c in await asyncio.gather(*map(fetch, names)) if c]

    k = f"data/futures/um/{{p}}/klines/{symbol}/1h/{symbol}-1h-{{d}}.zip"
    blobs = await series("kline", [k.format(p="monthly", d=m) for m in months] +
                         [k.format(p="daily", d=d) for d in days])
    if not blobs:
        return
    frames = [read_zip(b).iloc[:, :6].set_axis(COLS, axis=1) for b in blobs]
    df = pd.concat(frames).drop_duplicates("t").sort_values("t").astype(float).astype({"t": "int64"})
    df.to_parquet(out / f"{base}.parquet", index=False)
    f = f"data/futures/um/monthly/fundingRate/{symbol}/{symbol}-fundingRate-{{d}}.zip"
    blobs = await series("funding", [f.format(d=m) for m in months])
    if blobs:
        frames = [read_zip(b).iloc[:, [0, -1]].set_axis(["t", "rate"], axis=1) for b in blobs]
        fr = pd.concat(frames).drop_duplicates("t").sort_values("t").astype({"t": "int64", "rate": float})
        fr.to_parquet(funding_dir / f"{base}.parquet", index=False)


async def run(months: int):
    cfg = Config()
    out, funding_dir = cfg.var_dir / "history", cfg.var_dir / "funding"
    out.mkdir(parents=True, exist_ok=True)
    funding_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    month_list = months_back(months, now)
    days = [f"{now.year}-{now.month:02d}-{d:02d}" for d in range(1, (now - timedelta(days=1)).day + 1)
            if now.day > 1]
    async with httpx.AsyncClient(timeout=60, limits=httpx.Limits(max_connections=32)) as client:
        symbols = [s for s in await list_symbols(client) if re.fullmatch(r"[A-Z0-9]+USDT", s)]
        bases = {s.removesuffix("USDT") for s in symbols}
        symbols = [s for s in symbols if not name_exclusion(s.removesuffix("USDT"), bases)
                   and s.removesuffix("USDT") not in NON_CRYPTO]
        log.info("%d kontrat indirilecek", len(symbols))
        sem = asyncio.Semaphore(32)
        todo = [s for s in symbols if not (out / f"{s.removesuffix('USDT')}.parquet").exists()]
        for i in range(0, len(todo), 8):
            await asyncio.gather(*[symbol_history(client, sem, s, month_list, days, out, funding_dir)
                                   for s in todo[i:i + 8]])
            if i % 80 == 0:
                log.info("%d / %d", i + len(todo[i:i + 8]), len(todo))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--ay", type=int, default=36, help="kaç aylık veri")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(run(args.ay))


if __name__ == "__main__":
    main()
