"""Yalnızca eklemeli, özet zincirli kayıt defteri. Güncelleme ve silme veritabanında engellidir."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading

GENESIS = "0" * 64


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def connect(path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    return db


class Ledger:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.lock = threading.RLock()
        db.executescript("""
          CREATE TABLE IF NOT EXISTS ledger(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, kind TEXT NOT NULL,
            body TEXT NOT NULL, prev TEXT NOT NULL, hash TEXT NOT NULL);
          CREATE TRIGGER IF NOT EXISTS ledger_no_update BEFORE UPDATE ON ledger
            BEGIN SELECT RAISE(ABORT, 'ledger yalnizca eklemeli'); END;
          CREATE TRIGGER IF NOT EXISTS ledger_no_delete BEFORE DELETE ON ledger
            BEGIN SELECT RAISE(ABORT, 'ledger yalnizca eklemeli'); END;
        """)

    @staticmethod
    def _hash(prev: str, ts: int, kind: str, body: str) -> str:
        return hashlib.sha256(f"{prev}|{ts}|{kind}|{body}".encode()).hexdigest()

    def append(self, ts: int, kind: str, body: dict) -> int:
        with self.lock:
            last = self.db.execute("SELECT hash FROM ledger ORDER BY id DESC LIMIT 1").fetchone()
            prev = last[0] if last else GENESIS
            text = canonical(body)
            cur = self.db.execute("INSERT INTO ledger(ts,kind,body,prev,hash) VALUES(?,?,?,?,?)",
                                  (ts, kind, text, prev, self._hash(prev, ts, kind, text)))
            return cur.lastrowid

    def entries(self, *kinds: str):
        q = "SELECT id,ts,kind,body FROM ledger"
        if kinds:
            q += f" WHERE kind IN ({','.join('?' * len(kinds))})"
        with self.lock:
            rows = self.db.execute(q + " ORDER BY id", kinds).fetchall()
        return [(i, ts, k, json.loads(b)) for i, ts, k, b in rows]

    def get(self, entry_id: int):
        with self.lock:
            row = self.db.execute("SELECT ts,kind,body FROM ledger WHERE id=?", (entry_id,)).fetchone()
        return None if row is None else (row[0], row[1], json.loads(row[2]))

    def verify(self) -> bool:
        prev = GENESIS
        with self.lock:
            rows = self.db.execute("SELECT ts,kind,body,prev,hash FROM ledger ORDER BY id").fetchall()
        for ts, kind, body, p, h in rows:
            if p != prev or h != self._hash(p, ts, kind, body):
                return False
            prev = h
        return True
