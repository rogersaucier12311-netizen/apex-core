#!/usr/bin/env python3
"""AGIOS atomic extractor — quarantine store (F5 follow-on).

The destination for atoms that fail the producer-boundary quality gate
(see :mod:`extractor.quality_gate`). A quarantined record is NEVER
stored as an atom and NEVER silently dropped: it is written to a
SQLite table with its raw payload, its failure reasons, its extractor
version, and its run id, so it can be listed, inspected, fixed, and
re-extracted.

This is the extractor-side copy of the pattern the calibration loop
already uses for malformed evidence (``calibration/store.py``
``dead_letter`` table): same idea, separate store, because the
extractor must be able to quarantine without a database pair existing
yet.

Schema (``quarantine.db``, created on demand)::

    quarantine_atoms(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        quarantined_at TEXT NOT NULL,   -- ISO-8601 UTC
        run_id TEXT,
        extractor_version TEXT,
        source_path TEXT,
        source_sha256 TEXT,
        atom_id TEXT,                   -- the record's id, when present
        reasons TEXT NOT NULL,          -- JSON list of error strings
        raw_atom TEXT NOT NULL)         -- canonical JSON of the raw record

Stdlib only (``sqlite3`` / ``json``).
"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

__all__ = [
    "connect",
    "initialize",
    "quarantine_atom",
    "quarantine_many",
    "list_quarantined",
    "quarantine_count",
    "QUARANTINE_FILENAME",
]

QUARANTINE_FILENAME = "quarantine.db"

_DDL = """
CREATE TABLE IF NOT EXISTS quarantine_atoms(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quarantined_at TEXT NOT NULL,
    run_id TEXT,
    extractor_version TEXT,
    source_path TEXT,
    source_sha256 TEXT,
    atom_id TEXT,
    reasons TEXT NOT NULL,
    raw_atom TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_quarantine_version
    ON quarantine_atoms(extractor_version);
CREATE INDEX IF NOT EXISTS idx_quarantine_run ON quarantine_atoms(run_id);
CREATE INDEX IF NOT EXISTS idx_quarantine_atom ON quarantine_atoms(atom_id);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def connect(path) -> sqlite3.Connection:
    """Open (creating) the quarantine DB. WAL + 30 s busy timeout."""
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def initialize(path) -> None:
    """Create the quarantine table (idempotent)."""
    conn = connect(path)
    try:
        conn.executescript(_DDL)
        conn.commit()
    finally:
        conn.close()


def quarantine_atom(path, raw_atom, reasons, run_id=None,
                    extractor_version=None, quarantined_at=None) -> int:
    """Store one failed record. Returns its quarantine row id.

    ``raw_atom`` is the record exactly as the producer built it (dict
    or already-serialised string); ``reasons`` is the gate's error
    list. Nothing about the record is repaired or normalised here —
    the quarantine holds the evidence, not a fixed-up copy.
    """
    initialize(path)
    if isinstance(raw_atom, str):
        raw_text = raw_atom
        try:
            parsed = json.loads(raw_atom)
        except (json.JSONDecodeError, ValueError):
            parsed = {}
    else:
        raw_text = _canonical_json(raw_atom)
        parsed = raw_atom if isinstance(raw_atom, dict) else {}
    conn = connect(path)
    try:
        cur = conn.execute(
            "INSERT INTO quarantine_atoms(quarantined_at, run_id,"
            " extractor_version, source_path, source_sha256, atom_id,"
            " reasons, raw_atom) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (_now_iso() if quarantined_at is None else quarantined_at,
             run_id if run_id is not None else parsed.get("run_id"),
             extractor_version if extractor_version is not None
             else parsed.get("extractor_version"),
             parsed.get("source_path"),
             parsed.get("source_sha256"),
             parsed.get("id"),
             _canonical_json(list(reasons)),
             raw_text))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def quarantine_many(path, records, run_id=None, extractor_version=None) -> int:
    """Store several ``(raw_atom, reasons)`` pairs. Returns the count."""
    n = 0
    for raw_atom, reasons in records:
        quarantine_atom(path, raw_atom, reasons, run_id=run_id,
                        extractor_version=extractor_version)
        n += 1
    return n


def list_quarantined(path, extractor_version=None, run_id=None,
                     limit=None) -> list:
    """List quarantined records, newest first.

    Filter by ``extractor_version`` (all records from a bad version,
    for re-extraction) or by ``run_id``. Each row carries its
    ``reasons`` as a decoded list and its ``raw_atom`` as a decoded
    object (or the raw string when it was never valid JSON).
    """
    if not Path(path).expanduser().exists():
        return []
    conn = connect(path)
    try:
        sql = "SELECT * FROM quarantine_atoms"
        where, params = [], []
        if extractor_version is not None:
            where.append("extractor_version = ?")
            params.append(extractor_version)
        if run_id is not None:
            where.append("run_id = ?")
            params.append(run_id)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        out = []
        for r in conn.execute(sql, params):
            d = dict(r)
            d["reasons"] = json.loads(d["reasons"])
            try:
                d["raw_atom"] = json.loads(d["raw_atom"])
            except (json.JSONDecodeError, ValueError):
                pass  # keep the raw string; it was never valid JSON
            out.append(d)
        return out
    finally:
        conn.close()


def quarantine_count(path, extractor_version=None, run_id=None) -> int:
    """Number of quarantined records (optionally filtered)."""
    if not Path(path).expanduser().exists():
        return 0
    conn = connect(path)
    try:
        sql = "SELECT COUNT(*) FROM quarantine_atoms"
        where, params = [], []
        if extractor_version is not None:
            where.append("extractor_version = ?")
            params.append(extractor_version)
        if run_id is not None:
            where.append("run_id = ?")
            params.append(run_id)
        if where:
            sql += " WHERE " + " AND ".join(where)
        return conn.execute(sql, params).fetchone()[0]
    finally:
        conn.close()
