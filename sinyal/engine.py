"""Tarama, öneri, paper işlem ve kayıt akışını birleştiren motor."""
from __future__ import annotations

import asyncio
import logging
import math
import time
from datetime import datetime, timezone

from . import agents, features, quality, risk, signals, text_tr, universe
from .config import Config, DAY, HOUR, M15, liquidity_group
from .ledger import Ledger, connect
from .loader import Loader
from .paper import PaperBook, side
from .signals import RULE_VERSION, Candidate
from .sources import SourceError
from .store import COLS, Store, data_hash

log = logging.getLogger("sinyal")

WATCHING = "izleniyor, şu an fırsat yok"
NO_DATA = "verisi yetersiz, değerlendirilmiyor"
RISK_LEVELS = ("Düşük", "Orta", "Yüksek")


class Stale(Exception):
    """Öneri yenilendi (HTTP 409)."""

    def __init__(self, card, message):
        super().__init__(message)
        self.card, self.message = card, message


class Blocked(Exception):
    pass


def clean(obj):
    """NaN/sonsuz değerleri kayıt ve JSON için None yap."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    if hasattr(obj, "item"):
        return clean(obj.item())
    return obj


class Engine:
    def __init__(self, cfg: Config, primary, secondary, third=None):
        self.cfg, self.primary, self.secondary = cfg, primary, secondary
        db = connect(cfg.db_path)
        self.ledger = Ledger(db)
        self.store = Store(db, self.ledger.lock)
        self.loader = Loader(cfg, self.store, primary, secondary, third)
        self.book = PaperBook(cfg, self.ledger)
        self.funding: dict[str, float] = {}
        self.lock = asyncio.Lock()
        self.listeners: set[asyncio.Queue] = set()
        self.frames: dict = {}
        self.info: dict[str, dict] = {}     # sembol -> durum, fiyat, yön, bağlam
        self.proposals: dict[str, dict] = {}
        self.cards: list[str] = []
        self.scan_at: int | None = None
        self.problem: str | None = None     # tarama durdu
        self.warning: str | None = None
        self.btc_dir = "Yatay"
        self.universe: dict | None = None
        self.stats: dict = {}
        self._corr = None
        for _, _, _, body in self.ledger.entries("oneri"):
            self.proposals[body["card"]["id"]] = body["card"]

    # ---------------------------------------------------------------- yardımcılar
    def now(self) -> int:
        return self.primary.now_ms()

    def next_scan(self, now: int | None = None) -> int:
        now = self.now() if now is None else now
        return (now // HOUR + 1) * HOUR + self.cfg.scan_offset_ms

    def notify(self, event: str):
        for q in list(self.listeners):
            q.put_nowait(event)

    # ---------------------------------------------------------------- evren
    async def ensure_universe(self, force: bool = False) -> dict:
        now = self.now()
        day = datetime.fromtimestamp((now - 5 * 60_000) / 1000, timezone.utc).strftime("%Y-%m-%d")
        latest = self.store.latest_universe()
        if latest and latest[0] == day and not force:
            self.universe = latest[1]
            return self.universe
        previous = latest[1]["members"] if latest else []
        for source in (self.primary, self.secondary):
            if hasattr(source, "refresh_markets"):   # yeni listelenen ve kaldırılan kontratlar
                await source.refresh_markets()
        open_symbols = {t["symbol"] for t in self.book.active()}
        body = await universe.select(self.cfg, self.primary, self.secondary, previous, open_symbols, now)
        self.store.save_universe(day, body)
        self.ledger.append(now, "evren", {"day": day, "members": body["members"],
                                          "excluded_count": len(body["excluded"])})
        self.universe = body
        return body

    # ---------------------------------------------------------------- tarama
    async def scan(self):
        async with self.lock:
            await self._scan()
        self.notify("tarama")

    def _halt(self, now: int, reason: str):
        self.problem, self.cards, self.scan_at = reason, [], now
        self.ledger.append(now, "tarama_durdu", {"neden": reason})

    async def _scan(self):
        started, now = time.monotonic(), self.now()
        requests = self.primary.requests + self.secondary.requests
        self.problem = self.warning = None
        try:
            server = await self.primary.server_time()
            state, skew = quality.clock_skew(self.now(), server)
            if state == "dur":
                return self._halt(now, f"saat farkı {skew / 1000:.0f} sn")
            if state == "uyar":
                self.warning = "Cihaz saati borsa saatinden kaymış."
            uni = await self.ensure_universe()
        except SourceError as e:
            return self._halt(now, str(e))
        members = uni["members"]
        try:
            self.funding = await self.primary.funding_rates()
        except SourceError:
            self.funding = {}
            self.warning = "Fonlama ücreti bilgisi alınamadı."
        tasks = {s: asyncio.create_task(self.loader.load(s, server)) for s in members}
        _, late = await asyncio.wait(tasks.values(), timeout=self.cfg.scan_deadline_s)
        for t in late:
            t.cancel()
        frames, failed = {}, {}
        for s, task in tasks.items():
            if task in late:
                failed[s] = "tarama süresine yetişmedi"
                continue
            df, why = task.result()
            if why:
                failed[s] = why
            else:
                frames[s] = df
        self.info = {s: {"state": NO_DATA, "reason": why} for s, why in failed.items()}
        self.stats = {"sure_sn": round(time.monotonic() - started, 1),
                      "istek": self.primary.requests + self.secondary.requests - requests,
                      "token": len(members), "atlanan": len(failed)}
        if "BTC/USDT" not in frames:
            return self._halt(now, f"BTC verisi: {failed.get('BTC/USDT', 'yok')}")
        if len(failed) > 0.10 * len(members):
            return self._halt(now, f"{len(members)} tokenin {len(failed)} tanesi veri kontrolünde kaldı")

        built = {s: features.build(df) for s, df in frames.items()}
        closes = features.returns_panel(built)
        cs = features.cross_section(closes)
        self._corr = closes.pct_change(fill_method=None).tail(720).corr(min_periods=240)
        self.frames = built
        self.stats["oneriye_kapali"] = len(uni.get("blocked", {}))
        btc = signals.row_dict(built["BTC/USDT"])
        btc_crash = bool(btc["crash4"])
        self.btc_dir = {1: "Yukarı", -1: "Aşağı"}.get(btc["dir4"], "Yatay")

        for s, f in built.items():
            row = signals.row_dict(f)
            ctx = features.context_at(cs, s, row["t"])
            rank = uni["ranks"].get(s, 100)
            self.info[s] = {"state": WATCHING, "price": row["c"], "row": row, "ctx": ctx, "rank": rank,
                            "group": liquidity_group(rank), "btc_crash": btc_crash, "funding": self.funding.get(s),
                            "direction": {1: "Yukarı", -1: "Aşağı"}.get(row["dir4"], "Yatay"),
                            "data_hash": data_hash(frames[s]), "last_t": int(frames[s].t.iloc[-1]),
                            "bars": len(frames[s])}
        await self._tick_locked()
        found = []
        for s in built:
            best = self._candidates(s)
            if best:
                found.append(best[0])
        found.sort(key=lambda x: (-x[1], self.info[x[0].symbol]["rank"]))
        self.scan_at = now
        cards = []
        for cand, score, val in found[: self.cfg.shortlist]:
            card = await self._make_card(cand, score, val)
            if card:
                cards.append(card)
        cards.sort(key=lambda c: (-c["skor"], self.info[c["sembol"]]["rank"]))
        self.cards = [c["id"] for c in cards[: self.cfg.max_cards]]
        for cid in self.cards:
            self._record_shown(self.proposals[cid])
        self.stats["sure_sn"] = round(time.monotonic() - started, 1)
        self.ledger.append(now, "tarama", {"evren": self.store.latest_universe()[0], "kartlar": self.cards,
                                           "stats": self.stats, "atlanan": failed})
        log.info("tarama bitti: %s", self.stats)

    def paused(self) -> set:
        """Canlı sonuçlar beklentinin istatistiksel olarak altındaysa kurulum duraklar (bölüm 7.8)."""
        results: dict = {}
        for _, _, _, b in self.ledger.entries("sonuc"):
            results.setdefault((b["setup_type"], b["group"]), []).append(b["r"])
        validation = self.store.validation(RULE_VERSION)
        out = set()
        for key, rs in results.items():
            if len(rs) < 30 or key not in validation:
                continue
            mean = sum(rs) / len(rs)
            sd = (sum((x - mean) ** 2 for x in rs) / (len(rs) - 1)) ** 0.5
            if mean < validation[key]["expected_r"] - 2 * sd / math.sqrt(len(rs)):
                out.add(key)
        return out

    def _candidates(self, symbol: str, setups=None, direction=None) -> list:
        """Yalnızca doğrulama kapısını geçmiş kurulumlar. (aday, puan, doğrulama), puana göre sıralı."""
        info = self.info.get(symbol)
        if not info or "row" not in info or symbol in (self.universe or {}).get("blocked", {}):
            return []
        validation, paused = self.store.validation(RULE_VERSION), self.paused()
        group, out = info["group"], []
        for setup in setups or signals.SETUPS:
            val = validation.get((setup, group))
            if val is None or (setup, group) in paused:
                continue
            for c in signals.evaluate(symbol, info["row"], info["ctx"], setup, val["params"],
                                      fee=self.cfg.fee, slip=self.cfg.slippage[group], min_rr=self.cfg.min_rr,
                                      is_btc=symbol == "BTC/USDT", btc_crash=info["btc_crash"]):
                if direction and c.direction != direction:
                    continue
                score = val["expected_r"] * c.quality * self.cfg.liquidity_coef[group]
                if score >= self.cfg.score_threshold:
                    out.append((c, score, val))
        out.sort(key=lambda x: -x[1])
        return out

    def _open_corr(self, symbol: str) -> dict:
        out = {}
        for t in self.book.active():
            try:
                v = float(self._corr.at[symbol, t["symbol"]])
            except (KeyError, AttributeError, TypeError):
                continue
            if math.isfinite(v):
                out[t["symbol"]] = v
        return out

    async def _timing_wait(self, cand: Candidate) -> bool:
        """15 dk: son iki saatte fiyat işlem yönünün tersine 1 ATR'den fazla gittiyse bekle."""
        if cand.order_type != "market":
            return False
        now = self.now()
        try:
            rows = quality.closed_only(await self.primary.ohlcv(cand.symbol, "15m", now - 12 * M15, 20), M15, now)
        except SourceError:
            return True
        if len(rows) < 8:
            return False
        move = rows[-1][4] - rows[-8][1]
        return side(cand.direction) * move < -cand.feature_snapshot["atr"]

    async def _make_card(self, cand: Candidate, score: float, val: dict, *, suffix: str = "",
                         kind: str = "tarama") -> dict | None:
        cfg, info = self.cfg, self.info[cand.symbol]
        verdict = await agents.review(cand, {"group": info["group"], "open_corr": self._open_corr(cand.symbol),
                                             "funding": info.get("funding"), "funding_warn": cfg.funding_warn})
        now = self.now()
        record = {"evren": self.universe and self.store.latest_universe()[0], "data_hash": info["data_hash"],
                  "last_t": info["last_t"], "bars": info["bars"], "kural": RULE_VERSION,
                  "aday": cand.as_dict(), "params": val["params"], "expected_r": val["expected_r"],
                  "puan_ham": score, "ajanlar": verdict, "tur": kind, "group": info["group"],
                  "btc_crash": info["btc_crash"]}
        if verdict["veto"]:
            self.ledger.append(now, "veto", clean(record))
            return None
        equity = self.book.equity()
        frac = risk.risk_fraction(cfg, val["win_rate"], val["payoff"], info["group"])
        qty = risk.quantity(cfg, equity, frac, cand.entry, cand.stop, self.universe["steps"].get(cand.symbol, 0))
        if qty <= 0:
            return None
        final = round(score * verdict["confidence"], 5)
        if final < cfg.score_threshold * 0.5:
            return None
        level = self._risk_level(val, score) + int(verdict["timed_out"])
        wait = await self._timing_wait(cand)
        note = verdict["note"]
        reason = text_tr.REASONS[(cand.setup_type, cand.direction)]
        if wait:
            note = "Kısa vadede ters hareket var, biraz beklemek daha iyi."
        card = {
            "id": f"o-{self.scan_at}-{cand.symbol.split('/')[0]}-{cand.setup_type}-{cand.direction}{suffix}",
            "sembol": cand.symbol, "yon": "BEKLE" if wait else cand.direction, "islem_yonu": cand.direction,
            "tur": kind, "emir_turu": cand.order_type, "giris": cand.entry, "stop": cand.stop,
            "hedef": cand.take_profit, "rr": cand.rr, "risk": RISK_LEVELS[min(level, 2)],
            "miktar": qty, "tutar": round(qty * cand.entry, 2), "gerekce": f"{reason} {note}".strip(),
            "hazirlanma": now, "gecerli_bitis": min(now + HOUR, self.next_scan(now)), "skor": final,
            "setup_type": cand.setup_type, "group": info["group"], "beta": info["ctx"].get("beta"),
            "risk_orani": frac,
        }
        self.proposals[card["id"]] = card
        record |= {"card": card, "puan": final}
        self.ledger.append(now, "oneri", clean(record))
        return card

    @staticmethod
    def _risk_level(val: dict, score: float) -> int:
        """Risk seviyesi test pencerelerindeki puan kovalarının gerçek kazanma oranından gelir."""
        rate = val["win_rate"]
        for bucket in val.get("buckets", []):
            if score <= bucket["max_score"]:
                rate = bucket["win_rate"]
                break
        else:
            if val.get("buckets"):
                rate = val["buckets"][-1]["win_rate"]
        return 0 if rate >= 0.55 else 1 if rate >= 0.45 else 2

    def block(self, card: dict) -> str | None:
        if card["tur"] == "kar_al":
            return None
        if card["yon"] == "BEKLE":
            return "Şimdilik beklemek daha iyi."
        halted = risk.halt_reason(self.cfg, now=self.now(), equity=self.book.equity(), closed=self.book.closed())
        if halted:
            return halted
        new = {"direction": card["islem_yonu"], "entry": card["giris"], "stop": card["stop"], "qty": card["miktar"]}
        return risk.block_reason(self.cfg, equity=self.book.equity(), open_trades=self.book.active(),
                                 direction=card["islem_yonu"], symbol=card["sembol"],
                                 new_risk=risk.open_risk(new), beta=card.get("beta"),
                                 corr=self._open_corr(card["sembol"]))

    def view(self, card: dict) -> dict:
        now = self.now()
        used = card["id"] in self.book.by_proposal
        why = self.block(card)
        return card | {"kalan_sn": max(0, (card["gecerli_bitis"] - now) // 1000), "engel": why,
                       "acilabilir": not why and not used and now < card["gecerli_bitis"], "kullanildi": used}

    def current_card(self, symbol: str) -> dict | None:
        now = self.now()
        live = [c for c in self.proposals.values()
                if c["sembol"] == symbol and c["gecerli_bitis"] > now and c["id"] not in self.book.by_proposal
                and self.info.get(symbol, {}).get("state") == WATCHING]
        return max(live, key=lambda c: c["hazirlanma"]) if live else None

    # ---------------------------------------------------------------- kullanıcı eylemleri
    async def _fresh_scan_if_needed(self):
        if self.scan_at is None or self.now() >= self.next_scan(self.scan_at):
            await self._scan()

    async def propose(self, symbol: str, kind: str) -> dict:
        async with self.lock:
            await self._fresh_scan_if_needed()
            now = self.now()
            self.ledger.append(now, "kullanici", {"eylem": "oneri", "sembol": symbol, "tur": kind})
            none = {"oneri_yok": True, "metin_tr": text_tr.NO_SIGNAL_SYMBOL}
            info = self.info.get(symbol)
            if self.problem:
                return {"oneri_yok": True, "metin_tr": text_tr.DATA_PROBLEM}
            if not info or info["state"] != WATCHING:
                return {"oneri_yok": True, "metin_tr": "Bu tokenın verisi yetersiz, değerlendirmiyorum."}
            if kind == "TEP":
                held = next((t for t in self.book.active()
                             if t["symbol"] == symbol and t["direction"] == "AL" and t["status"] == "acik"), None)
                if held:
                    return self._take_profit_card(held, info) or none
            setups = {"DIP": ("destek_donus",), "TEP": ("direnc_donus",)}.get(
                kind, tuple(s for s in signals.SETUPS if s not in signals.LIMIT_SETUPS))
            direction = {"AL": "AL", "DIP": "AL", "SAT": "SAT", "TEP": "SAT"}[kind]
            found = self._candidates(symbol, setups, direction)
            if not found:
                return none
            card = await self._make_card(*found[0], kind=kind)
            if not card:
                return none
            self._record_shown(card)
            return self.view(card)

    def _take_profit_card(self, trade: dict, info: dict) -> dict | None:
        res = info["row"].get("res")
        if not res or not math.isfinite(res) or res <= info["price"]:
            return None
        now = self.now()
        card = {"id": f"o-{self.scan_at}-{trade['id']}-karal", "sembol": trade["symbol"], "yon": "SAT",
                "islem_yonu": "SAT", "tur": "kar_al", "emir_turu": "limit", "giris": trade["entry"],
                "stop": trade["stop"], "hedef": res, "rr": None, "risk": "Düşük", "miktar": trade["qty"],
                "tutar": round(trade["qty"] * res, 2), "islem_id": trade["id"],
                "gerekce": f"Açık işleminde kârı {text_tr.price(res)} seviyesinde almak uygun görünüyor.",
                "hazirlanma": now, "gecerli_bitis": min(now + HOUR, self.next_scan(now)), "skor": 0.0,
                "setup_type": trade["setup_type"], "group": trade["group"], "beta": trade.get("beta")}
        self.proposals[card["id"]] = card
        self.ledger.append(now, "oneri", clean({"card": card, "tur": "kar_al", "data_hash": info["data_hash"]}))
        return self.view(card)

    async def open_trade(self, proposal_id: str) -> dict:
        async with self.lock:
            card = self.proposals.get(proposal_id)
            if card is None:
                raise KeyError(proposal_id)
            if proposal_id in self.book.by_proposal:  # çift tıklama: aynı işlem
                return self.book.trades[self.book.by_proposal[proposal_id]]
            symbol, s = card["sembol"], side(card["islem_yonu"])
            expired = self.now() >= card["gecerli_bitis"]
            await self._fresh_scan_if_needed()
            try:
                server = await self.primary.server_time()
                _, why = await self.loader.load(symbol, server)
                ticker = await self.primary.ticker(symbol)
            except SourceError as e:
                raise Blocked(text_tr.DATA_PROBLEM) from e
            if why or self.problem or quality.ticker_problem(ticker, self.now()):
                raise Blocked(text_tr.DATA_PROBLEM)
            price = ticker["ask"] if s > 0 else ticker["bid"]
            now = self.now()
            if card["tur"] == "kar_al":
                trade = self.book.trades.get(card["islem_id"])
                if expired or not trade or trade["status"] != "acik" or card["hedef"] <= ticker["last"]:
                    raise Stale(None, "Öneri artık geçerli değil, yeniden iste.")
                return self.book.set_target(now, trade["id"], card["hedef"], proposal_id)
            if card["emir_turu"] == "limit":
                drifted = s * (price - card["giris"]) <= 0
            else:
                drifted = abs(price - card["giris"]) / card["giris"] > self.cfg.price_drift
            if expired or drifted:
                new = await self._renew(card, price)
                why = "Öneri süresi doldu" if expired else "Fiyat değişti"
                raise Stale(self.view(new) if new else None,
                            f"{why}, öneri yenilendi." if new else f"{why}. {text_tr.NO_SIGNAL_SYMBOL}")
            why = self.block(card)
            if why:
                raise Blocked(why)
            self.ledger.append(now, "kullanici", {"eylem": "islem_ac", "oneri_id": proposal_id})
            trade = self.book.open(now, {"id": card["id"], "symbol": symbol, "direction": card["islem_yonu"],
                                         "setup_type": card["setup_type"], "entry": card["giris"],
                                         "stop": card["stop"], "take_profit": card["hedef"], "qty": card["miktar"],
                                         "group": card["group"], "beta": card.get("beta"),
                                         "order_type": card["emir_turu"]}, ticker["bid"], ticker["ask"])
        self.notify("islem")
        return trade

    async def _renew(self, card: dict, price: float) -> dict | None:
        """Aynı kurulum hâlâ geçerliyse güncel fiyatla yeni öneri (stop ve hedef yapısal kalır)."""
        found = self._candidates(card["sembol"], (card["setup_type"],), card["islem_yonu"])
        if not found:
            return None
        cand, score, val = found[0]
        if cand.order_type == "market":
            s, info = side(cand.direction), self.info[card["sembol"]]
            rr = signals.net_rr(s, price, cand.stop, cand.take_profit, self.cfg.fee,
                                self.cfg.slippage[info["group"]])
            if s * (price - cand.stop) < cand.feature_snapshot["atr"] or rr < self.cfg.min_rr:
                return None
            cand.entry, cand.rr = price, round(rr, 3)
        elif side(cand.direction) * (price - cand.entry) <= 0:
            return None
        return await self._make_card(cand, score, val, suffix=f"-y{self.now()}", kind=card["tur"])

    async def close_trade(self, trade_id: str) -> dict:
        async with self.lock:
            trade = self.book.trades.get(trade_id)
            if trade is None:
                raise KeyError(trade_id)
            try:
                ticker = await self.primary.ticker(trade["symbol"])
            except SourceError as e:
                raise Blocked(text_tr.DATA_PROBLEM) from e
            if quality.ticker_problem(ticker, self.now()):
                raise Blocked(text_tr.DATA_PROBLEM)
            self.ledger.append(self.now(), "kullanici", {"eylem": "islem_kapat", "islem_id": trade_id})
            trade = self.book.close(self.now(), trade_id, ticker["bid"], ticker["ask"])
        self.notify("islem")
        return trade

    # ---------------------------------------------------------------- stop / hedef takibi
    async def tick(self):
        async with self.lock:
            changed = await self._tick_locked()
        if changed:
            self.notify("islem")

    async def _tick_locked(self) -> bool:
        before = [(t["id"], t["status"]) for t in self.book.active()]
        now = self.now()
        for symbol in {t["symbol"] for t in self.book.active()}:
            mine = [t for t in self.book.active() if t["symbol"] == symbol]
            since = min(t["checked_until"] for t in mine)
            try:
                rows = await self.primary.ohlcv(symbol, "1h", since // HOUR * HOUR, 1000)
                ticker = await self.primary.ticker(symbol)
                opened = [t for t in mine if t["status"] == "acik"]
                rates = await self.primary.funding_history(symbol, min(t["opened_at"] for t in opened)) \
                    if opened else []
            except SourceError:
                continue
            for r in quality.closed_only(rows, HOUR, now):
                if r[0] < since:  # işlemden önceki mum parçaları sayılmaz
                    continue
                self.book.on_funding(symbol, [x for x in rates if x[0] <= r[0] + HOUR], r[4])
                self.book.on_price(int(r[0]) + HOUR - 1, symbol, r[1], r[2], r[3])
                for t in self.book.active():
                    if t["symbol"] == symbol:
                        t["checked_until"] = int(r[0]) + HOUR
            if not quality.ticker_problem(ticker, now):
                p = ticker["last"]
                self.book.on_funding(symbol, [x for x in rates if x[0] <= now], p)
                self.book.on_price(now, symbol, p, p, p)
        return before != [(t["id"], t["status"]) for t in self.book.active()]

    # ---------------------------------------------------------------- "öneriler nasıl sonuçlandı"
    def _record_shown(self, card: dict):
        if card["tur"] == "kar_al" or card["yon"] == "BEKLE":
            return
        seen = {(b["sembol"], b["setup_type"], b["direction"], b["scan"])
                for _, _, _, b in self.ledger.entries("gosterim")}
        key = (card["sembol"], card["setup_type"], card["islem_yonu"], self.scan_at)
        if key not in seen:
            self.ledger.append(self.now(), "gosterim", {
                "id": card["id"], "sembol": card["sembol"], "setup_type": card["setup_type"],
                "direction": card["islem_yonu"], "scan": self.scan_at, "entry": card["giris"],
                "stop": card["stop"], "take_profit": card["hedef"], "group": card["group"],
                "order_type": card["emir_turu"]})

    async def resolve_shown(self):
        """Gösterilen her öneriyi (alınmasa da) sanal olarak sonuçlandırır."""
        done = {b["id"] for _, _, _, b in self.ledger.entries("sonuc")}
        now = self.now()
        for _, ts, _, b in self.ledger.entries("gosterim"):
            if b["id"] in done:
                continue
            try:
                rows = await self.primary.ohlcv(b["sembol"], "1h", (ts // HOUR + 1) * HOUR, 1000)
            except SourceError:
                continue
            res = shadow_outcome(self.cfg, b, quality.closed_only(rows, HOUR, now))
            if res:
                self.ledger.append(now, "sonuc", {"id": b["id"], "setup_type": b["setup_type"],
                                                  "group": b["group"], "sembol": b["sembol"], **res})


def shadow_outcome(cfg: Config, b: dict, rows: list) -> dict | None:
    """Sanal sonuç: stop/hedef (aynı mumda önce stop). R maliyet sonrasıdır."""
    s = side(b["direction"])
    cost = cfg.fee + cfg.slippage[b["group"]]
    filled = b["order_type"] == "market"
    for i, (_, o, h, l, c, v) in enumerate(rows):
        worst, best = (l, h) if s > 0 else (h, l)
        if not filled:
            if i >= cfg.limit_ttl_bars:
                return {"sonuc": "dolmadi", "r": 0.0}
            if s * (worst - b["entry"]) > 0:
                continue
            filled = True
        price = None
        if s * (worst - b["stop"]) <= 0:
            price, label = b["stop"], "stop"
        elif s * (best - b["take_profit"]) >= 0:
            price, label = b["take_profit"], "hedef"
        if price is not None:
            r = (s * (price - b["entry"]) - (price + b["entry"]) * cost) / \
                (s * (b["entry"] - b["stop"]) + (b["entry"] + b["stop"]) * cost)
            return {"sonuc": label, "r": round(r, 4)}
    return None
