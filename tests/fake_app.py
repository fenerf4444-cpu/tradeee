"""YALNIZCA TESTLER: sentetik veriyle motor, hazır "geçti" kayıtları ve test kancaları."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import uvicorn                                              # noqa: E402

from sinyal.api import create_app, refresh_prices            # noqa: E402
from sinyal.config import Config                             # noqa: E402
from sinyal.engine import Engine                             # noqa: E402
from sinyal.signals import PARAM_SETS, RULE_VERSION, SETUPS  # noqa: E402
from fake_source import MockSource                           # noqa: E402


def seed(store):
    body = {"params": PARAM_SETS[0], "expected_r": 0.15, "win_rate": 0.5, "payoff": 1.8,
            "buckets": [{"max_score": 0.08, "win_rate": 0.44}, {"max_score": 9.0, "win_rate": 0.5}]}
    for setup in SETUPS:
        for group in (0, 1, 2):
            store.set_validation(setup, group, RULE_VERSION, True, body)


def fake_engine(cfg, **kw) -> Engine:
    cfg.min_history_days = 30      # sentetik veri yaklaşık 66 günlük
    source = MockSource(**kw)
    engine = Engine(cfg, source, source)
    seed(engine.store)
    return engine


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--var", type=Path, required=True)
    args = p.parse_args()
    cfg = Config(var_dir=args.var)
    engine = fake_engine(cfg)
    app = create_app(cfg, engine)

    @app.post("/test/{action}")
    async def hook(action: str, body: dict):
        if action == "ilerlet":
            engine.primary.offset += int(body["dakika"]) * 60_000
            return {}
        if action == "fiyat":
            engine.primary.price_override[body["sembol"]] = float(body["fiyat"])
            await engine.tick()
            await refresh_prices(engine)
        elif action == "senaryo":
            engine.store.db.execute("UPDATE validation_status SET passed=?", (int(body["ad"] != "bos"),))
            await engine.scan()
        engine.notify("tarama")
        return {}

    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
