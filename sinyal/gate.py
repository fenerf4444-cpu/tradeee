"""Doğrulama kapısı (bölüm 7): walk-forward, kilitli kasa, çoklu deneme düzeltmesi, Monte Carlo.

Canlı motorla aynı özellik ve kural fonksiyonlarını kullanır.
"""
from __future__ import annotations

import argparse
import json
import logging
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
import qtmath as qm

from . import features, signals
from .config import Config, DAY, HOUR, liquidity_group
from .ledger import Ledger, connect
from .signals import PARAM_SETS, RULE_VERSION, SETUPS, LIMIT_SETUPS
from .store import Store

log = logging.getLogger("sinyal")

MONTH = 30 * DAY
TRAIN, TEST, VAULT = 12 * MONTH, 3 * MONTH, 6 * MONTH
MIN_WALK = 24 * MONTH
N_TRIALS = len(SETUPS) * 3 * len(PARAM_SETS)


# ------------------------------------------------------------------ zaman noktasına sadık evren
def point_in_time_universe(frames: dict, size: int = 100, exit_rank: int = 130, min_days: int = 180):
    """Her gün için, yalnızca bir önceki güne kadarki veriden ilk-100 listesi ve sıraları."""
    volume = pd.DataFrame({s: (f.c * f.v).groupby(f.t // DAY).sum() for s, f in frames.items()}).sort_index()
    volume = volume.reindex(range(int(volume.index.min()), int(volume.index.max()) + 1))
    first = {s: int(f.t.iloc[0]) // DAY for s, f in frames.items()}
    members: set = set()
    out = {}
    for day in volume.index[1:]:
        prev = volume.loc[day - 1].dropna()
        prev = prev[[s for s in prev.index if day - first[s] >= min_days]].sort_values(ascending=False)
        ranks = {s: i + 1 for i, s in enumerate(prev.index)}
        members = {s for s, r in ranks.items() if r <= size or (s in members and r <= exit_rank)}
        out[int(day)] = {s: ranks[s] for s in members}
    return out


# ------------------------------------------------------------------ işlem benzetimi
def simulate(cfg: Config, cand, group: int, o, h, l, t, i: int, funding=None):
    """i mumunun kapanışında üretilen adayı sonraki mumlarda yürütür.

    (çıkış indeksi, R ya da None) döndürür. Aynı mumda stop ve hedef → stop.
    """
    s = 1 if cand.direction == "AL" else -1
    fee, slip = cfg.fee, cfg.slippage[group]
    n = len(o)
    j = i + 1
    if cand.order_type == "limit":
        while j < n and j <= i + cfg.limit_ttl_bars:
            worst = l[j] if s > 0 else h[j]
            if s * (worst - cand.entry) <= 0:
                break
            j += 1
        else:
            return j - 1, None          # dolmadı
        if j >= n:
            return n, None
        entry = o[j] if s * (o[j] - cand.entry) < 0 else cand.entry
        fill_bar = j
    else:
        if j >= n:
            return n, None
        entry, fill_bar = o[j] * (1 + s * slip), -1
    risk = s * (cand.entry - cand.stop) + (cand.entry + cand.stop) * (fee + slip)
    for k in range(j, n):
        worst, best = (l[k], h[k]) if s > 0 else (h[k], l[k])
        price = None
        if s * (worst - cand.stop) <= 0:
            price = o[k] if (k != fill_bar and s * (o[k] - cand.stop) < 0) else cand.stop
        elif k != fill_bar and s * (best - cand.take_profit) >= 0:
            price = cand.take_profit
        if price is not None:
            out = price * (1 - s * slip)
            paid = 0.0
            if funding is not None:
                times, cumulative = funding
                opened = t[fill_bar] if fill_bar >= 0 else t[j]
                a, b = np.searchsorted(times, [opened, t[k] + HOUR], side="right")
                paid = s * (cumulative[b] - cumulative[a]) * entry
            return k, float((s * (out - entry) - (entry + out) * fee - paid) / risk)
    return n, None                       # veri sonunda hâlâ açık: sayılmaz


def symbol_trades(job) -> list[dict]:
    """Tek token: her (kurulum, parametre) için sırayla, aynı anda tek işlem."""
    cfg, symbol, frame, ctx, ranks, crash, funding = job
    f = features.build(frame)
    rows = f.to_dict("records")
    o, h, l, t = (f[k].to_numpy() for k in ("o", "h", "l", "t"))
    ctx_rows = ctx.to_dict("records")
    rank = np.array([ranks.get(i, 0) for i in range(len(rows))])
    trades = []
    for setup in SETUPS:
        # Kurala etki etmeyen parametreler aynı işlemleri üretir; yine de ayrı deneme sayılır.
        for p, params in enumerate(PARAM_SETS):
            busy_until = -1
            for i in range(720, len(rows)):
                if i <= busy_until or not rank[i]:
                    continue
                group = liquidity_group(int(rank[i]))
                c = {k: (None if v != v else v) for k, v in ctx_rows[i].items()}
                found = signals.evaluate(symbol, rows[i], c, setup, params, fee=cfg.fee,
                                         slip=cfg.slippage[group], min_rr=cfg.min_rr,
                                         is_btc=symbol == "BTC/USDT", btc_crash=bool(crash[i]))
                if not found:
                    continue
                cand = found[0]
                busy_until, r = simulate(cfg, cand, group, o, h, l, t, i, funding)
                if r is not None:
                    trades.append({"symbol": symbol, "setup": setup, "p": p, "group": group,
                                   "t": int(t[i]) + HOUR, "exit_t": int(t[busy_until]) + HOUR,
                                   "r": r, "q": cand.quality})
    return trades


def build_trades(cfg: Config, frames: dict, workers: int = 1, funding: dict | None = None) -> pd.DataFrame:
    universe = point_in_time_universe(frames, cfg.universe_size, cfg.universe_exit_rank, cfg.min_history_days)
    ever = set().union(*universe.values()) | {"BTC/USDT"}
    frames = {s: f.reset_index(drop=True) for s, f in frames.items() if s in ever}
    closes = features.returns_panel(frames)
    member = pd.DataFrame(False, index=closes.index, columns=closes.columns)
    days = closes.index // DAY
    for day, ranks in universe.items():
        member.loc[days == day, [s for s in ranks if s in member.columns]] = True
    cs = features.cross_section(closes, member=member)
    btc = features.build(frames["BTC/USDT"])
    crash = pd.Series(btc.crash4.to_numpy(), index=btc.t)

    def jobs():
        for s, f in frames.items():
            ctx = pd.DataFrame({k: v[s].reindex(f.t).to_numpy() for k, v in cs.items()})
            ranks = {i: universe[d][s] for i, d in enumerate((f.t // DAY).tolist()) if s in universe.get(d, {})}
            yield cfg, s, f, ctx, ranks, crash.reindex(f.t).fillna(False).to_numpy(), (funding or {}).get(s)

    trades: list = []
    if workers > 1:
        with ProcessPoolExecutor(workers) as pool:
            for n, part in enumerate(pool.map(symbol_trades, jobs()), 1):
                trades += part
                if n % 25 == 0:
                    log.info("%d / %d token", n, len(frames))
    else:
        for job in jobs():
            trades += symbol_trades(job)
    return pd.DataFrame(trades, columns=["symbol", "setup", "p", "group", "t", "exit_t", "r", "q"])


# ------------------------------------------------------------------ istatistik
def per_trade_sharpe(r: np.ndarray) -> float:
    return float(r.mean() / r.std(ddof=1)) if len(r) > 1 and r.std(ddof=1) > 0 else 0.0


def monte_carlo_drawdown(r: np.ndarray, risk: float, runs: int = 1000, seed: int = 7) -> float:
    """İşlem sırası karıştırılınca en kötü %5'lik dilimdeki en büyük düşüş (0..1)."""
    rng = np.random.default_rng(seed)
    worst = []
    for _ in range(runs):
        equity = np.cumprod(1 + risk * rng.permutation(r))
        peak = np.maximum.accumulate(np.maximum(equity, 1.0))
        worst.append(float((1 - equity / peak).max()))
    return float(np.percentile(worst, 95))


def judge(test: pd.DataFrame, sr_std: float, risk: float) -> tuple[bool, dict, list[str]]:
    """Geçme şartlarının hepsi (bölüm 7.5). Eşikler sabittir."""
    r = test.r.to_numpy(float)
    n, tokens = len(r), int(test.symbol.nunique())
    if n < 2:
        return False, {"islem": n, "token": tokens}, ["işlem yok"]
    wins, losses = r[r > 0], r[r <= 0]
    total = float(r.sum())
    sr = per_trade_sharpe(r)
    m = {
        "islem": n, "token": tokens, "beklenen_r": round(float(r.mean()), 4),
        "kar_faktoru": round(float(wins.sum() / -losses.sum()), 3) if losses.sum() < 0 else 99.0,
        "t": round(float(qm.sharpe_t_stat(sr, n)), 2),
        "duzeltilmis_sharpe": round(sr - qm.research.expected_max_sharpe(N_TRIALS, sr_std), 4),
        "tek_token_payi": round(float(test.groupby("symbol").r.sum().max() / total), 3) if total > 0 else None,
        "mc_dusus": round(monte_carlo_drawdown(r, risk), 3),
    }
    fails = [name for name, bad in (
        ("200'den az işlem", n < 200), ("20'den az token", tokens < 20),
        ("beklenen getiri sıfır ya da eksi", m["beklenen_r"] <= 0), ("kâr faktörü < 1,2", m["kar_faktoru"] < 1.2),
        ("t-istatistiği < 2", m["t"] < 2), ("şans düzeltmesi sonrası Sharpe <= 0", m["duzeltilmis_sharpe"] <= 0),
        ("tek token kârın %25'inden fazlası", m["tek_token_payi"] is not None and m["tek_token_payi"] > 0.25),
        ("Monte Carlo düşüşü > %20", m["mc_dusus"] > 0.20),
    ) if bad]
    return not fails, m, fails


def best_params(train: pd.DataFrame) -> int:
    stats = train.groupby("p").r.agg(["mean", "size"])
    stats = stats[stats["size"] >= 30]
    return int(stats["mean"].idxmax()) if len(stats) else 0


def walk_forward(trades: pd.DataFrame, start: int, end: int) -> pd.DataFrame:
    """Parametre yalnızca eğitimde seçilir; test başlamadan kapanmamış işlem eğitime girmez."""
    parts, test_start = [], start + TRAIN
    while test_start + TEST <= end:
        train = trades[(trades.t >= test_start - TRAIN) & (trades.exit_t < test_start)]
        p = best_params(train)
        parts.append(trades[(trades.p == p) & (trades.t >= test_start) & (trades.t < test_start + TEST)])
        test_start += TEST
    return pd.concat(parts) if parts else trades.iloc[:0]


def evaluate_all(cfg: Config, trades: pd.DataFrame, start: int, end: int) -> dict:
    """{(kurulum, grup): rapor}. ``end`` sonrası son 6 ay kilitli kasadır."""
    vault_start = end - VAULT
    enough = vault_start - start >= MIN_WALK
    dev = trades[trades.exit_t < vault_start]
    spread = [per_trade_sharpe(g.r.to_numpy()) for _, g in dev.groupby(["setup", "group", "p"]) if len(g) >= 30]
    out = {}
    for setup in SETUPS:
        for group in (0, 1, 2):
            mine = trades[(trades.setup == setup) & (trades.group == group)]
            tests = walk_forward(mine[mine.exit_t < vault_start], start, vault_start)
            sr_std = float(np.std(spread, ddof=1)) if len(spread) > 1 else 1 / max(1, len(tests)) ** 0.5
            risk = cfg.risk_pct / (2 if group == 2 else 1)
            passed, metrics, fails = judge(tests, sr_std, risk)
            if not enough:
                passed, fails = False, ["2 yıllık walk-forward için veri yetmiyor", *fails]
            p = best_params(mine[(mine.t >= vault_start - TRAIN) & (mine.exit_t < vault_start)])
            vault = mine[(mine.p == p) & (mine.t >= vault_start)]
            body = {"params": PARAM_SETS[p], "olcum": metrics, "neden": fails,
                    "kasa": {"islem": len(vault), "beklenen_r": round(float(vault.r.mean()), 4) if len(vault) else None,
                             "toplam_r": round(float(vault.r.sum()), 2)}}
            if passed:
                wins, losses = tests.r[tests.r > 0], tests.r[tests.r <= 0]
                body |= {"expected_r": metrics["beklenen_r"], "win_rate": round(len(wins) / len(tests), 4),
                         "payoff": round(float(wins.mean() / -losses.mean()), 4) if len(losses) else 3.0,
                         "buckets": calibration(cfg, tests, metrics["beklenen_r"], group)}
            out[(setup, group)] = {"passed": passed, **body}
    return out


def calibration(cfg: Config, tests: pd.DataFrame, expected_r: float, group: int) -> list[dict]:
    """5 puan kovası ve her kovanın gerçek kazanma oranı."""
    ordered = tests.sort_values("q")
    return [{"max_score": float(expected_r * part.q.max() * cfg.liquidity_coef[group]),
             "win_rate": round(float((part.r > 0).mean()), 4)}
            for i in np.array_split(np.arange(len(ordered)), 5) if len(part := ordered.iloc[i])]


# ------------------------------------------------------------------ geleceği görme testi
def lookahead_problems(frame: pd.DataFrame, points: int = 20, seed: int = 1) -> list[str]:
    """Veri t anında kesilince özellikler aynı mı? Farklı başlangıç uzunluklarında aynı mı?"""
    full = features.build(frame)
    cols = [c for c in full.columns if c != "regime"]
    rng = np.random.default_rng(seed)
    problems = []
    for t in rng.integers(min(1600, len(frame) - 1), len(frame), points):
        t = int(t)
        cut = features.build(frame.iloc[: t + 1]).iloc[-1]
        short = features.build(frame.iloc[max(0, t - 1499): t + 1]).iloc[-1]
        for c in cols:
            a = float(full[c].iloc[t])
            for label, b, tol in (("kesik", float(cut[c]), 1e-9), ("uzunluk", float(short[c]), 1e-4)):
                if not (np.isnan(a) and np.isnan(b)) and not np.isclose(a, b, rtol=tol, atol=tol):
                    problems.append(f"{label}:{c}@{t}")
        if full.regime.iloc[t] != cut.regime:
            problems.append(f"kesik:regime@{t}")
    return problems


# ------------------------------------------------------------------ çalıştırma
def report(results: dict, meta: dict) -> str:
    lines = ["# Doğrulama raporu", "", f"Kural sürümü: {RULE_VERSION} · token: {meta['token']} · "
             f"dönem: {meta['donem']} · denenen kombinasyon: {N_TRIALS}",
             f"Geleceği görme testi: {'GEÇTİ' if not meta['lookahead'] else 'KALDI ' + str(meta['lookahead'][:5])}",
             "Veri: Binance USDT-M vadeli arşivi (kaldırılan kontratlar dahil). Maliyet: ücret, kayma ve gerçek fonlama.",
             "Hayatta kalma yanlılığı riski: arşivde hiç bulunmayan kontratlar testte yok.", "",
             "| Kurulum | Grup | Sonuç | İşlem | Token | Beklenen R | Kâr f. | t | Düz. Sharpe | MC düşüş | Kasa işlem / R | Neden |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    names = ("ilk 20", "21-50", "51-100")
    for (setup, group), b in results.items():
        m, k = b["olcum"], b["kasa"]
        lines.append(f"| {setup} | {names[group]} | {'GEÇTİ' if b['passed'] else 'kaldı'} | {m.get('islem')} | "
                     f"{m.get('token')} | {m.get('beklenen_r', '-')} | {m.get('kar_faktoru', '-')} | {m.get('t', '-')} | "
                     f"{m.get('duzeltilmis_sharpe', '-')} | {m.get('mc_dusus', '-')} | "
                     f"{k['islem']} / {k['beklenen_r']} | {'; '.join(b['neden']) or '-'} |")
    passed = sum(b["passed"] for b in results.values())
    lines += ["", f"**{passed} / {len(results)} kurulum-grup geçti.**"]
    if not passed:
        lines.append("Hiçbiri geçmedi: uygulama \"net sinyal yok\" demeye devam eder.")
    return "\n".join(lines) + "\n"


def run(cfg: Config, workers: int) -> str:
    files = sorted((cfg.var_dir / "history").glob("*.parquet"))
    frames = {f"{p.stem}/USDT": pd.read_parquet(p) for p in files}
    # Kaldırılan kontratlar arşivde hacimsiz düz mumlarla sürer; bunlar işlem değildir.
    frames = {s: f[f.v > 0].reset_index(drop=True) for s, f in frames.items()}
    frames = {s: f for s, f in frames.items() if len(f) >= 1000}
    if "BTC/USDT" not in frames:
        raise SystemExit("Geçmiş veri yok. Önce: make history")
    start = int(min(f.t.iloc[0] for f in frames.values()))
    end = int(frames["BTC/USDT"].t.iloc[-1]) + HOUR
    start = max(start, int(frames["BTC/USDT"].t.iloc[0]))

    problems = []
    for s in list(frames)[:: max(1, len(frames) // 10)]:
        problems += lookahead_problems(frames[s], 5)
    funding = {}
    for p in (cfg.var_dir / "funding").glob("*.parquet"):
        fr = pd.read_parquet(p)
        funding[f"{p.stem}/USDT"] = (fr.t.to_numpy(), np.r_[0.0, np.cumsum(fr.rate.to_numpy())])
    trades = build_trades(cfg, frames, workers, funding)
    results = evaluate_all(cfg, trades, start, end)
    if problems:
        for b in results.values():
            b["passed"] = False
            b["neden"].insert(0, "geleceği görme testi başarısız")

    # Kilitli kasa her kural sürümü için yalnızca bir kez açılır; sonraki çalıştırmalar ilk sonucu gösterir.
    vault_path = cfg.var_dir / f"kasa_{RULE_VERSION}.json"
    if vault_path.exists():
        saved = json.loads(vault_path.read_text())
        for key, b in results.items():
            b["kasa"] = saved.get(f"{key[0]}|{key[1]}", b["kasa"])
    else:
        vault_path.write_text(json.dumps({f"{k[0]}|{k[1]}": b["kasa"] for k, b in results.items()}, indent=1))

    db = connect(cfg.db_path)
    ledger = Ledger(db)
    store = Store(db, ledger.lock)
    for (setup, group), b in results.items():
        store.set_validation(setup, group, RULE_VERSION, b["passed"], b)
    day = lambda ms: pd.to_datetime(ms, unit="ms").strftime("%Y-%m-%d")
    text = report(results, {"token": len(frames), "donem": f"{day(start)} → {day(end)}", "lookahead": problems})
    ledger.append(end, "dogrulama", {"gecen": [f"{k[0]}|{k[1]}" for k, b in results.items() if b["passed"]],
                                     "kural": RULE_VERSION, "islem": int(len(trades))})
    (cfg.var_dir / "rapor.md").write_text(text)
    return text


def main():
    import os

    p = argparse.ArgumentParser()
    p.add_argument("--isci", type=int, default=os.cpu_count() or 1)
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(run(Config(), args.isci))


if __name__ == "__main__":
    main()
