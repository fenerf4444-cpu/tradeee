"""``python -m sinyal.replay <karar_id>``: kayıttaki girdilerden aynı aday ve puanı yeniden üretir."""
from __future__ import annotations

import sys

from . import features, signals
from .config import Config
from .ledger import Ledger, connect
from .store import Store, data_hash


def replay(cfg: Config, ledger: Ledger, store: Store, entry_id: int, source: str) -> dict:
    entry = ledger.get(entry_id)
    if entry is None or "aday" not in entry[2]:
        raise KeyError(entry_id)
    rec = entry[2]
    old = rec["aday"]
    df = store.candles(old["symbol"], "1h", source, limit=rec["bars"], until=rec["last_t"])
    if data_hash(df) != rec["data_hash"]:
        return {"ayni": False, "neden": "veri özeti uyuşmuyor"}
    row = signals.row_dict(features.build(df))
    snap = old["feature_snapshot"]
    group = rec["group"]
    found = signals.evaluate(old["symbol"], row, snap["ctx"], old["setup_type"], rec["params"], fee=cfg.fee,
                             slip=cfg.slippage[group], min_rr=cfg.min_rr, is_btc=old["symbol"] == "BTC/USDT",
                             btc_crash=rec.get("btc_crash", False))
    match = next((c for c in found if c.direction == old["direction"]), None)
    if match is None:
        return {"ayni": False, "neden": "aday üretilmedi"}
    score = rec["expected_r"] * match.quality * cfg.liquidity_coef[group]
    # Yenilenen öneride giriş güncel fiyattır; yapısal seviyeler aynı kalmalı.
    same = (match.stop == old["stop"] and match.take_profit == old["take_profit"]
            and abs(score - rec["puan_ham"]) < 1e-9 and ("-y" in rec["card"]["id"] or match.entry == old["entry"]))
    return {"ayni": same, "aday": match.as_dict() | {"feature_snapshot": None}, "puan": score}


def main():
    cfg = Config()
    db = connect(cfg.db_path)
    ledger = Ledger(db)
    print(replay(cfg, ledger, Store(db, ledger.lock), int(sys.argv[1]),
                 cfg.primary_exchange))


if __name__ == "__main__":
    main()
