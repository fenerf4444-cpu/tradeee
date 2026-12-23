"""Pozisyon büyüklüğü ve portföy sınırları (bölüm 9)."""
from __future__ import annotations

import math

import qtmath as qm

from .config import Config, DAY

HARD_MAX_RISK = 0.02


def risk_fraction(cfg: Config, win_rate: float, payoff: float, group: int) -> float:
    """min(%1, çeyrek Kelly, %2); 51-100 grubunda yarısı. Kelly <= 0 ise 0."""
    if payoff <= 0:
        return 0.0
    kelly = qm.kelly_fraction(p=min(max(win_rate, 0.0), 1.0), b=payoff)
    frac = max(0.0, min(cfg.risk_pct, float(kelly) * 0.25, HARD_MAX_RISK))
    return frac / 2 if group == 2 else frac


def quantity(cfg: Config, equity: float, frac: float, entry: float, stop: float, step: float) -> float:
    """Stopta ücret dahil kayıp = kasa × frac. Kaldıraç yok: tek işlem kasanın 1/3'ünü aşamaz."""
    frac = min(frac, HARD_MAX_RISK)
    per_unit = abs(entry - stop) + cfg.fee * (entry + stop)
    if per_unit <= 0 or entry <= 0 or equity <= 0:
        return 0.0
    qty = min(equity * frac / per_unit, equity / cfg.max_open / (entry * (1 + cfg.fee)))
    if step > 0:
        qty = math.floor(qty / step + 1e-9) * step
    return round(qty, 12)


def open_risk(trade: dict) -> float:
    side = 1 if trade["direction"] == "AL" else -1
    return max(0.0, side * (trade["entry"] - trade["stop"])) * trade["qty"]


def block_reason(cfg: Config, *, equity: float, open_trades: list[dict], direction: str, symbol: str,
                 new_risk: float, beta: float | None, corr: dict[str, float]) -> str | None:
    """İŞLEM AÇ pasifse tek cümlelik nedeni, değilse None. Bekleyen emirler de açık sayılır."""
    if any(t["symbol"] == symbol for t in open_trades):
        return "Bu token için zaten açık bir işlem var."
    if len(open_trades) >= cfg.max_open:
        return f"Aynı anda en fazla {cfg.max_open} işlem açık olabilir."
    if sum(open_risk(t) for t in open_trades) + new_risk > cfg.max_total_risk * equity + 1e-9:
        return "Toplam risk sınırı dolu."
    for t in open_trades:
        c = corr.get(t["symbol"])
        if t["direction"] == direction and c is not None and c > cfg.corr_limit:
            return "Benzer bir işlem zaten açık."
    side = lambda d: 1 if d == "AL" else -1
    total = sum(side(t["direction"]) * (t.get("beta") or 1.0) * open_risk(t) for t in open_trades)
    total += side(direction) * (beta if beta is not None else 1.0) * new_risk
    if abs(total) > cfg.max_beta_risk * equity + 1e-9:
        return "Piyasanın tek yönüne bağlı risk sınırı dolu."
    return None


def halt_reason(cfg: Config, *, now: int, equity: float, closed: list[dict]) -> str | None:
    """Günlük %3 zarar ya da art arda 3 zarar sonrası yeni öneri durur."""
    today = now // DAY
    day_pnl = sum(t["pnl"] for t in closed if t["closed_at"] // DAY == today)
    if day_pnl <= -cfg.daily_loss_stop * (equity - day_pnl):
        return "Bugünkü zarar sınırına ulaşıldı, yarına kadar yeni öneri yok."
    last = sorted(closed, key=lambda t: t["closed_at"])[-cfg.loss_streak:]
    if len(last) == cfg.loss_streak and all(t["pnl"] < 0 for t in last) \
            and now < last[-1]["closed_at"] + cfg.loss_streak_wait:
        return "Art arda 3 zarar oldu, 24 saat bekliyorum."
    return None
