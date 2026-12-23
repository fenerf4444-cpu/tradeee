"""Sanal (paper) yürütme. Durum tamamen kayıt defterindeki olaylardan kurulur.

Bu modül hiçbir borsaya bağlanmaz ve emir göndermez.
"""
from __future__ import annotations

from .config import Config
from .ledger import Ledger


def side(direction: str) -> int:
    return 1 if direction == "AL" else -1


class PaperBook:
    def __init__(self, cfg: Config, ledger: Ledger):
        self.cfg, self.ledger = cfg, ledger
        self.trades: dict[str, dict] = {}   # id -> işlem (bekliyor | acik | kapali | iptal)
        self.by_proposal: dict[str, str] = {}
        for _, _, kind, body in ledger.entries("islem", "dolum", "kapanis", "iptal", "hedef", "fonlama"):
            self._apply(kind, body)

    # -- olaylar ---------------------------------------------------------
    def _apply(self, kind: str, b: dict):
        if kind == "islem":
            self.trades[b["id"]] = dict(b)
            self.by_proposal[b["proposal_id"]] = b["id"]
        elif kind == "dolum":
            self.trades[b["id"]].update(status="acik", entry=b["price"], opened_at=b["at"],
                                        entry_fee=b["fee"], checked_until=b["at"], funding=0.0, funded_until=b["at"])
        elif kind == "kapanis":
            self.trades[b["id"]].update(status="kapali", exit=b["price"], closed_at=b["at"],
                                        pnl=b["pnl"], exit_reason=b["reason"])
        elif kind == "iptal":
            self.trades[b["id"]].update(status="iptal", closed_at=b["at"])
        elif kind == "fonlama":
            t = self.trades[b["id"]]
            t["funding"] += b["amount"]
            t["funded_until"] = b["at"]
        elif kind == "hedef":
            self.trades[b["id"]]["take_profit"] = b["take_profit"]
            self.by_proposal[b["proposal_id"]] = b["id"]

    def _emit(self, at: int, kind: str, body: dict):
        self.ledger.append(at, kind, body)
        self._apply(kind, body)

    # -- sorgular ----------------------------------------------------------
    def active(self) -> list[dict]:
        return [t for t in self.trades.values() if t["status"] in ("acik", "bekliyor")]

    def closed(self) -> list[dict]:
        return [t for t in self.trades.values() if t["status"] == "kapali"]

    def equity(self) -> float:
        return self.cfg.start_equity + sum(t["pnl"] for t in self.closed())

    def unrealized(self, t: dict, price: float) -> float:
        if t["status"] != "acik":
            return 0.0
        slip = self.cfg.slippage[t["group"]]
        out = price * (1 - side(t["direction"]) * slip)
        return side(t["direction"]) * (out - t["entry"]) * t["qty"] - t["entry_fee"] \
            - out * t["qty"] * self.cfg.fee - t["funding"]

    # -- eylemler ----------------------------------------------------------
    def open(self, at: int, proposal: dict, bid: float, ask: float) -> dict:
        if proposal["id"] in self.by_proposal:
            return self.trades[self.by_proposal[proposal["id"]]]
        d, s = proposal["direction"], side(proposal["direction"])
        if not proposal.get("stop") or s * (proposal["entry"] - proposal["stop"]) <= 0:
            raise ValueError("stopsuz işlem açılamaz")
        if proposal["qty"] <= 0:
            raise ValueError("miktar sıfır")
        tid = f"i-{len(self.trades) + 1}"
        limit = proposal["order_type"] == "limit"
        trade = {k: proposal[k] for k in ("symbol", "direction", "setup_type", "stop", "take_profit",
                                          "qty", "group", "beta", "order_type", "entry")}
        trade.update(id=tid, proposal_id=proposal["id"], status="bekliyor", created_at=at,
                     expires_at=at + self.cfg.limit_ttl_bars * 3_600_000 if limit else None,
                     checked_until=at)
        self._emit(at, "islem", trade)
        if not limit:
            fill = (ask if s > 0 else bid) * (1 + s * self.cfg.slippage[trade["group"]])
            self._fill(at, tid, fill)
        return self.trades[tid]

    def set_target(self, at: int, trade_id: str, take_profit: float, proposal_id: str) -> dict:
        self._emit(at, "hedef", {"id": trade_id, "take_profit": take_profit, "proposal_id": proposal_id})
        return self.trades[trade_id]

    def _fill(self, at: int, tid: str, fill: float):
        t = self.trades[tid]
        self._emit(at, "dolum", {"id": tid, "price": fill, "at": at, "fee": fill * t["qty"] * self.cfg.fee})

    def _close(self, at: int, t: dict, price: float, reason: str, slip: bool = True):
        s = side(t["direction"])
        out = price * (1 - s * self.cfg.slippage[t["group"]]) if slip else price
        pnl = s * (out - t["entry"]) * t["qty"] - t["entry_fee"] - out * t["qty"] * self.cfg.fee - t["funding"]
        self._emit(at, "kapanis", {"id": t["id"], "price": out, "at": at, "pnl": pnl, "reason": reason})

    def close(self, at: int, trade_id: str, bid: float, ask: float) -> dict:
        t = self.trades.get(trade_id)
        if t is None:
            raise KeyError(trade_id)
        if t["status"] == "bekliyor":
            self._emit(at, "iptal", {"id": trade_id, "at": at, "reason": "kullanici"})
        elif t["status"] == "acik":
            self._close(at, t, bid if t["direction"] == "AL" else ask, "kullanici")
        return t

    def on_funding(self, symbol: str, rates: list, price: float):
        """Vadeli fonlama: oran pozitifse AL tarafı öder, SAT tarafı alır."""
        for t in [x for x in self.active() if x["symbol"] == symbol and x["status"] == "acik"]:
            for at, rate in rates:
                if at > t["funded_until"]:
                    self._emit(at, "fonlama", {"id": t["id"], "at": at, "rate": rate,
                                               "amount": side(t["direction"]) * rate * price * t["qty"]})

    def on_price(self, at: int, symbol: str, o: float, h: float, l: float):
        """Bir mum ya da anlık fiyat (o=h=l) için dolum, stop ve hedef kontrolü.

        Stop ve hedef aynı mumdaysa önce stop sayılır; boşluklu açılışta stop açılış fiyatından dolar.
        """
        for t in [x for x in self.active() if x["symbol"] == symbol]:
            s = side(t["direction"])
            worst, best = (l, h) if s > 0 else (h, l)
            if t["status"] == "bekliyor":
                if at > t["expires_at"]:
                    self._emit(at, "iptal", {"id": t["id"], "at": at, "reason": "sure"})
                elif s * (worst - t["entry"]) <= 0:
                    fill = o if s * (o - t["entry"]) < 0 else t["entry"]
                    self._fill(at, t["id"], fill)
                    if s * (worst - t["stop"]) <= 0:
                        self._close(at, self.trades[t["id"]], t["stop"], "stop")
                continue
            if s * (worst - t["stop"]) <= 0:
                gap = s * (o - t["stop"]) < 0
                self._close(at, t, o if gap else t["stop"], "stop")
            elif s * (best - t["take_profit"]) >= 0:
                self._close(at, t, o if s * (o - t["take_profit"]) > 0 else t["take_profit"], "hedef", slip=False)
