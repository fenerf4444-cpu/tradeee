"""Kullanıcıya giden her metin: Türkçe, en fazla 2 cümle, jargonsuz."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

TR = timezone(timedelta(hours=3))

REASONS = {
    ("trend_devam", "AL"): "Yükseliş sürüyor ve fiyat kısa bir geri çekilmeden sonra yeniden yukarı döndü.",
    ("trend_devam", "SAT"): "Düşüş sürüyor ve fiyat kısa bir toparlanmadan sonra yeniden aşağı döndü.",
    ("kirilim", "AL"): "Hacim artarken fiyat son günlerin tepesini aştı.",
    ("kirilim", "SAT"): "Hacim artarken fiyat son günlerin dibinin altına indi.",
    ("destek_donus", "AL"): "Fiyat güçlü bir desteğe geri gelirse oradan almak için bekleyen emir.",
    ("direnc_donus", "SAT"): "Fiyat güçlü bir dirence yükselirse oradan satmak için bekleyen emir.",
    ("goreli_guc", "AL"): "Bu token Bitcoin'den güçlü gidiyor ve fiyat desteğe geri çekildi.",
}

NO_SIGNAL_SYMBOL = "Şu an net bir fırsat görmüyorum. Fiyat kararlı değil, beklemek daha iyi."
NOTHING_VALIDATED = ("Hiçbir yöntem geçmiş testini geçemediği için öneri göstermiyorum. "
                     "Tarama arka planda sürüyor.")
DATA_PROBLEM = "Veri kaynağında sorun var, bekliyorum."
DISCLAIMER = "Sanal parayla deneme. Yatırım tavsiyesi değildir."


def hhmm(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, TR).strftime("%H:%M")


def no_signal(next_ms: int) -> str:
    return f"Şu an net bir fırsat görmüyorum. Bir sonraki tarama saat {hhmm(next_ms)}'da."


def price(x: float) -> str:
    """Türkçe biçim: 94.200 · 182,40 · 0,00001234"""
    a = abs(x)
    digits = 0 if a >= 10_000 else 2 if a >= 1 else 4 if a >= 0.01 else 8
    s = f"{x:,.{digits}f}"
    return s.replace(",", "§").replace(".", ",").replace("§", ".")
