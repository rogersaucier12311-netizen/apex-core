"""Append-only SQLite hash-linked audit journal (tamper-evident, not WORM)."""
from __future__ import annotations
import hashlib, json, sqlite3, time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

GENESIS = "0" * 64

class AuditJournal:
    def __init__(self, db_path: str):
        self.db_path = str(db_path)
        Path(self.db_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS audit_events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL UNIQUE,
                created_at INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                actor_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                event_hash TEXT NOT NULL UNIQUE
            )""")
            db.execute("CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_events BEGIN SELECT RAISE(ABORT, 'append-only audit journal'); END")
            db.execute("CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_events BEGIN SELECT RAISE(ABORT, 'append-only audit journal'); END")

    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    @contextmanager
    def _db(self):
        db = self._connect()
        try:
            yield db
        finally:
            db.close()

    @staticmethod
    def _canonical(value: Any) -> str:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    def append(self, event_id: str, event_type: str, actor_id: str, payload: dict, created_at: int | None = None) -> str:
        if not all((event_id, event_type, actor_id)):
            raise ValueError("event_id, event_type and actor_id are required")
        timestamp = int(time.time()) if created_at is None else int(created_at)
        body = self._canonical(payload)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            last = db.execute("SELECT event_hash FROM audit_events ORDER BY seq DESC LIMIT 1").fetchone()
            prev = last[0] if last else GENESIS
            material = self._canonical({"event_id": event_id, "created_at": timestamp, "event_type": event_type, "actor_id": actor_id, "payload_json": body, "prev_hash": prev})
            digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
            db.execute("INSERT INTO audit_events(event_id,created_at,event_type,actor_id,payload_json,prev_hash,event_hash) VALUES(?,?,?,?,?,?,?)", (event_id, timestamp, event_type, actor_id, body, prev, digest))
            db.execute("COMMIT")
        return digest

    def verify(self) -> dict:
        with self._db() as db:
            rows = db.execute("SELECT * FROM audit_events ORDER BY seq").fetchall()
        previous = GENESIS
        for row in rows:
            if row["prev_hash"] != previous:
                return {"valid": False, "checked": row["seq"], "reason": "previous hash mismatch"}
            material = self._canonical({"event_id": row["event_id"], "created_at": row["created_at"], "event_type": row["event_type"], "actor_id": row["actor_id"], "payload_json": row["payload_json"], "prev_hash": row["prev_hash"]})
            expected = hashlib.sha256(material.encode("utf-8")).hexdigest()
            if expected != row["event_hash"]:
                return {"valid": False, "checked": row["seq"], "reason": "event hash mismatch"}
            previous = row["event_hash"]
        return {"valid": True, "checked": len(rows), "head": previous}
