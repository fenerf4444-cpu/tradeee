"""SQLite deposu: ham mum (değiştirilmez), temiz mum, evren ve doğrulama sonuçları."""
from __future__ import annotations

import hashlib
import json

import pandas as pd

COLS = ["t", "o", "h", "l", "c", "v"]


class Store:
    def __init__(self, db, lock):
        self.db, self.lock = db, lock
        db.executescript("""
          CREATE TABLE IF NOT EXISTS candles_raw(
            symbol TEXT, timeframe TEXT, open_time_utc INTEGER, o REAL, h REAL, l REAL, c REAL, v REAL,
            source TEXT, fetched_at_utc INTEGER, is_closed INTEGER);
          CREATE INDEX IF NOT EXISTS raw_i ON candles_raw(symbol,timeframe,source,open_time_utc);
          CREATE TABLE IF NOT EXISTS candles(
            symbol TEXT, timeframe TEXT, open_time_utc INTEGER, o REAL, h REAL, l REAL, c REAL, v REAL,
            source TEXT, PRIMARY KEY(symbol,timeframe,source,open_time_utc));
          CREATE TABLE IF NOT EXISTS universe(day TEXT PRIMARY KEY, body TEXT);
          CREATE TABLE IF NOT EXISTS validation_status(
            setup_type TEXT, grp INTEGER, rule_version TEXT, passed INTEGER, body TEXT,
            PRIMARY KEY(setup_type, grp, rule_version));
        """)

    def save_candles(self, symbol, tf, source, rows, fetched_at, tf_ms, exchange_now):
        with self.lock:
            self.db.execute("BEGIN")
            for r in rows:
                closed = int(r[0] + tf_ms <= exchange_now)
                self.db.execute("INSERT INTO candles_raw VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                                (symbol, tf, int(r[0]), *r[1:6], source, fetched_at, closed))
                if closed and all(x is not None for x in r[1:6]):
                    self.db.execute("INSERT OR REPLACE INTO candles VALUES(?,?,?,?,?,?,?,?,?)",
                                    (symbol, tf, int(r[0]), *r[1:6], source))
            self.db.execute("COMMIT")

    def candles(self, symbol, tf, source, limit=None, until=None) -> pd.DataFrame:
        q = "SELECT open_time_utc,o,h,l,c,v FROM candles WHERE symbol=? AND timeframe=? AND source=?"
        args = [symbol, tf, source]
        if until is not None:
            q += " AND open_time_utc<=?"
            args.append(until)
        q += " ORDER BY open_time_utc DESC"
        if limit:
            q += f" LIMIT {int(limit)}"
        with self.lock:
            rows = self.db.execute(q, args).fetchall()
        return pd.DataFrame(rows[::-1], columns=COLS)

    def save_universe(self, day: str, body: dict):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO universe VALUES(?,?)", (day, json.dumps(body)))

    def latest_universe(self):
        with self.lock:
            row = self.db.execute("SELECT day,body FROM universe ORDER BY day DESC LIMIT 1").fetchone()
        return None if row is None else (row[0], json.loads(row[1]))

    def set_validation(self, setup, group, version, passed: bool, body: dict):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO validation_status VALUES(?,?,?,?,?)",
                            (setup, group, version, int(passed), json.dumps(body)))

    def validation(self, version: str) -> dict:
        """{(setup, grup): body} — yalnızca kapıyı geçenler."""
        with self.lock:
            rows = self.db.execute("SELECT setup_type,grp,body FROM validation_status "
                                   "WHERE passed=1 AND rule_version=?", (version,)).fetchall()
        return {(s, g): json.loads(b) for s, g, b in rows}


def data_hash(df: pd.DataFrame) -> str:
    return hashlib.sha256(df[COLS].to_numpy(float).tobytes()).hexdigest()
