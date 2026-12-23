"""Göstergeler, risk, paper motoru, kayıt defteri, motor ve doğrulama kapısı."""
import sqlite3

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings, strategies as st

from sinyal import agents, features, gate, indicators as ind, risk, signals, text_tr
from sinyal.config import Config, DAY, HOUR
from sinyal.engine import Blocked, Engine, shadow_outcome
from fake_source import MockSource
from conftest import NOW, run, walk


def bars(rows):
    return pd.DataFrame(rows, columns=["t", "o", "h", "l", "c", "v"])


# -- göstergeler: elle hesaplanmış referanslar -----------------------------
def test_ema_hand():
    assert ind.ema(pd.Series([1.0, 2, 3]), 3).tolist() == [1, 1.5, 2.25]


def test_wilder_and_atr_hand():
    assert ind.wilder(pd.Series([2.0, 4, 6, 8]), 2).tolist()[1:] == [3, 4.5, 6.25]
    df = bars([[0, 10, 11, 9, 10, 1], [1, 10, 13, 10, 12, 1], [2, 12, 12, 8, 9, 1]])
    assert ind.true_range(df).tolist() == [2, 3, 4]
    assert ind.atr(df, 2).tolist()[1:] == [2.5, 3.25]


def test_rsi_bollinger_donchian_zscore_hand():
    c = pd.Series([1.0, 2, 1, 2])
    assert ind.rsi(c, 2).iloc[2] == pytest.approx(50)      # ilk fark tanımsız: [+1, -1]
    lo, mid, hi = ind.bollinger(pd.Series([1.0, 3.0]), 2, 2)
    assert (lo.iloc[1], mid.iloc[1], hi.iloc[1]) == (0, 2, 4)
    df = bars([[0, 1, 5, 1, 2, 1], [1, 1, 7, 2, 3, 1], [2, 1, 9, 3, 4, 1]])
    lo, hi = ind.donchian(df, 2)
    assert (lo.iloc[2], hi.iloc[2]) == (1, 7)
    assert ind.zscore(pd.Series([1.0, 3, 6]), 2).iloc[2] == pytest.approx((6 - 2) / 2 ** 0.5)


def test_adx_of_straight_line_is_100():
    df = bars([[i, i, i + 1.5, i + 0.5, i + 1, 1] for i in range(1, 60)])
    assert ind.adx(df).iloc[-1] == pytest.approx(100)


def test_pivot_is_known_only_after_confirmation():
    low = [10, 9, 8, 7, 6, 5, 6, 7, 8, 9, 10, 11]
    df = bars([[i, x, x + 1, x, x + 0.5, 1] for i, x in enumerate(low)])
    sup, _ = ind.pivot_levels(df, k=5)
    assert np.isnan(sup.iloc[9]) and sup.iloc[10] == 5


def test_no_lookahead_and_no_recursive_drift():
    assert gate.lookahead_problems(walk(2600, seed=3), points=8) == []


def test_cross_section_uses_only_past():
    frames = {s: walk(1200, seed=i) for i, s in enumerate(["BTC/USDT", "A/USDT", "B/USDT"])}
    full = features.cross_section(features.returns_panel(frames))
    cut = features.cross_section(features.returns_panel({s: f.iloc[:900] for s, f in frames.items()}))
    t = int(frames["A/USDT"].t.iloc[899])
    assert features.context_at(full, "A/USDT", t) == features.context_at(cut, "A/USDT", t)


# -- risk -------------------------------------------------------------------
@settings(max_examples=200, deadline=None)
@given(st.floats(100, 1e6), st.floats(0, 1), st.floats(0.01, 10), st.floats(1e-4, 1e5), st.floats(0.001, 0.5),
       st.integers(0, 2))
def test_loss_at_stop_never_exceeds_limit(equity, win, payoff, entry, dist, group):
    cfg = Config(var_dir=None)
    cfg.risk_pct = 0.5  # ayar büyütülse bile %2 aşılamaz
    frac = risk.risk_fraction(cfg, win, payoff, group)
    assert 0 <= frac <= 0.02
    stop = entry * (1 - dist)
    qty = risk.quantity(cfg, equity, frac, entry, stop, 0)
    assert qty * (entry - stop + cfg.fee * (entry + stop)) <= equity * 0.02 * (1 + 1e-6)


def trade(symbol, direction="AL", qty=1.0, entry=100.0, stop=90.0, beta=1.0):
    return {"symbol": symbol, "direction": direction, "qty": qty, "entry": entry, "stop": stop, "beta": beta}


def block(open_trades, **kw):
    args = dict(equity=10_000, open_trades=open_trades, direction="AL", symbol="X", new_risk=100, beta=1.0, corr={})
    return risk.block_reason(Config(var_dir=None), **(args | kw))


def test_portfolio_limits():
    assert block([]) is None
    assert "en fazla 3" in block([trade("A"), trade("B"), trade("C")])
    assert "Toplam risk" in block([trade("A", qty=25)])
    assert "Benzer" in block([trade("A")], corr={"A": 0.8})
    assert block([trade("A")], corr={"A": 0.8}, direction="SAT") is None
    assert "tek yönüne" in block([trade("A", qty=10, beta=2.0)], new_risk=150)


def test_halt_after_daily_loss_and_streak():
    cfg = Config(var_dir=None)
    now = 10 * DAY + 5 * HOUR
    lose = lambda pnl, at: {"pnl": pnl, "closed_at": at}
    assert "Bugünkü" in risk.halt_reason(cfg, now=now, equity=9_700, closed=[lose(-300, now - HOUR)])
    three = [lose(-10, now - k * HOUR) for k in (3, 2, 1)]
    assert "Art arda" in risk.halt_reason(cfg, now=now, equity=9_970, closed=three)
    assert risk.halt_reason(cfg, now=now + DAY, equity=9_970, closed=three) is None


# -- paper ve kayıt -----------------------------------------------------------
def proposal(**kw):
    return {"id": "p1", "symbol": "ETH/USDT", "direction": "AL", "setup_type": "kirilim", "entry": 100.0,
            "stop": 95.0, "take_profit": 110.0, "qty": 2.0, "group": 0, "beta": 1.0, "order_type": "market"} | kw


def test_paper_fill_fees_gap_and_restart(engine, cfg):
    book = engine.book
    t = book.open(NOW, proposal(), 99.9, 100.1)
    assert t["entry"] == pytest.approx(100.1 * 1.0005) and t["status"] == "acik"
    book.on_price(NOW + 1, "ETH/USDT", 90, 91, 89)      # boşluklu açılış: stop açılış fiyatından
    assert t["status"] == "kapali" and t["exit"] == pytest.approx(90 * 0.9995)
    fees = (t["entry"] + t["exit"]) * 2 * cfg.fee
    assert t["pnl"] == pytest.approx((t["exit"] - t["entry"]) * 2 - fees)
    again = Engine(cfg, engine.primary, engine.secondary)
    assert again.book.trades == book.trades and again.book.equity() == book.equity()


def test_stop_wins_when_both_hit(engine):
    t = engine.book.open(NOW, proposal(), 99.9, 100.1)
    engine.book.on_price(NOW + 1, "ETH/USDT", 100, 111, 94)
    assert t["exit_reason"] == "stop"


def test_limit_order_fills_at_limit_and_expires(engine):
    t = engine.book.open(NOW, proposal(order_type="limit", entry=98.0), 99.9, 100.1)
    assert t["status"] == "bekliyor"
    engine.book.on_price(NOW + 1, "ETH/USDT", 100, 101, 99)
    assert t["status"] == "bekliyor"
    engine.book.on_price(NOW + 2, "ETH/USDT", 99, 99, 97)
    assert t["status"] == "acik" and t["entry"] == 98.0
    u = engine.book.open(NOW, proposal(id="p2", order_type="limit", entry=50.0, stop=45.0), 99.9, 100.1)
    engine.book.on_price(NOW + 25 * HOUR, "ETH/USDT", 100, 101, 99)
    assert u["status"] == "iptal"


@pytest.mark.parametrize("stop", [0, None, 101.0])
def test_no_trade_without_valid_stop(engine, stop):
    with pytest.raises(ValueError):
        engine.book.open(NOW, proposal(stop=stop), 99.9, 100.1)


def test_ledger_is_append_only_and_chained(engine):
    assert engine.ledger.verify()
    for sql in ("UPDATE ledger SET body='{}'", "DELETE FROM ledger"):
        with pytest.raises(sqlite3.DatabaseError):
            engine.ledger.db.execute(sql)


# -- motor --------------------------------------------------------------------
def test_scan_produces_cards_with_short_turkish_reason(engine):
    cards = [engine.proposals[c] for c in engine.cards]
    assert {c["sembol"] for c in cards} == {"ETH/USDT", "SOL/USDT", "AVAX/USDT"}
    for c in cards:
        assert c["gerekce"].count(".") <= 2 and c["stop"] and c["risk_orani"] <= 0.02
        assert not any(w in c["gerekce"] for w in ("RSI", "ATR", "Sharpe", "beta"))


def test_unvalidated_setup_is_never_shown(engine):
    engine.store.db.execute("UPDATE validation_status SET passed=0")
    run(engine.scan())
    assert engine.cards == []
    for kind in ("AL", "SAT", "DIP", "TEP"):
        assert run(engine.propose("SOL/USDT", kind))["oneri_yok"]


def test_open_is_idempotent(engine):
    cid = engine.cards[0]
    a = run(engine.open_trade(cid))
    b = run(engine.open_trade(cid))
    assert a["id"] == b["id"] and len(engine.book.trades) == 1


def test_loss_streak_stops_opening(engine):
    for i in range(3):
        engine.book.open(NOW, proposal(id=f"x{i}", qty=0.1), 99.9, 100.1)
        engine.book.on_price(NOW + i + 1, "ETH/USDT", 90, 90, 90)
    with pytest.raises(Blocked, match="3 zarar"):
        run(engine.open_trade(engine.cards[0]))


def test_replay_reproduces_candidate(engine):
    """Kayıttaki veri aralığı ve özetle aynı aday ve puan yeniden üretilir."""
    from sinyal.replay import replay
    records = [(i, b) for i, _, _, b in engine.ledger.entries("oneri") if "aday" in b]
    assert records
    for entry_id, _ in records:
        out = replay(engine.cfg, engine.ledger, engine.store, entry_id, engine.primary.name)
        assert out["ayni"], out


def test_shadow_outcome():
    cfg = Config(var_dir=None)
    b = {"direction": "AL", "entry": 100, "stop": 95, "take_profit": 110, "group": 0, "order_type": "market"}
    assert shadow_outcome(cfg, b, [[0, 100, 111, 99, 110, 1]])["sonuc"] == "hedef"
    assert shadow_outcome(cfg, b, [[0, 100, 111, 94, 100, 1]])["sonuc"] == "stop"
    assert shadow_outcome(cfg, b, [[0, 100, 101, 99, 100, 1]]) is None


# -- ajanlar ------------------------------------------------------------------
def cand():
    return signals.Candidate("A/USDT", "AL", "kirilim", 1, 0.9, 1.3, 2, 0.5, "k1", {"rsi": 50})


def test_agents_cannot_raise_confidence_and_veto_wins():
    async def cheer(c, ctx):
        return {"verdict": "destek", "confidence_delta": 0.5}

    async def veto(c, ctx):
        return {"verdict": "veto", "confidence_delta": -0.3}

    out = run(agents.review(cand(), {}, agents=(("c", cheer),)))
    assert out["confidence"] == 1.0 and out["outputs"]["c"] == {"atlandi": True}
    assert run(agents.review(cand(), {}, agents=(("v", veto),)))["veto"]


def test_agent_timeout_lowers_confidence():
    async def slow(c, ctx):
        import asyncio
        await asyncio.sleep(1)

    out = run(agents.review(cand(), {}, agents=(("s", slow),), timeout=0.01))
    assert out["timed_out"] and out["confidence"] == 0.8


# -- doğrulama kapısı ----------------------------------------------------------
def synthetic_trades(mean, n=1500, tokens=40, seed=0):
    rng = np.random.default_rng(seed)
    t = np.sort(rng.integers(0, 30 * gate.MONTH, n))
    r = np.where(rng.random(n) < (1 + mean) / 3, 2.0, -1.0)
    return pd.DataFrame({"symbol": [f"T{i % tokens}" for i in range(n)], "setup": "kirilim", "p": 0, "group": 0,
                         "t": t, "exit_t": t + HOUR, "r": r, "q": rng.random(n)})


def test_gate_passes_real_edge_and_rejects_luck():
    assert gate.judge(synthetic_trades(0.4), 0.05, 0.01)[0]
    passed, _, why = gate.judge(synthetic_trades(0.0), 0.05, 0.01)
    assert not passed and why
    assert "200'den az işlem" in gate.judge(synthetic_trades(0.4, n=100), 0.05, 0.01)[2]
    one = synthetic_trades(0.4)
    one.loc[one.symbol == "T0", "r"] = 30.0
    assert "tek token kârın %25'inden fazlası" in gate.judge(one, 0.05, 0.01)[2]


def test_gate_needs_two_years_and_locks_vault():
    cfg = Config(var_dir=None)
    trades = synthetic_trades(0.4)
    short = gate.evaluate_all(cfg, trades, 0, 20 * gate.MONTH)[("kirilim", 0)]
    assert not short["passed"]
    full = gate.evaluate_all(cfg, trades, 0, 36 * gate.MONTH)[("kirilim", 0)]
    assert full["passed"] and len(full["buckets"]) == 5
    # Kasadaki (son 6 ay) işlemler geçme kararını değiştiremez.
    changed = trades.copy()
    changed.loc[changed.t >= 24 * gate.MONTH, "r"] = -1.0
    a = gate.evaluate_all(cfg, trades, 0, 30 * gate.MONTH)[("kirilim", 0)]
    b = gate.evaluate_all(cfg, changed, 0, 30 * gate.MONTH)[("kirilim", 0)]
    assert a["olcum"] == b["olcum"] and a["kasa"] != b["kasa"]


def test_point_in_time_universe_ignores_future():
    frames = {s: walk(24 * 250, seed=i) for i, s in enumerate(["A", "B", "C"])}
    full = gate.point_in_time_universe(frames, size=2, exit_rank=2)
    cut = gate.point_in_time_universe({s: f.iloc[:24 * 220] for s, f in frames.items()}, size=2, exit_rank=2)
    assert all(full[d] == v for d, v in cut.items())


def test_full_gate_on_random_walk_passes_nothing(tmp_path):
    cfg = Config(var_dir=tmp_path)
    cfg.min_history_days = 30
    (tmp_path / "history").mkdir()
    for i, s in enumerate(["BTC", "AAA", "BBB", "CCC"]):
        walk(24 * 1100, seed=i).to_parquet(tmp_path / "history" / f"{s}.parquet", index=False)
    text = gate.run(cfg, workers=4)
    assert "0 / 15 kurulum-grup geçti" in text and "GEÇTİ" in text.split("Geleceği görme testi:")[1][:8]


def test_no_order_or_key_code():
    """Depoda emir gönderen çağrı ya da anahtar alanı yoktur."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    bad = re.compile(r"create_order|createOrder|create_\w*_order|apiKey|api_key|secret=|LIVE_TRADING|ANTHROPIC|withdraw")
    for path in [*root.glob("sinyal/*.py"), *root.glob("web/*.html")]:
        assert not bad.search(path.read_text()), path


def test_no_signal_message_names_next_scan_time():
    assert text_tr.no_signal(NOW).startswith("Şu an net bir fırsat görmüyorum. Bir sonraki tarama saat ")
