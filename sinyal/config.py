"""Tüm ayarlar tek yerde. API anahtarı ya da canlı işlem ayarı bilerek yoktur."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

HOUR = 3_600_000
M15 = 900_000
DAY = 24 * HOUR
TF_MS = {"15m": M15, "1h": HOUR, "4h": 4 * HOUR}

# Evrenden dışlananlar (bölüm 3.2)
STABLECOINS = {
    "USDC", "FDUSD", "DAI", "TUSD", "BUSD", "USDP", "USDD", "PYUSD", "USDE", "USD1",
    "GUSD", "FRAX", "LUSD", "EUR", "EURI", "GBP", "TRY", "AEUR", "XUSD", "BFUSD", "RLUSD", "USDS",
}
WRAPPED = {"WBTC", "WETH", "WBETH", "STETH", "WSTETH", "CBBTC", "BNSOL", "WEETH", "TBTC"}
# Vadelide listelenen kripto olmayan kontratlar (hisse, emtia); "token" taraması dışında.
NON_CRYPTO = {
    "XAU", "XAG", "XPT", "XPD", "PAXG", "XAUT", "TSLA", "NVDA", "AAPL", "MSTR", "COIN", "HOOD", "AMZN",
    "GOOGL", "META", "MSFT", "CRCL", "PLTR", "INTC", "BZ", "CL", "NATGAS", "SPY", "QQQ", "SNDK", "MU",
}
# Kaldıraçlı token ekleri; "JUP" gibi gerçek adlar elenmesin diye taban en az 2 harf olan
# bilinen bir tokene eklenmiş olmalı (universe.py bunu kontrol eder).
LEVERAGE_SUFFIXES = ("UP", "DOWN", "BULL", "BEAR", "3L", "3S")


@dataclass
class Config:
    var_dir: Path = field(default_factory=lambda: Path(os.getenv("SINYAL_VAR", ROOT / "var")))
    start_equity: float = field(default_factory=lambda: float(os.getenv("SINYAL_KASA", "10000")))

    primary_exchange: str = field(default_factory=lambda: os.getenv("SINYAL_BORSA1", "binance"))
    secondary_exchange: str = field(default_factory=lambda: os.getenv("SINYAL_BORSA2", "okx"))
    fallback_exchange: str = field(default_factory=lambda: os.getenv("SINYAL_BORSA3", "bybit"))

    # Maliyet (bölüm 6)
    fee: float = 0.0005          # Binance USDT-M standart alıcı (taker) ücreti
    funding_warn: float = 0.0005  # 8 saatlik fonlama bu yönde bundan yüksekse ajan uyarır
    slippage: tuple = (0.0005, 0.0010, 0.0020)  # ilk 20 / 21-50 / 51-100
    liquidity_coef: tuple = (1.0, 0.85, 0.7)
    min_rr: float = 1.5

    # Risk (bölüm 9)
    risk_pct: float = 0.01
    max_open: int = 3
    max_total_risk: float = 0.03
    max_beta_risk: float = 0.03
    corr_limit: float = 0.7
    daily_loss_stop: float = 0.03
    loss_streak: int = 3
    loss_streak_wait: int = DAY

    # Evren
    universe_size: int = 100
    universe_exit_rank: int = 130
    min_history_days: int = 180
    max_spread: float = 0.0015
    depth_multiple: float = 20.0

    # Tarama
    window: int = 1500           # 1s mum; göstergelerin başlangıç etkisi ihmal edilebilir
    concurrency: int = 8
    scan_deadline_s: float = 180.0
    scan_offset_ms: int = 20_000
    score_threshold: float = 0.02
    shortlist: int = 10
    max_cards: int = 5
    price_drift: float = 0.003
    limit_ttl_bars: int = 24

    @property
    def db_path(self) -> Path:
        return self.var_dir / "sinyal.db"


def liquidity_group(rank: int) -> int:
    """Hacim sırasından (1 tabanlı) grup: 0 = ilk 20, 1 = 21-50, 2 = 51+."""
    return 0 if rank <= 20 else 1 if rank <= 50 else 2
