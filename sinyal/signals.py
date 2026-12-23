"""Kurulum türleri: her biri sürümlü, deterministik bir kural fonksiyonu.

Girdi: özellik satırı + bağlam. Çıktı: aday ya da None. Sayıları yalnızca bu kod üretir.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

RULE_VERSION = "k1"

SETUPS = ("trend_devam", "kirilim", "destek_donus", "direnc_donus", "goreli_guc")
LIMIT_SETUPS = ("destek_donus", "direnc_donus")  # DİP ve TEP: bekleyen limit emir

# Parametre setleri yalnızca walk-forward eğitim penceresinde seçilir (bölüm 7.2).
PARAM_SETS = (
    {"vol_z": 1.5, "min_adx": 22.0},
    {"vol_z": 2.0, "min_adx": 22.0},
    {"vol_z": 1.5, "min_adx": 28.0},
    {"vol_z": 2.0, "min_adx": 28.0},
)


@dataclass
class Candidate:
    symbol: str
    direction: str          # AL | SAT
    setup_type: str
    entry: float
    stop: float
    take_profit: float
    rr: float               # maliyet sonrası
    quality: float          # 0..1
    rule_version: str
    feature_snapshot: dict

    @property
    def order_type(self) -> str:
        return "limit" if self.setup_type in LIMIT_SETUPS else "market"

    def as_dict(self) -> dict:
        return asdict(self) | {"order_type": self.order_type}


def net_rr(side: int, entry: float, stop: float, tp: float, fee: float, slip: float) -> float:
    cost_in = entry * (fee + slip)
    reward = side * (tp - entry) - cost_in - tp * (fee + slip)
    risk = side * (entry - stop) + cost_in + stop * (fee + slip)
    return reward / risk if risk > 0 else -1.0


def _ok(*values) -> bool:
    return all(v is not None and v == v for v in values)  # NaN != NaN


def _trend_devam(r, ctx, p, side):
    if r["regime"] != "trend" or r["adx"] < p["min_adx"] or r["dir4"] != side:
        return None
    if not (side * (r["c"] - r["ema50"]) > 0 and side * (r["ema50"] - r["ema200"]) > 0):
        return None
    touched = r["low3"] <= r["ema20"] if side > 0 else r["high3"] >= r["ema20"]
    if not (touched and side * (r["c"] - r["ema20"]) > 0 and side * (r["c"] - r["o"]) > 0):
        return None
    swing = min(r["low3"], r["sup"] if _ok(r["sup"]) else r["low3"]) if side > 0 else \
        max(r["high3"], r["res"] if _ok(r["res"]) else r["high3"])
    opposite = r["res"] if side > 0 else r["sup"]
    if not _ok(opposite):
        return None
    return r["c"], swing, opposite, min(1.0, r["adx"] / 40)


def _kirilim(r, ctx, p, side):
    edge = r["don_hi"] if side > 0 else r["don_lo"]
    if not _ok(edge, r["vol_z"], r["don_hi"], r["don_lo"]):
        return None
    if not (side * (r["c"] - edge) > 0 and r["vol_z"] >= p["vol_z"]):
        return None
    height = r["don_hi"] - r["don_lo"]
    stop = edge - side * 0.5 * r["atr"]
    # Karşı seviye yoksa (yeni tepe/dip) kanal yüksekliği kadar ölçülü hareket.
    opposite = r["res"] if side > 0 else r["sup"]
    measured = r["c"] + side * height
    tp = opposite if _ok(opposite) and side * (opposite - measured) > 0 else measured
    return r["c"], stop, tp, min(1.0, r["vol_z"] / 4)


def _goreli_guc(r, ctx, p, side):
    if side < 0 or not _ok(ctx.get("rs7"), ctx.get("rs30"), ctx.get("mom_rank")):
        return None
    if not (ctx["rs7"] > 0 and ctx["rs30"] > 0 and ctx["mom_rank"] >= 0.8):
        return None
    if not (r["low3"] <= r["ema20"] and r["c"] > r["ema20"] and r["c"] > r["o"] and r["c"] > r["ema200"]):
        return None
    if not _ok(r["res"]):
        return None
    return r["c"], r["low3"], r["res"], min(1.0, ctx["mom_rank"] * 0.6 + min(ctx["rs7"], 0.2) * 2)


def _level_bounce(r, ctx, p, side):
    """Destekten (side=+1) ya da dirençten (side=-1) bekleyen limit emir."""
    level, opposite = (r["sup"], r["res"]) if side > 0 else (r["res"], r["sup"])
    if not _ok(level, opposite):
        return None
    dist = side * (r["c"] - level)
    if not 0.2 * r["atr"] <= dist <= 3 * r["atr"]:
        return None
    return level, level - side * r["atr"], opposite, max(0.0, 1 - dist / (3 * r["atr"])) * 0.5 + 0.4


_RULES = {
    "trend_devam": (_trend_devam, (1, -1)),
    "kirilim": (_kirilim, (1, -1)),
    "destek_donus": (_level_bounce, (1,)),
    "direnc_donus": (_level_bounce, (-1,)),
    "goreli_guc": (_goreli_guc, (1,)),
}


def evaluate(symbol: str, row: dict, ctx: dict, setup: str, params: dict, *,
             fee: float, slip: float, min_rr: float, is_btc: bool = False,
             btc_crash: bool = False) -> list[Candidate]:
    rule, sides = _RULES[setup]
    out = []
    if not _ok(row["atr"], row["ema200"], row["adx"]) or row["atr"] <= 0 or row["regime"] == "asiri":
        return out
    for side in sides:
        if side > 0 and btc_crash and not is_btc:
            continue  # BTC sert düşüşteyken altcoinlerde AL yok
        if row["dir4"] == -side and row["regime"] != "yatay":
            continue  # 4s yönüne karşı yalnızca yatay piyasada
        res = rule(row, ctx, params, side)
        if res is None:
            continue
        entry, stop, tp, quality = res
        # Stop yapısal seviyenin ötesinde ve en az 1 ATR uzakta.
        stop = stop - side * 0.1 * row["atr"]
        if side * (entry - stop) < row["atr"]:
            stop = entry - side * row["atr"]
        if stop <= 0 or side * (tp - entry) <= 0:
            continue
        rr = net_rr(side, entry, stop, tp, fee, slip)
        if rr < min_rr:
            continue
        snap = {k: (None if not _ok(v) else v) for k, v in row.items()} | {"ctx": ctx}
        out.append(Candidate(symbol, "AL" if side > 0 else "SAT", setup, float(entry), float(stop), float(tp),
                             round(float(rr), 3), round(float(max(0.05, quality)), 3), RULE_VERSION, snap))
    return out


def row_dict(features, i: int = -1) -> dict:
    r = features.iloc[i]
    return {k: (v.item() if hasattr(v, "item") else v) for k, v in r.items()}
