"""Yalnızca demo (sahte veri) için hazır "geçti" kayıtları. Gerçek veride asla kullanılmaz."""
from .signals import PARAM_SETS, RULE_VERSION, SETUPS
from .store import Store


def seed(store: Store):
    body = {"demo": True, "params": PARAM_SETS[0], "expected_r": 0.15, "win_rate": 0.5, "payoff": 1.8,
            "buckets": [{"max_score": 0.08, "win_rate": 0.44}, {"max_score": 9.0, "win_rate": 0.5}]}
    for setup in SETUPS:
        for group in (0, 1, 2):
            store.set_validation(setup, group, RULE_VERSION, True, body)
