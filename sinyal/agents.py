"""Eleştiri ajanları (TradingAgents deseni, sadeleştirilmiş).

Kullanıcı isteğiyle hiçbir API anahtarı okunmaz ve dil modeli çağrılmaz: ajanlar kural tabanlıdır.
Ajanlar sayı üretemez; yalnızca güveni düşürebilir ya da veto edebilir. İleride bir dil modeli
bağlanırsa aynı ``Verdict`` şemasını döndürmesi yeterlidir.
"""
from __future__ import annotations

import asyncio
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

TIMEOUT_S = 15.0


class Verdict(BaseModel):
    verdict: Literal["destek", "çekince", "veto"]
    confidence_delta: float = Field(ge=-0.3, le=0.0)
    reasons: list[str] = []
    user_summary_tr: str = ""


def _ok(reason="") -> dict:
    return {"verdict": "destek", "confidence_delta": 0.0, "reasons": [reason] if reason else []}


def _doubt(delta: float, reason: str, tr: str) -> dict:
    return {"verdict": "çekince", "confidence_delta": delta, "reasons": [reason], "user_summary_tr": tr}


async def bull(c, ctx) -> dict:
    f = c.feature_snapshot
    with_trend = f.get("dir4") == (1 if c.direction == "AL" else -1)
    return _ok("4s yönü aynı" if with_trend else "")


async def bear(c, ctx) -> dict:
    f = c.feature_snapshot
    rsi = f.get("rsi")
    if rsi is not None and c.order_type == "market":
        if (c.direction == "AL" and rsi > 75) or (c.direction == "SAT" and rsi < 25):
            return _doubt(-0.2, f"rsi={rsi:.0f}", "Fiyat kısa sürede çok yol gitti, geri dönebilir.")
    return _ok()


async def devil(c, ctx) -> dict:
    """Bu kurulum neden şimdi bozulabilir?"""
    f = c.feature_snapshot
    vz = f.get("vol_z")
    if c.order_type == "market" and vz is not None and vz < -0.5:
        return _doubt(-0.1, f"vol_z={vz:.1f}", "Hacim zayıf, hareket yarıda kalabilir.")
    pct = f.get("atr_pct")
    if pct is not None and pct > 0.04:
        return _doubt(-0.15, f"atr_pct={pct:.3f}", "Fiyat çok hızlı dalgalanıyor.")
    return _ok()


async def risk_officer(c, ctx) -> dict:
    """Likidite ve açık pozisyonlarla korelasyon. Yaklaşan olay takvimi için veri kaynağı yoktur."""
    linked = [s for s, v in ctx.get("open_corr", {}).items() if v > 0.9]
    if linked:
        return {"verdict": "veto", "confidence_delta": -0.3, "reasons": [f"korelasyon>0.9: {linked}"],
                "user_summary_tr": "Açık işlemle neredeyse aynı hareket ediyor."}
    if ctx.get("group") == 2:
        return _doubt(-0.05, "likidite grubu 51-100", "Bu tokenda alış satış daha az, fiyat kayabilir.")
    return _ok()


async def funding_analyst(c, ctx) -> dict:
    """Vadelide kalabalık taraf yüksek fonlama öder."""
    rate = ctx.get("funding")
    if rate is None:
        return _ok()
    paid = rate if c.direction == "AL" else -rate
    if paid > ctx.get("funding_warn", 0.0005):
        return _doubt(-0.15, f"fonlama={rate:.4%}", "Bu yönde işlem tutmanın ücreti şu an yüksek.")
    return _ok()


AGENTS = (("fonlama", funding_analyst), ("boga", bull), ("ayi", bear), ("seytan", devil), ("risk", risk_officer))


async def review(candidate, ctx: dict, agents=AGENTS, timeout: float = TIMEOUT_S) -> dict:
    """Deterministik hakem: tek veto eler; çekinceler güveni düşürür."""
    outputs, confidence, veto, timed_out, note = {}, 1.0, False, False, ""
    for name, agent in agents:
        result = None
        for _ in range(2):  # geçersiz çıktıda 1 tekrar, sonra yok say
            try:
                result = Verdict.model_validate(await asyncio.wait_for(agent(candidate, ctx), timeout))
                break
            except asyncio.TimeoutError:
                timed_out = True
                break
            except (ValidationError, ValueError, TypeError):
                continue
        if result is None:
            outputs[name] = {"atlandi": True}
            continue
        outputs[name] = result.model_dump()
        if result.verdict == "veto":
            veto = True
        elif result.verdict == "çekince":
            confidence += result.confidence_delta
            note = note or result.user_summary_tr
    if timed_out:
        confidence -= 0.2
    return {"veto": veto, "confidence": round(max(0.1, min(1.0, confidence)), 3), "outputs": outputs,
            "timed_out": timed_out, "note": note, "cost_usd": 0.0}
