"""HTTP API (bölüm 11) ve zamanlayıcı. Ön yüz yalnızca bunları görür."""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import Literal

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import risk, text_tr
from .config import Config, DAY, ROOT
from .engine import Blocked, Engine, NO_DATA, RISK_LEVELS, Stale, clean
from .signals import RULE_VERSION
from .sources import CcxtSource, FallbackSource, KrakenCliCheck, SourceError

log = logging.getLogger("sinyal")


class Proposal(BaseModel):
    sembol: str
    tur: Literal["AL", "SAT", "DIP", "TEP"]


class Open(BaseModel):
    oneri_id: str


class Close(BaseModel):
    islem_id: str


def build_engine(cfg: Config) -> Engine:
    primary = CcxtSource(cfg.primary_exchange, cfg.concurrency)
    secondary = FallbackSource(CcxtSource(cfg.secondary_exchange, cfg.concurrency),
                               CcxtSource(cfg.fallback_exchange, cfg.concurrency))
    return Engine(cfg, primary, secondary, KrakenCliCheck() if KrakenCliCheck.available() else None)


def normalize(symbol: str) -> str:
    s = symbol.strip().upper().replace("-", "/")
    if "/" not in s:
        s = f"{s.removesuffix('USDT') or s}/USDT"
    return s


def trade_view(engine: Engine, t: dict) -> dict:
    price = (engine.info.get(t["symbol"]) or {}).get("live") or (engine.info.get(t["symbol"]) or {}).get("price")
    out = {"id": t["id"], "sembol": t["symbol"], "yon": t["direction"], "durum": t["status"],
           "giris": t["entry"], "stop": t["stop"], "hedef": t["take_profit"], "miktar": t["qty"],
           "fiyat": price}
    if t["status"] == "kapali":
        pnl = t["pnl"]
        out |= {"cikis": t["exit"], "kapanis": t["closed_at"],
                "neden": {"stop": "Zarar durdur", "hedef": "Hedef", "kullanici": "Sen kapattın"}[t["exit_reason"]]}
    else:
        pnl = engine.book.unrealized(t, price) if price else 0.0
    out["kz"] = round(pnl, 2)
    out["kz_yuzde"] = round(100 * pnl / (t["entry"] * t["qty"]), 2) if t["qty"] else 0.0
    return out


async def refresh_prices(engine: Engine):
    for symbol in {t["symbol"] for t in engine.book.active()}:
        try:
            ticker = await engine.primary.ticker(symbol)
        except SourceError:
            continue
        engine.info.setdefault(symbol, {"state": NO_DATA})["live"] = ticker["last"]


def create_app(cfg: Config | None = None, engine: Engine | None = None) -> FastAPI:
    cfg = cfg or Config()
    engine = engine or build_engine(cfg)

    async def guard(job, name):
        try:
            await job()
        except Exception:  # zamanlayıcı tek bir hatada durmamalı
            log.exception("%s başarısız", name)

    async def scan():
        await guard(engine.scan, "tarama")
        await guard(engine.resolve_shown, "sonuçlandırma")

    async def tick():
        await guard(engine.tick, "takip")
        if engine.book.active():
            await guard(lambda: refresh_prices(engine), "fiyat")
            engine.notify("fiyat")

    @asynccontextmanager
    async def lifespan(app):
        scheduler = AsyncIOScheduler(timezone="UTC", job_defaults={"coalesce": True, "max_instances": 1,
                                                                   "misfire_grace_time": 600})
        scheduler.add_job(scan, "cron", minute=0, second=cfg.scan_offset_ms // 1000)
        scheduler.add_job(lambda: guard(lambda: engine.ensure_universe(force=True), "evren"), "cron",
                          hour=0, minute=5)
        scheduler.add_job(tick, "interval", seconds=10)
        scheduler.start()
        first = asyncio.create_task(scan())
        yield
        scheduler.shutdown(wait=False)
        first.cancel()
        await engine.primary.close()
        await engine.secondary.close()

    app = FastAPI(title="Sinyal", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.engine = engine
    hosts = os.getenv("SINYAL_HOSTS", "localhost,127.0.0.1,testserver").split(",")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)

    @app.exception_handler(Blocked)
    async def blocked(_, exc):
        return JSONResponse({"metin_tr": str(exc)}, status_code=422)

    @app.exception_handler(Stale)
    async def stale(_, exc):
        return JSONResponse({"metin_tr": exc.message, "kart": clean(exc.card)}, status_code=409)

    @app.exception_handler(KeyError)
    async def missing(_, exc):
        return JSONResponse({"metin_tr": "Kayıt bulunamadı."}, status_code=404)

    @app.get("/")
    async def index():
        return FileResponse(ROOT / "web" / "index.html")

    @app.get("/app.css")
    async def css():
        return FileResponse(ROOT / "web" / "app.css", media_type="text/css")

    @app.get("/firsatlar")
    async def opportunities():
        now = engine.now()
        nxt = engine.next_scan(now)
        cards = [clean(engine.view(engine.proposals[c])) for c in engine.cards
                 if engine.proposals[c]["gecerli_bitis"] > now]
        halted = risk.halt_reason(cfg, now=now, equity=engine.book.equity(), closed=engine.book.closed())
        if halted:
            cards = []
        loading = engine.scan_at is None
        passed = len(engine.store.validation(RULE_VERSION))
        message = "İlk tarama sürüyor, birkaç dakika sürebilir." if loading else \
            text_tr.DATA_PROBLEM if engine.problem else halted or (
                None if cards else text_tr.NOTHING_VALIDATED if not passed else text_tr.no_signal(nxt))
        summary = None if loading or engine.problem else {
            "taranan": engine.stats.get("token", 0) - engine.stats.get("atlanan", 0),
            "oneriye_kapali": engine.stats.get("oneriye_kapali", 0),
            "atlanan": engine.stats.get("atlanan", 0), "gecen_yontem": passed}
        return {"tarama_saati": engine.scan_at, "sonraki_tarama": nxt, "simdi": now, "kartlar": cards,
                "net_sinyal_yok": not cards and not loading, "yukleniyor": loading, "metin_tr": message,
                "btc": engine.btc_dir, "sorun": text_tr.DATA_PROBLEM if engine.problem else None,
                "uyari": engine.warning, "ozet": summary, "sabit_uyari": text_tr.DISCLAIMER}

    @app.get("/tokenlar")
    async def tokens():
        return sorted((engine.universe or {}).get("members", []))

    @app.get("/token/{symbol:path}")
    async def token(symbol: str):
        symbol = normalize(symbol)
        info = engine.info.get(symbol)
        card = engine.current_card(symbol)
        held = [trade_view(engine, t) for t in engine.book.active() if t["symbol"] == symbol]
        if not info or "row" not in info:
            return {"sembol": symbol, "durum": NO_DATA, "fiyat": None, "yon": None, "risk": None,
                    "kart": None, "islemler": held}
        try:
            price = (await engine.primary.ticker(symbol))["last"]
        except SourceError:
            price = info["price"]
        note = (engine.universe or {}).get("blocked", {}).get(symbol)
        volatility = info["row"].get("atr_pct") or 0
        level = card["risk"] if card else RISK_LEVELS[0 if volatility < 0.01 else 1 if volatility < 0.025 else 2]
        state = "geçerli öneri var" if card else f"{info['state']} ({note})" if note else info["state"]
        return clean({"sembol": symbol, "durum": state, "fiyat": price,
                      "yon": info["direction"], "risk": level, "fonlama": info.get("funding"),
                      "kart": engine.view(card) if card else None, "islemler": held})

    @app.post("/oneri")
    async def propose(body: Proposal):
        return clean(await engine.propose(normalize(body.sembol), body.tur))

    @app.post("/islem/ac")
    async def open_trade(body: Open):
        trade = await engine.open_trade(body.oneri_id)
        return clean(trade_view(engine, trade))

    @app.post("/islem/kapat")
    async def close_trade(body: Close):
        return clean(trade_view(engine, await engine.close_trade(body.islem_id)))

    @app.get("/islemler")
    async def trades():
        await refresh_prices(engine)
        active = [trade_view(engine, t) for t in engine.book.active()]
        closed = [trade_view(engine, t) for t in sorted(engine.book.closed(), key=lambda t: -t["closed_at"])[:20]]
        realized = engine.book.equity() - cfg.start_equity
        unrealized = sum(t["kz"] for t in active)
        return clean({"acik": active, "kapali": closed, "kasa": round(engine.book.equity() + unrealized, 2),
                      "toplam_kz": round(realized + unrealized, 2)})

    @app.get("/ozet/haftalik")
    async def weekly():
        since = engine.now() - 7 * DAY
        shown = {b["id"]: b for _, ts, _, b in engine.ledger.entries("gosterim") if ts >= since}
        results = [b for _, _, _, b in engine.ledger.entries("sonuc") if b["id"] in shown]
        count = lambda k: sum(r["sonuc"] == k for r in results)
        hit, stop, unfilled = count("hedef"), count("stop"), count("dolmadi")
        ratio = round(100 * hit / (hit + stop)) if hit + stop else None
        text = (f"Son 7 günde {len(shown)} öneri gösterildi: {hit} hedefe ulaştı, {stop} zararla durdu."
                if shown else "Son 7 günde gösterilen öneri yok.")
        return {"gosterilen": len(shown), "hedef": hit, "stop": stop, "dolmayan": unfilled,
                "suren": len(shown) - len(results), "tutturma_yuzde": ratio, "metin_tr": text}

    @app.get("/olaylar")
    async def events():
        queue: asyncio.Queue = asyncio.Queue()

        async def stream():
            engine.listeners.add(queue)
            try:
                yield "data: baglandi\n\n"
                while True:
                    try:
                        yield f"data: {await asyncio.wait_for(queue.get(), 15)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": canli\n\n"
            finally:
                engine.listeners.discard(queue)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.get("/saglik")
    async def health():
        return {"durum": "sorun" if engine.problem else "tamam", "sorun": engine.problem,
                "kaynak": engine.primary.name, "tarama_saati": engine.scan_at, "tarama": engine.stats,
                "kayit_zinciri_saglam": engine.ledger.verify()}

    return app
