"""AGIOS V1 — canonical dual-database persistence layer (Step 2).

Two SQLite files, one pair:

* ``atomic_library.db`` — the atom store: ``atoms`` + ``sources`` + FTS5.
* ``continuity.db`` — the provenance record: a hash-linked append-only
  event ledger (``events``) plus atom-to-atom ``links``.

Stdlib only (``sqlite3`` / ``json`` / ``hashlib`` / ``argparse``).

Atom contract (fixed — the extractor builds to the same contract):

* ``id``            — ``"atom_" + sha256_hex(canonical_text)[:16]``
                      where ``canonical_text`` is the atom ``content``
                      stripped with internal whitespace (including
                      newlines) collapsed to single spaces — the
                      extractor's ``canonical_text()`` rule.
* ``content``       — the atom text.
* ``content_hash``  — full sha256 hex of ``canonical_text`` (UTF-8),
                      NOT of the raw ``content`` (integration fix
                      2026-12-01: the extractor hashes the canonical
                      form, so 6,544/7,615 real atoms failed the old
                      raw-content check).
* ``atom_type``, ``source_path``, ``source_sha256``, ``source_offset``
  (int or null), ``run_id``, ``extracted_at`` (ISO-8601 UTC),
  ``quality`` — ``{"defensive": bool, "reason": str or null}``.
* ``extractor_version`` — the extractor version that minted the atom
  (``CURRENT_EXTRACTOR_VERSION``); ``confidence`` — extraction-fidelity
  confidence in [0, 1]. Both are required at ingest (F5): the gate
  stamps them on every atom the extractor emits.
* ``norm_hash`` — SHA-256 of the normalised text (``near_dup`` layer b),
  derived at ingest; ``status`` — ``active`` / ``superseded`` /
  ``contradicted`` / ``needs_review``; ``valid_from`` / ``valid_to`` —
  temporal validity for corrections (F2/F3). See ``near_dup.py`` and
  ``entities.py`` for the near-duplicate, conflict, and entity-identity
  rules; the atoms table also carries the shingle/SimHash index tables
  (``atom_shingles`` / ``atom_simhash``) and the entity tables
  (``entities`` / ``atom_entities``).
* Dedup is by ``id``: ``INSERT OR IGNORE``; re-ingesting the same atoms
  adds 0 rows.

Append-only intent: atoms are never updated in place. A corrected atom
is a NEW row (new content -> new deterministic id) whose ``supersedes``
column points at the old atom id. ``superseded_by()`` / ``readback()``
expose the link; nothing overwrites an existing row.

Single-writer discipline: all access goes through :func:`connect`
(WAL mode, ``synchronous=NORMAL``, ``busy_timeout=30000``,
``foreign_keys=ON``). Ingest attaches ``continuity.db`` to the library
connection and writes both files in ONE transaction, so a failed batch
rolls back cleanly from both DBs.

Cross-database note: SQLite foreign keys cannot span two files, so the
atom <-> event <-> link references are enforced by this module's code
paths, not by the schema. The ledger is the provenance record for
everything in ``atomic_library.db``; ``verify_chain()`` is the check
that the record has not been tampered with.

Schema version: ``dualdb-1`` (recorded in ``schema_meta`` in both files).
This module defines the canonical schema. It does NOT pick one of the
three legacy ``atomic_library.db`` states (C-673) and does NOT read any
legacy schema (C-199): no legacy DB was available to import (Lenovo
audit not run), so read-only legacy importers are future work, not
attempted here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sqlite3
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

import entities
import near_dup
from entities import record_entity_mention as _record_entity_mention

SCHEMA_VERSION = "dualdb-1"
GENESIS = "GENESIS"
LIB_FILENAME = "atomic_library.db"
CONT_FILENAME = "continuity.db"

# Extractor version stamped on atoms produced by the current extractor.
# Must match ``extractor.quality_gate.EXTRACTOR_VERSION`` — the two
# modules duplicate the string by design (same pattern as
# ``canonical_text``), with this comment as the contract. Atoms
# ingested without an extractor_version are rejected (the gate
# guarantees every atom the extractor emits carries one).
CURRENT_EXTRACTOR_VERSION = "extractor/1.1"

# Atom lifecycle statuses (F3 conflict/supersession model). ``active``
# is the default; ``superseded`` / ``contradicted`` / ``needs_review``
# are set by ingest (auto-merge / correction) or by human review
# (``mark_superseded`` / ``mark_contradicted``). A status change never
# deletes the row.
ATOM_STATUSES = frozenset(
    {"active", "superseded", "contradicted", "needs_review"})

# Typed link relations (F3). The links table does NOT enforce a closed
# vocabulary — older free-form relations (e.g. ``routes_to``) keep
# working — but new code should use one of these four for
# conflict/supersession meaning.
LINK_RELATIONS = frozenset(
    {"supersedes", "contradicts", "related", "alias-of"})

LIB_DDL = """
CREATE TABLE IF NOT EXISTS schema_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS atoms(
    id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    atom_type TEXT NOT NULL,
    source_path TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    source_offset INTEGER,
    run_id TEXT NOT NULL,
    extracted_at TEXT NOT NULL,
    defensive INTEGER NOT NULL DEFAULT 0,
    quality_reason TEXT,
    supersedes TEXT REFERENCES atoms(id),
    extractor_version TEXT,
    confidence REAL,
    norm_hash TEXT,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK(status IN ('active', 'superseded', 'contradicted',
                         'needs_review')),
    valid_from TEXT,
    valid_to TEXT
);
CREATE TABLE IF NOT EXISTS sources(
    source_sha256 TEXT NOT NULL,
    source_path TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    atom_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(source_sha256, source_path)
);
CREATE INDEX IF NOT EXISTS idx_atoms_type ON atoms(atom_type);
CREATE INDEX IF NOT EXISTS idx_atoms_source ON atoms(source_sha256);
CREATE INDEX IF NOT EXISTS idx_atoms_run ON atoms(run_id);
CREATE INDEX IF NOT EXISTS idx_atoms_supersedes ON atoms(supersedes);
CREATE VIRTUAL TABLE IF NOT EXISTS atoms_fts USING fts5(
    content, content='atoms', content_rowid='rowid', tokenize='unicode61');
CREATE TRIGGER IF NOT EXISTS atoms_ai AFTER INSERT ON atoms BEGIN
    INSERT INTO atoms_fts(rowid, content) VALUES (new.rowid, new.content);
END;
CREATE TRIGGER IF NOT EXISTS atoms_ad AFTER DELETE ON atoms BEGIN
    INSERT INTO atoms_fts(atoms_fts, rowid, content)
        VALUES ('delete', old.rowid, old.content);
END;
CREATE TRIGGER IF NOT EXISTS atoms_au AFTER UPDATE ON atoms BEGIN
    INSERT INTO atoms_fts(atoms_fts, rowid, content)
        VALUES ('delete', old.rowid, old.content);
    INSERT INTO atoms_fts(rowid, content) VALUES (new.rowid, new.content);
END;
-- Near-duplicate index (F2): 5-word shingles + 64-bit SimHash bands.
-- See near_dup.py. Rows are written at ingest by _write_batch and
-- rebuilt by reindex_near_dup(); atoms ingested before this change
-- have no rows here until reindexed.
CREATE TABLE IF NOT EXISTS atom_shingles(
    atom_id TEXT NOT NULL REFERENCES atoms(id),
    shingle TEXT NOT NULL,
    PRIMARY KEY(atom_id, shingle)
);
CREATE INDEX IF NOT EXISTS idx_shingles_shingle ON atom_shingles(shingle);
CREATE TABLE IF NOT EXISTS atom_simhash(
    atom_id TEXT PRIMARY KEY REFERENCES atoms(id),
    simhash INTEGER NOT NULL,
    b0 INTEGER NOT NULL,
    b1 INTEGER NOT NULL,
    b2 INTEGER NOT NULL,
    b3 INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_simhash_b0 ON atom_simhash(b0);
CREATE INDEX IF NOT EXISTS idx_simhash_b1 ON atom_simhash(b1);
CREATE INDEX IF NOT EXISTS idx_simhash_b2 ON atom_simhash(b2);
CREATE INDEX IF NOT EXISTS idx_simhash_b3 ON atom_simhash(b3);
-- Stable entity identity (F1): deterministic uuid5 ids, see entities.py.
CREATE TABLE IF NOT EXISTS entities(
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    normalised_name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS atom_entities(
    atom_id TEXT NOT NULL REFERENCES atoms(id),
    entity_id TEXT NOT NULL REFERENCES entities(id),
    mention TEXT NOT NULL,
    PRIMARY KEY(atom_id, entity_id, mention)
);
CREATE INDEX IF NOT EXISTS idx_atom_entities_entity
    ON atom_entities(entity_id);
"""

# Indexes on the post-Step-2 columns. Kept separate from LIB_DDL and
# created AFTER _migrate_lib runs: on a pre-follow-on DB the columns
# do not exist until migration adds them, and CREATE INDEX on a missing
# column fails the whole executescript.
LIB_DDL_NEW_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_atoms_version ON atoms(extractor_version);
CREATE INDEX IF NOT EXISTS idx_atoms_norm_hash ON atoms(norm_hash);
CREATE INDEX IF NOT EXISTS idx_atoms_status ON atoms(status);
"""

CONT_DDL = """
CREATE TABLE IF NOT EXISTS schema_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(
    id TEXT UNIQUE NOT NULL,
    seq INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS links(
    from_atom TEXT NOT NULL,
    to_atom TEXT NOT NULL,
    relation TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(from_atom, to_atom, relation)
);
CREATE INDEX IF NOT EXISTS idx_links_from ON links(from_atom);
CREATE INDEX IF NOT EXISTS idx_links_to ON links(to_atom);
CREATE INDEX IF NOT EXISTS idx_events_kind ON events(kind);
"""


class DualDbError(Exception):
    """Base error for this module."""


class IngestError(DualDbError):
    """An ingest batch failed validation or could not be written."""


class NotFoundError(DualDbError):
    """A requested atom does not exist in the library."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def canonical_json(value) -> str:
    """Canonical JSON: sorted keys, tight separators, UTF-8 text."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_text(text: str) -> str:
    """Canonical form the extractor hashes for ids and content_hash:
    stripped, internal whitespace (including newlines) collapsed to
    single spaces. Must match ``extractor.canonical_text`` exactly —
    the two modules previously disagreed here (dual-db hashed the raw
    content) and real extractor output was rejected on ingest."""
    return re.sub(r"\s+", " ", text).strip()


def atom_id_for(content: str) -> str:
    """Deterministic atom id: ``atom_`` + first 16 hex of
    sha256(canonical_text(content))."""
    return "atom_" + sha256_hex(canonical_text(content).encode("utf-8"))[:16]


def content_hash_for(content: str) -> str:
    """Full sha256 hex of canonical_text(content)."""
    return sha256_hex(canonical_text(content).encode("utf-8"))


def now_iso() -> str:
    """UTC ISO-8601 timestamp with ``Z`` suffix."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_iso(value, field: str) -> None:
    if not isinstance(value, str) or not value:
        raise IngestError(f"{field}: must be a non-empty ISO-8601 string")
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise IngestError(f"{field}: not valid ISO-8601: {value!r}") from None


def make_atom(content: str, atom_type: str, source_path: str,
              source_sha256: str, run_id: str, extracted_at: str,
              source_offset=None, defensive: bool = False,
              reason=None, supersedes=None,
              extractor_version: str = CURRENT_EXTRACTOR_VERSION,
              confidence: float = 1.0) -> dict:
    """Build a contract-valid atom dict (used by tests and fixtures).

    ``source_sha256`` must be the sha256 hex of the source bytes; callers
    that do not have a real source file can pass ``sha256_hex(b"...")``.
    ``extractor_version`` defaults to the current extractor version and
    ``confidence`` to 1.0 (a clean read); pass the real values when
    building atoms that stand in for a specific extractor run.
    """
    atom = {
        "id": atom_id_for(content),
        "content": content,
        "content_hash": content_hash_for(content),
        "atom_type": atom_type,
        "source_path": source_path,
        "source_sha256": source_sha256,
        "source_offset": source_offset,
        "run_id": run_id,
        "extracted_at": extracted_at,
        "quality": {"defensive": defensive, "reason": reason},
        "extractor_version": extractor_version,
        "confidence": confidence,
    }
    if supersedes is not None:
        atom["supersedes"] = supersedes
    return atom


# ---------------------------------------------------------------------------
# Connections / schema
# ---------------------------------------------------------------------------

def connect(path) -> sqlite3.Connection:
    """Single-writer connection factory: WAL, synchronous NORMAL, 30 s busy timeout."""
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _migrate_lib(conn: sqlite3.Connection) -> list:
    """Add post-``dualdb-1`` columns to an existing library DB.

    Fresh DBs get the columns from ``LIB_DDL``; a DB created by the
    Step 2 build (before the F1/F2/F3/F5 follow-ons) gets them here via
    ``ALTER TABLE ADD COLUMN``. Returns the list of columns added
    (empty when the DB is already current). The ``status`` CHECK
    constraint from the fresh DDL cannot be added by ALTER, so on
    migrated DBs the status vocabulary is enforced by code
    (``ATOM_STATUSES`` + the writers in this module), not by schema.
    New tables (shingles / simhash / entities) come from ``LIB_DDL``
    itself (``IF NOT EXISTS``), so this function only handles columns.
    """
    existing = {r["name"] for r in conn.execute("PRAGMA table_info(atoms)")}
    wanted = {
        "extractor_version": "TEXT",
        "confidence": "REAL",
        "norm_hash": "TEXT",
        "status": "TEXT NOT NULL DEFAULT 'active'",
        "valid_from": "TEXT",
        "valid_to": "TEXT",
    }
    added = []
    for column, ddl in wanted.items():
        if column not in existing:
            conn.execute("ALTER TABLE atoms ADD COLUMN %s %s" % (column, ddl))
            added.append(column)
    return added


def initialize(lib_path, cont_path) -> None:
    """Create both databases (idempotent) and stamp the schema version.

    Also migrates an existing library DB to the current columns
    (see :func:`_migrate_lib`).
    """
    lib = connect(lib_path)
    try:
        lib.executescript(LIB_DDL)
        added = _migrate_lib(lib)
        lib.executescript(LIB_DDL_NEW_INDEXES)
        lib.execute(
            "INSERT OR IGNORE INTO schema_meta VALUES('schema_version', ?)",
            (SCHEMA_VERSION,))
        lib.commit()
    finally:
        lib.close()
    cont = connect(cont_path)
    try:
        cont.executescript(CONT_DDL)
        cont.execute(
            "INSERT OR IGNORE INTO schema_meta VALUES('schema_version', ?)",
            (SCHEMA_VERSION,))
        cont.commit()
    finally:
        cont.close()


def _attached(lib_path, cont_path) -> sqlite3.Connection:
    """One connection to the library with continuity.db attached as ``cont``.

    Lets ingest / readback run a single transaction across both files.
    """
    conn = connect(lib_path)
    conn.execute("ATTACH DATABASE ? AS cont", (str(Path(cont_path).expanduser()),))
    conn.execute("PRAGMA cont.journal_mode=WAL")
    conn.execute("PRAGMA cont.synchronous=NORMAL")
    conn.execute("PRAGMA cont.busy_timeout=30000")
    conn.execute("PRAGMA cont.foreign_keys=ON")
    return conn


def paths_for(directory) -> tuple[Path, Path]:
    d = Path(directory).expanduser()
    return d / LIB_FILENAME, d / CONT_FILENAME


# ---------------------------------------------------------------------------
# Validation (fixed atom contract)
# ---------------------------------------------------------------------------

_REQUIRED_STR = ("id", "content", "content_hash", "atom_type",
                 "source_path", "source_sha256", "run_id", "extracted_at")


def validate_atom(raw) -> dict:
    """Validate one extractor-output dict against the fixed atom contract.

    Returns a normalised row dict. Raises :class:`IngestError` on any
    contract violation — the whole batch is rejected before any write.
    """
    if not isinstance(raw, dict):
        raise IngestError(f"atom is not a JSON object: {raw!r:.120}")
    for field in _REQUIRED_STR:
        if field not in raw or not isinstance(raw[field], str) or not raw[field]:
            raise IngestError(f"atom missing non-empty string field: {field}")
    if raw["id"] != atom_id_for(raw["content"]):
        raise IngestError(
            f"atom id mismatch: {raw['id']!r} != deterministic id "
            f"{atom_id_for(raw['content'])!r} for its canonical content")
    if raw["content_hash"] != content_hash_for(raw["content"]):
        raise IngestError(
            f"atom {raw['id']}: content_hash does not match "
            f"sha256(canonical_text(content))")
    if not isinstance(raw.get("extractor_version"), str) \
            or not raw["extractor_version"]:
        raise IngestError(
            f"atom {raw['id']}: extractor_version must be a non-empty "
            f"string (the producer-boundary gate stamps it on every atom)")
    confidence = raw.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        raise IngestError(
            f"atom {raw['id']}: confidence must be a number in [0, 1]")
    if not 0.0 <= confidence <= 1.0:
        raise IngestError(
            f"atom {raw['id']}: confidence {confidence!r} out of range [0, 1]")
    if len(raw["source_sha256"]) != 64 or not all(
            c in "0123456789abcdef" for c in raw["source_sha256"].lower()):
        raise IngestError(
            f"atom {raw['id']}: source_sha256 is not 64 hex chars")
    offset = raw.get("source_offset")
    if offset is not None and (not isinstance(offset, int) or isinstance(offset, bool)):
        raise IngestError(f"atom {raw['id']}: source_offset must be int or null")
    _parse_iso(raw["extracted_at"], "extracted_at")
    quality = raw.get("quality")
    if not isinstance(quality, dict):
        raise IngestError(f"atom {raw['id']}: quality must be an object")
    if not isinstance(quality.get("defensive"), bool):
        raise IngestError(f"atom {raw['id']}: quality.defensive must be bool")
    if quality.get("reason") is not None and not isinstance(quality.get("reason"), str):
        raise IngestError(f"atom {raw['id']}: quality.reason must be str or null")
    supersedes = raw.get("supersedes")
    if supersedes is not None and (not isinstance(supersedes, str) or not supersedes):
        raise IngestError(f"atom {raw['id']}: supersedes must be a string id or absent")
    return {
        "id": raw["id"],
        "content": raw["content"],
        "content_hash": raw["content_hash"],
        "atom_type": raw["atom_type"],
        "source_path": raw["source_path"],
        "source_sha256": raw["source_sha256"],
        "source_offset": offset,
        "run_id": raw["run_id"],
        "extracted_at": raw["extracted_at"],
        "defensive": 1 if quality["defensive"] else 0,
        "quality_reason": quality.get("reason"),
        "supersedes": supersedes,
        "extractor_version": raw["extractor_version"],
        "confidence": float(confidence),
        # Normalised hash (layer-b identity) is derived here, at the
        # store boundary, so it is always consistent with the content.
        "norm_hash": near_dup.normalised_hash(raw["content"]),
    }


# ---------------------------------------------------------------------------
# Ledger (continuity.db) — hash-linked append-only events
# ---------------------------------------------------------------------------

def _event_id(kind: str, payload: dict, ts: str) -> str:
    """Deterministic event id from (kind, payload, ts).

    Replay of the same ingest inside the same second mints the same id,
    so a caller can skip it. A random UUID guaranteed a new row on every
    re-run, which duplicated the audit trail (audit finding 3.3).
    """
    digest = sha256_hex(
        canonical_json({"kind": kind, "payload": payload, "ts": ts})
        .encode("utf-8"))
    return "evt_" + digest[:32]


def _append_event(conn: sqlite3.Connection, kind: str, payload: dict,
                  ts: str | None = None) -> dict:
    """Append one event to ``cont.events`` inside the caller's transaction.

    ``hash = sha256(canonical_json({id, seq, ts, kind, payload, prev_hash}))``.
    ``seq`` is assigned explicitly as max(seq)+1 so the chain is gap-free;
    the caller must hold the write transaction (BEGIN IMMEDIATE).
    Returns the event dict (with ``seq`` and ``hash``).
    """
    row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM cont.events").fetchone()
    seq = int(row["m"]) + 1
    prev_row = conn.execute(
        "SELECT hash FROM cont.events ORDER BY seq DESC LIMIT 1").fetchone()
    prev_hash = prev_row["hash"] if prev_row else GENESIS
    event = {
        "id": _event_id(kind, payload, ts or now_iso()),
        "seq": seq,
        "ts": ts or now_iso(),
        "kind": kind,
        "payload": payload,
        "prev_hash": prev_hash,
    }
    digest = sha256_hex(canonical_json(event).encode("utf-8"))
    conn.execute(
        "INSERT INTO cont.events(id, seq, ts, kind, payload, prev_hash, hash)"
        " VALUES(?, ?, ?, ?, ?, ?, ?)",
        (event["id"], seq, event["ts"], kind, canonical_json(payload),
         prev_hash, digest))
    event["hash"] = digest
    return event


def record_extraction(cont_path, run_id: str, source_sha256: str,
                      source_path: str, atom_count: int,
                      extra: dict | None = None) -> dict:
    """Record an extraction run in the ledger (extractor hook).

    One ``extraction`` event; does not touch the atom store.
    """
    payload = {"run_id": run_id, "source_sha256": source_sha256,
               "source_path": source_path, "atom_count": atom_count}
    if extra:
        payload.update(extra)
    conn = connect(cont_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        event = _append_event_with_schema(conn, "extraction", payload)
        conn.commit()
        return event
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _append_event_with_schema(conn: sqlite3.Connection, kind: str, payload: dict,
                              ts: str | None = None) -> dict:
    """``_append_event`` for a connection whose ledger table is unqualified.

    Used by :func:`record_extraction` (connected directly to continuity.db);
    the attached-connection path uses ``_append_event`` (``cont.events``).
    The two must stay in sync: same envelope, same hash formula.
    """
    row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM events").fetchone()
    seq = int(row["m"]) + 1
    prev_row = conn.execute(
        "SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
    prev_hash = prev_row["hash"] if prev_row else GENESIS
    event = {
        "id": _event_id(kind, payload, ts or now_iso()),
        "seq": seq,
        "ts": ts or now_iso(),
        "kind": kind,
        "payload": payload,
        "prev_hash": prev_hash,
    }
    digest = sha256_hex(canonical_json(event).encode("utf-8"))
    conn.execute(
        "INSERT INTO events(id, seq, ts, kind, payload, prev_hash, hash)"
        " VALUES(?, ?, ?, ?, ?, ?, ?)",
        (event["id"], seq, event["ts"], kind, canonical_json(payload),
         prev_hash, digest))
    event["hash"] = digest
    return event


def verify_chain(cont_path) -> dict:
    """Verify the ledger hash chain end to end.

    Returns ``{"valid": bool, "events": n, "head": hash|None,
    "failed_seq": int|None, "reason": str|None}``. ``valid`` is False on
    the first bad link: a ``prev_hash`` that does not match the previous
    event's hash, a recomputed hash that differs from the stored hash, or
    a gap in ``seq``.
    """
    conn = connect(cont_path)
    try:
        rows = conn.execute("SELECT * FROM events ORDER BY seq").fetchall()
        previous = GENESIS
        expected_seq = 1
        for r in rows:
            if r["seq"] != expected_seq:
                return {"valid": False, "events": len(rows),
                        "head": previous if previous != GENESIS else None,
                        "failed_seq": r["seq"],
                        "reason": f"seq gap: expected {expected_seq}, got {r['seq']}"}
            if r["prev_hash"] != previous:
                return {"valid": False, "events": len(rows),
                        "head": previous if previous != GENESIS else None,
                        "failed_seq": r["seq"],
                        "reason": "prev_hash does not match previous event hash"}
            env = {"id": r["id"], "seq": r["seq"], "ts": r["ts"],
                   "kind": r["kind"], "payload": json.loads(r["payload"]),
                   "prev_hash": r["prev_hash"]}
            if r["hash"] != sha256_hex(canonical_json(env).encode("utf-8")):
                return {"valid": False, "events": len(rows),
                        "head": previous if previous != GENESIS else None,
                        "failed_seq": r["seq"],
                        "reason": "stored hash does not match recomputed hash"}
            previous = r["hash"]
            expected_seq += 1
        return {"valid": True, "events": len(rows),
                "head": previous if previous != GENESIS else None,
                "failed_seq": None, "reason": None}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Ingest
# ---------------------------------------------------------------------------

def _write_batch(conn: sqlite3.Connection, atoms: list[dict], batch_no: int) -> dict:
    """Write one validated batch inside the caller's transaction.

    Atoms + source upserts + per-atom ledger events + one batch summary
    event, all in this transaction. Returns the batch summary.

    Follow-on behaviour (F2/F3), all inside the same transaction so a
    failed batch rolls every part back together:

    * every newly stored atom gets its near-duplicate index rows
      (shingles + SimHash bands) and its ``norm_hash`` is already in
      the row (set by ``validate_atom``);
    * a producer-supplied ``supersedes`` flips the old atom to
      ``superseded`` with ``valid_to`` = the new atom's
      ``extracted_at`` (temporal validity), sets the new atom's
      ``valid_from``, and writes an ``atom_superseded`` ledger event;
    * otherwise the new atom is assessed for near-duplicates
      (``near_dup.assess_near_dup``): an auto-merge stores it as
      ``superseded`` by the canonical atom with an ``alias-of`` link
      and an ``atom_merged`` event; a flag stores it as
      ``needs_review`` with a ``related`` link and a
      ``near_duplicate_flagged`` event. Nothing is ever deleted.
    """
    now = now_iso()
    new_counts: dict[tuple[str, str], int] = {}
    seen_sources: dict[tuple[str, str], None] = {}
    new_ids: list[str] = []
    stored_new = 0
    stored_by_id: dict[str, dict] = {}
    for atom in atoms:
        if atom["supersedes"] is not None:
            target = conn.execute(
                "SELECT id FROM atoms WHERE id = ?", (atom["supersedes"],)).fetchone()
            if target is None:
                raise IngestError(
                    f"atom {atom['id']}: supersedes unknown atom "
                    f"{atom['supersedes']!r}")
        cur = conn.execute(
            "INSERT OR IGNORE INTO atoms(id, content, content_hash, atom_type,"
            " source_path, source_sha256, source_offset, run_id, extracted_at,"
            " defensive, quality_reason, supersedes, extractor_version,"
            " confidence, norm_hash, status, valid_from, valid_to)"
            " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (atom["id"], atom["content"], atom["content_hash"], atom["atom_type"],
             atom["source_path"], atom["source_sha256"], atom["source_offset"],
             atom["run_id"], atom["extracted_at"], atom["defensive"],
             atom["quality_reason"], atom["supersedes"],
             atom["extractor_version"], atom["confidence"], atom["norm_hash"],
             "active", None, None))
        key = (atom["source_sha256"], atom["source_path"])
        seen_sources[key] = None
        if cur.rowcount == 1:
            stored_new += 1
            new_counts[key] = new_counts.get(key, 0) + 1
            new_ids.append(atom["id"])
            stored_by_id[atom["id"]] = atom
    for (sha, path) in seen_sources:
        conn.execute(
            "INSERT INTO sources(source_sha256, source_path, first_seen,"
            " last_seen, atom_count) VALUES(?, ?, ?, ?, ?)"
            " ON CONFLICT(source_sha256, source_path) DO UPDATE SET"
            " last_seen=excluded.last_seen,"
            " atom_count=sources.atom_count+excluded.atom_count",
            (sha, path, now, now, new_counts.get((sha, path), 0)))
    run_ids = sorted({a["run_id"] for a in atoms})
    # Per-atom ledger events only for atoms this batch actually stored.
    # (Re-ingested duplicates get no new atom event: nothing was stored.)
    new_id_set = set(new_ids)
    for atom in atoms:
        if atom["id"] in new_id_set:
            _append_event(conn, "atom_stored", {
                "atom_id": atom["id"], "run_id": atom["run_id"],
                "source_sha256": atom["source_sha256"],
                "source_path": atom["source_path"],
                "atom_type": atom["atom_type"],
                "defensive": bool(atom["defensive"]),
            })
    # Near-duplicate index + conflict/supersession decisions, per newly
    # stored atom, in ingestion order (so a later atom in the same batch
    # can merge into / flag against an earlier one).
    for atom_id in new_ids:
        atom = stored_by_id[atom_id]
        near_dup.index_atom(conn, atom_id, atom["content"])
        if atom["supersedes"] is not None:
            _apply_producer_supersedes(conn, atom)
        else:
            _apply_near_dup_decision(conn, atom)
    summary = {
        "batch": batch_no,
        "run_id": run_ids[0] if len(run_ids) == 1 else run_ids,
        "received": len(atoms),
        "stored_new": stored_new,
        "skipped_duplicate": len(atoms) - stored_new,
        "sources": [{"source_sha256": sha, "source_path": path}
                    for (sha, path) in sorted(seen_sources)],
    }
    _append_event(conn, "ingest", summary)
    return summary


def _apply_producer_supersedes(conn: sqlite3.Connection, atom: dict) -> None:
    """A correction atom's supersession bookkeeping.

    The old atom flips ``active`` -> ``superseded`` with ``valid_to``
    = the new atom's ``extracted_at``; the new atom's ``valid_from``
    is its own ``extracted_at``. A target that is already
    ``superseded`` or ``contradicted`` keeps its status (its validity
    already ended) — the new atom still records the ``supersedes``
    pointer, so the chain is visible either way.
    """
    old_id = atom["supersedes"]
    cur = conn.execute(
        "UPDATE atoms SET status = 'superseded', valid_to = ?"
        " WHERE id = ? AND status = 'active'",
        (atom["extracted_at"], old_id))
    conn.execute(
        "UPDATE atoms SET valid_from = ? WHERE id = ?",
        (atom["extracted_at"], atom["id"]))
    if cur.rowcount == 1:
        _append_event(conn, "atom_superseded", {
            "atom_id": old_id, "superseded_by": atom["id"],
            "valid_to": atom["extracted_at"]})


def _apply_near_dup_decision(conn: sqlite3.Connection, atom: dict) -> None:
    """Near-duplicate decision for one newly stored atom (F2).

    Auto-merge: the atom is stored as ``superseded`` by the canonical
    atom (``supersedes`` set, ``alias-of`` link, ``atom_merged``
    ledger event). It keeps its own content and row — nothing is
    deleted — and ``valid_from``/``valid_to`` stay NULL: a merged
    duplicate was never a distinct valid fact, it is the same fact
    twice. Flag: the atom is stored as ``needs_review`` with a
    ``related`` link and a ``near_duplicate_flagged`` ledger event,
    for a human to resolve.
    """
    decision = near_dup.assess_near_dup(conn, atom["id"], atom["content"],
                                        atom["norm_hash"])
    if decision["decision"] == "none":
        return
    cand = decision["candidate"]
    if decision["decision"] == "auto_merge":
        conn.execute(
            "UPDATE atoms SET status = 'superseded', supersedes = ?"
            " WHERE id = ?", (cand["atom_id"], atom["id"]))
        conn.execute(
            "INSERT OR IGNORE INTO cont.links"
            "(from_atom, to_atom, relation, created_at) VALUES(?, ?, ?, ?)",
            (atom["id"], cand["atom_id"], "alias-of", now_iso()))
        _append_event(conn, "atom_merged", {
            "atom_id": atom["id"], "merged_into": cand["atom_id"],
            "reason": decision["reason"],
            "jaccard": cand["jaccard"], "hamming": cand["hamming"]})
    elif decision["decision"] == "needs_review":
        conn.execute(
            "UPDATE atoms SET status = 'needs_review' WHERE id = ?",
            (atom["id"],))
        conn.execute(
            "INSERT OR IGNORE INTO cont.links"
            "(from_atom, to_atom, relation, created_at) VALUES(?, ?, ?, ?)",
            (atom["id"], cand["atom_id"], "related", now_iso()))
        _append_event(conn, "near_duplicate_flagged", {
            "atom_id": atom["id"], "candidate_id": cand["atom_id"],
            "reason": decision["reason"],
            "jaccard": cand["jaccard"], "hamming": cand["hamming"]})


def ingest_file(jsonl_path, lib_path, cont_path, batch_size: int | None = None) -> dict:
    """Ingest extractor-output JSONL into both DBs.

    The whole file is parsed and validated up front (a contract violation
    rejects the file before any write). It is then written in batches of
    ``batch_size`` atoms (default: the whole file as one batch); each
    batch is ONE transaction across both DBs via ATTACH, so a failed
    batch rolls back cleanly from both files. Returns a summary dict.
    """
    initialize(lib_path, cont_path)
    raw_atoms = []
    with open(jsonl_path, "r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                raw_atoms.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise IngestError(f"{jsonl_path}:{lineno}: invalid JSON: {exc}") from None
    atoms = []
    for i, raw in enumerate(raw_atoms):
        try:
            atoms.append(validate_atom(raw))
        except IngestError as exc:
            raise IngestError(f"atom #{i + 1} in {jsonl_path}: {exc}") from None
    if not atoms:
        return {"received": 0, "stored_new": 0, "skipped_duplicate": 0,
                "batches": 0, "sources": []}
    size = batch_size or len(atoms)
    if size < 1:
        raise IngestError("batch_size must be >= 1")
    total_new = 0
    batch_summaries = []
    for batch_no, start in enumerate(range(0, len(atoms), size), start=1):
        chunk = atoms[start:start + size]
        conn = _attached(lib_path, cont_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            summary = _write_batch(conn, chunk, batch_no)
            conn.commit()
            total_new += summary["stored_new"]
            batch_summaries.append(summary)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    return {"received": len(atoms), "stored_new": total_new,
            "skipped_duplicate": len(atoms) - total_new,
            "batches": len(batch_summaries), "sources": sorted(
                {s["source_path"] for b in batch_summaries for s in b["sources"]})}


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------

def add_link(lib_path, cont_path, from_atom: str, to_atom: str, relation: str) -> dict:
    """Add one atom-to-atom link (deduped) and record it in the ledger.

    Both endpoints must already exist in the library; the link row and
    its ``link_added`` ledger event commit in one attached transaction.
    """
    if not relation or not isinstance(relation, str):
        raise DualDbError("relation must be a non-empty string")
    conn = _attached(lib_path, cont_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for aid in (from_atom, to_atom):
            if conn.execute("SELECT 1 FROM atoms WHERE id=?", (aid,)).fetchone() is None:
                raise NotFoundError(f"cannot link unknown atom: {aid}")
        now = now_iso()
        conn.execute(
            "INSERT OR IGNORE INTO cont.links(from_atom, to_atom, relation, created_at)"
            " VALUES(?, ?, ?, ?)", (from_atom, to_atom, relation, now))
        event = _append_event(conn, "link_added", {
            "from_atom": from_atom, "to_atom": to_atom, "relation": relation})
        conn.commit()
        return {"from_atom": from_atom, "to_atom": to_atom,
                "relation": relation, "created_at": now,
                "event_seq": event["seq"]}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def superseded_by(lib_path, atom_id: str) -> list[str]:
    """Ids of atoms that supersede ``atom_id``.

    Union of two sources: the ``supersedes`` column (corrections set at
    ingest, and auto-merges) and ``supersedes`` links in the continuity
    DB (manual review supersessions, see :func:`mark_superseded`).
    The continuity DB is located as the sibling of the library file.
    """
    lib_path = Path(lib_path).expanduser()
    _, cont_path = paths_for(lib_path.parent)
    conn = _attached(lib_path, cont_path)
    try:
        ids = {r["id"] for r in conn.execute(
            "SELECT id FROM atoms WHERE supersedes = ?", (atom_id,))}
        ids.update(r["from_atom"] for r in conn.execute(
            "SELECT from_atom FROM cont.links"
            " WHERE to_atom = ? AND relation = 'supersedes'", (atom_id,)))
        return sorted(ids)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Conflict / supersession — human review actions (F3)
# ---------------------------------------------------------------------------

def _atom_status(conn: sqlite3.Connection, atom_id: str) -> str:
    row = conn.execute(
        "SELECT status FROM atoms WHERE id = ?", (atom_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"unknown atom: {atom_id}")
    return row["status"]


def mark_superseded(lib_path, cont_path, atom_id: str,
                    by_atom: str | None = None) -> dict:
    """Human review action: mark an atom superseded.

    Sets status ``superseded`` and ``valid_to`` = now. When ``by_atom``
    is given it must already exist; a ``supersedes`` link
    (``by_atom`` -> ``atom_id``) is recorded, so ``superseded_by()``
    lists it. The ``supersedes`` *column* is not rewritten — it is set
    at atom creation (ingest / auto-merge) and the append-only intent
    keeps it that way; the link is the review path. An already
    superseded or contradicted atom cannot be superseded again.
    Ledger event: ``atom_superseded``.
    """
    conn = _attached(lib_path, cont_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        status = _atom_status(conn, atom_id)
        if status in ("superseded", "contradicted"):
            raise DualDbError(
                f"cannot supersede atom {atom_id}: status is {status}")
        if by_atom is not None:
            _atom_status(conn, by_atom)
        now = now_iso()
        conn.execute(
            "UPDATE atoms SET status = 'superseded', valid_to = ?"
            " WHERE id = ?", (now, atom_id))
        if by_atom is not None:
            conn.execute(
                "INSERT OR IGNORE INTO cont.links"
                "(from_atom, to_atom, relation, created_at)"
                " VALUES(?, ?, 'supersedes', ?)", (by_atom, atom_id, now))
        event = _append_event(conn, "atom_superseded", {
            "atom_id": atom_id, "superseded_by": by_atom,
            "valid_to": now, "by": "human_review"})
        conn.commit()
        return {"atom_id": atom_id, "status": "superseded",
                "superseded_by": by_atom, "valid_to": now,
                "event_seq": event["seq"]}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def mark_contradicted(lib_path, cont_path, atom_id: str,
                      by_atom: str | None = None) -> dict:
    """Human review action: mark an atom contradicted.

    Sets status ``contradicted`` and ``valid_to`` = now (the claim is
    disputed as of now; the row and its content stay stored). When
    ``by_atom`` is given it must already exist; a ``contradicts`` link
    (``by_atom`` -> ``atom_id``) is recorded. An already superseded or
    contradicted atom cannot be contradicted again. Ledger event:
    ``atom_contradicted``.
    """
    conn = _attached(lib_path, cont_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        status = _atom_status(conn, atom_id)
        if status in ("superseded", "contradicted"):
            raise DualDbError(
                f"cannot contradict atom {atom_id}: status is {status}")
        if by_atom is not None:
            _atom_status(conn, by_atom)
        now = now_iso()
        conn.execute(
            "UPDATE atoms SET status = 'contradicted', valid_to = ?"
            " WHERE id = ?", (now, atom_id))
        if by_atom is not None:
            conn.execute(
                "INSERT OR IGNORE INTO cont.links"
                "(from_atom, to_atom, relation, created_at)"
                " VALUES(?, ?, 'contradicts', ?)", (by_atom, atom_id, now))
        event = _append_event(conn, "atom_contradicted", {
            "atom_id": atom_id, "contradicted_by": by_atom,
            "valid_to": now, "by": "human_review"})
        conn.commit()
        return {"atom_id": atom_id, "status": "contradicted",
                "contradicted_by": by_atom, "valid_to": now,
                "event_seq": event["seq"]}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Queries: list by extractor version, review queue (F5 / F2)
# ---------------------------------------------------------------------------

def _atom_row_dict(row) -> dict:
    d = dict(row)
    d["defensive"] = bool(d["defensive"])
    return d


def list_by_version(lib_path, extractor_version: str) -> list:
    """Every atom minted by one extractor version, in id order.

    The re-extraction query: a bad version's atoms are listed here and
    re-extracted from their sources in one pass. Atoms ingested before
    versions were stamped carry ``extractor_version`` NULL and never
    appear under any version — that is honest, not a gap: their
    producer is unknown.
    """
    conn = connect(lib_path)
    try:
        return [_atom_row_dict(r) for r in conn.execute(
            "SELECT * FROM atoms WHERE extractor_version = ? ORDER BY id",
            (extractor_version,))]
    finally:
        conn.close()


def list_needs_review(lib_path) -> list:
    """Atoms awaiting human review (status ``needs_review``): near-
    duplicate flags that fell below the auto-merge line."""
    conn = connect(lib_path)
    try:
        return [_atom_row_dict(r) for r in conn.execute(
            "SELECT * FROM atoms WHERE status = 'needs_review' ORDER BY id")]
    finally:
        conn.close()


def list_by_status(lib_path, status: str) -> list:
    """Atoms in one lifecycle status (see ``ATOM_STATUSES``)."""
    if status not in ATOM_STATUSES:
        raise DualDbError(f"unknown atom status: {status!r}")
    conn = connect(lib_path)
    try:
        return [_atom_row_dict(r) for r in conn.execute(
            "SELECT * FROM atoms WHERE status = ? ORDER BY id", (status,))]
    finally:
        conn.close()


def reindex_near_dup(lib_path) -> dict:
    """(Re)build the near-duplicate index for every atom in the library.

    Atoms ingested before the F2 follow-on have no shingle/SimHash
    rows, so they can never appear as near-duplicate candidates until
    this runs. Rebuilding the index changes no atom row, status, or
    link — it only (re)writes ``atom_shingles`` / ``atom_simhash`` —
    and it does NOT re-run merge/flag decisions: decisions already
    taken stay taken, and a human re-reviews anything new through the
    normal ingest path. Returns ``{"atoms": n, "shingles": n}``.
    """
    conn = connect(lib_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute("SELECT id, content FROM atoms").fetchall()
        total_shingles = 0
        for r in rows:
            info = near_dup.index_atom(conn, r["id"], r["content"])
            total_shingles += info["shingles"]
        conn.commit()
        return {"atoms": len(rows), "shingles": total_shingles}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Entities (F1) — thin wrappers over entities.py for the pair
# ---------------------------------------------------------------------------

def add_entity_mention(lib_path, atom_id: str, name: str,
                       mention: str | None = None) -> dict:
    """Record that a stored atom mentions an entity (see
    ``entities.record_entity_mention``). The entity id is
    deterministic (uuid5 of the normalised name); the mention is
    stored exactly as written."""
    conn = connect(lib_path)
    try:
        row = conn.execute(
            "SELECT 1 FROM atoms WHERE id = ?", (atom_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"cannot record entity for unknown atom: {atom_id}")
        conn.execute("BEGIN IMMEDIATE")
        result = _record_entity_mention(conn, atom_id, name, mention)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Read-back (the former blocker)
# ---------------------------------------------------------------------------

def readback(atom_id: str, lib_path, cont_path) -> dict:
    """Return one atom AND its sources AND its ledger events AND its links.

    One call, both databases (single attached connection). This is the
    read-back path the RSOS pair never had: the atom row, the source row
    it came from, every ledger event that mentions the atom (its
    ``atom_stored`` event, link events, and the ``ingest``/``extraction``
    batch events for its ``run_id``), its outgoing/incoming links, and
    its supersedes / superseded-by relations.

    Returns ``{"atom": dict|None, "sources": [...], "events": [...],
    "links": {"outgoing": [...], "incoming": [...]},
    "supersedes": str|None, "superseded_by": [...]}``.
    ``atom`` is None when the id is unknown (no exception).
    """
    conn = _attached(lib_path, cont_path)
    try:
        row = conn.execute("SELECT * FROM atoms WHERE id=?", (atom_id,)).fetchone()
        if row is None:
            return {"atom": None, "sources": [], "events": [],
                    "links": {"outgoing": [], "incoming": []},
                    "entities": [],
                    "supersedes": None, "superseded_by": []}
        atom = dict(row)
        atom["defensive"] = bool(atom["defensive"])
        atom["quality"] = {"defensive": atom["defensive"],
                           "reason": atom["quality_reason"]}
        del atom["quality_reason"]
        sources = [dict(r) for r in conn.execute(
            "SELECT * FROM sources WHERE source_sha256=? AND source_path=?",
            (atom["source_sha256"], atom["source_path"]))]
        events = [dict(r) for r in conn.execute(
            "SELECT * FROM cont.events WHERE"
            " json_extract(payload, '$.atom_id') = ?"
            " OR json_extract(payload, '$.from_atom') = ?"
            " OR json_extract(payload, '$.to_atom') = ?"
            " OR (kind IN ('ingest', 'extraction')"
            "     AND json_extract(payload, '$.run_id') = ?)"
            " ORDER BY seq",
            (atom_id, atom_id, atom_id, atom["run_id"]))]
        for ev in events:
            ev["payload"] = json.loads(ev["payload"])
        outgoing = [dict(r) for r in conn.execute(
            "SELECT * FROM cont.links WHERE from_atom=? ORDER BY to_atom, relation",
            (atom_id,))]
        incoming = [dict(r) for r in conn.execute(
            "SELECT * FROM cont.links WHERE to_atom=? ORDER BY from_atom, relation",
            (atom_id,))]
        superseded = {r["id"] for r in conn.execute(
            "SELECT id FROM atoms WHERE supersedes=?", (atom_id,))}
        superseded.update(r["from_atom"] for r in conn.execute(
            "SELECT from_atom FROM cont.links"
            " WHERE to_atom=? AND relation='supersedes'", (atom_id,)))
        return {"atom": atom, "sources": sources, "events": events,
                "links": {"outgoing": outgoing, "incoming": incoming},
                "entities": entities.entities_for_atom(conn, atom_id),
                "supersedes": atom["supersedes"],
                "superseded_by": sorted(superseded)}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Search (FTS5)
# ---------------------------------------------------------------------------

def search(lib_path, query: str, limit: int = 20) -> list[dict]:
    """Full-text search over atom content (FTS5).

    The query is split into words; each word is a quoted phrase and the
    words are OR-combined, so arbitrary user input can never break the
    MATCH syntax. Returns atom rows ordered by FTS rank, best first.
    """
    words = [w for w in query.split() if w]
    if not words:
        return []
    match = " OR ".join('"%s"' % w.replace('"', '""') for w in words)
    conn = connect(lib_path)
    try:
        rows = conn.execute(
            "SELECT a.* FROM atoms_fts f JOIN atoms a ON a.rowid = f.rowid"
            " WHERE atoms_fts MATCH ? ORDER BY rank LIMIT ?",
            (match, limit)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["defensive"] = bool(d["defensive"])
            out.append(d)
        return out
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Stats / integrity
# ---------------------------------------------------------------------------

def stats(lib_path, cont_path) -> dict:
    """Counts + integrity checks for both files."""
    lib = connect(lib_path)
    try:
        lib_counts = {
            "atoms": lib.execute("SELECT COUNT(*) FROM atoms").fetchone()[0],
            "sources": lib.execute("SELECT COUNT(*) FROM sources").fetchone()[0],
            "fts_rows": lib.execute("SELECT COUNT(*) FROM atoms_fts").fetchone()[0],
            "defensive": lib.execute(
                "SELECT COUNT(*) FROM atoms WHERE defensive=1").fetchone()[0],
            "integrity": lib.execute("PRAGMA integrity_check").fetchone()[0],
            "by_status": {r["status"]: r["n"] for r in lib.execute(
                "SELECT status, COUNT(*) AS n FROM atoms GROUP BY status")},
            "by_version": {r["v"]: r["n"] for r in lib.execute(
                "SELECT extractor_version AS v, COUNT(*) AS n FROM atoms"
                " GROUP BY extractor_version")},
            "needs_review": lib.execute(
                "SELECT COUNT(*) FROM atoms WHERE status='needs_review'"
                ).fetchone()[0],
        }
    finally:
        lib.close()
    cont = connect(cont_path)
    try:
        cont_counts = {
            "events": cont.execute("SELECT COUNT(*) FROM events").fetchone()[0],
            "links": cont.execute("SELECT COUNT(*) FROM links").fetchone()[0],
            "integrity": cont.execute("PRAGMA integrity_check").fetchone()[0],
        }
    finally:
        cont.close()
    chain = verify_chain(cont_path)
    return {"atomic_library": lib_counts, "continuity": cont_counts,
            "ledger": {"valid": chain["valid"], "events": chain["events"],
                       "head": chain["head"]}}


# ---------------------------------------------------------------------------
# Backup (sqlite3 backup API — never cp a live DB)
# ---------------------------------------------------------------------------

def backup(lib_path, cont_path, dest_dir, check: bool = True) -> dict:
    """Back up both DBs with ``Connection.backup()`` and verify the copies.

    ``check`` (default True) restores the backups to a temp directory and
    runs ``verify_chain`` + a count/readback check there. The source DBs
    are never copied with ``cp`` while live; the backup outputs are plain
    files, so copying *them* for the restore check is safe.
    """
    dest = Path(dest_dir).expanduser()
    dest.mkdir(parents=True, exist_ok=True)
    lib_bak = dest / LIB_FILENAME
    cont_bak = dest / CONT_FILENAME
    for src_path, dst_path in ((lib_path, lib_bak), (cont_path, cont_bak)):
        src = sqlite3.connect(str(Path(src_path).expanduser()), timeout=30.0)
        try:
            src.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            dst = sqlite3.connect(str(dst_path), timeout=30.0)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
    report = {"library_backup": str(lib_bak), "continuity_backup": str(cont_bak),
              "library_bytes": lib_bak.stat().st_size,
              "continuity_bytes": cont_bak.stat().st_size,
              "restore_check": None}
    if check:
        with tempfile.TemporaryDirectory(prefix="dualdb-restore-") as tmp:
            restored_lib = Path(tmp) / LIB_FILENAME
            restored_cont = Path(tmp) / CONT_FILENAME
            shutil.copyfile(lib_bak, restored_lib)
            shutil.copyfile(cont_bak, restored_cont)
            chain = verify_chain(restored_cont)
            before = stats(lib_path, cont_path)
            after = stats(restored_lib, restored_cont)
            counts_match = (
                before["atomic_library"]["atoms"] == after["atomic_library"]["atoms"]
                and before["continuity"]["events"] == after["continuity"]["events"]
                and before["continuity"]["links"] == after["continuity"]["links"])
            sample_ok = True
            if after["atomic_library"]["atoms"]:
                conn = connect(restored_lib)
                try:
                    first = conn.execute(
                        "SELECT id FROM atoms ORDER BY id LIMIT 1").fetchone()
                finally:
                    conn.close()
                rb = readback(first["id"], restored_lib, restored_cont)
                sample_ok = rb["atom"] is not None and rb["atom"]["id"] == first["id"]
            report["restore_check"] = {
                "ledger_valid": chain["valid"],
                "ledger_events": chain["events"],
                "counts_match": counts_match,
                "sample_readback_ok": sample_ok,
                "passed": bool(chain["valid"] and counts_match and sample_ok),
            }
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _dir_args(parser) -> None:
    parser.add_argument("--dir", required=True,
                        help="directory holding atomic_library.db + continuity.db")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="dual_db",
        description="AGIOS V1 canonical dual-database: atomic_library.db + continuity.db")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="create both DBs (idempotent)")
    _dir_args(p)

    p = sub.add_parser("ingest", help="ingest extractor-output JSONL")
    p.add_argument("jsonl")
    _dir_args(p)
    p.add_argument("--batch-size", type=int, default=None,
                   help="atoms per transaction (default: whole file)")

    p = sub.add_parser("readback", help="atom + sources + events + links, one call")
    p.add_argument("atom_id")
    _dir_args(p)
    p.add_argument("--json", action="store_true", help="print raw JSON")

    p = sub.add_parser("verify", help="verify the ledger hash chain")
    _dir_args(p)

    p = sub.add_parser("search", help="FTS5 search over atom content")
    p.add_argument("query")
    _dir_args(p)
    p.add_argument("--limit", type=int, default=20)

    p = sub.add_parser("link", help="add an atom-to-atom link")
    p.add_argument("from_atom")
    p.add_argument("to_atom")
    p.add_argument("relation")
    _dir_args(p)

    p = sub.add_parser("backup", help="back up both DBs (backup API) + restore check")
    _dir_args(p)
    p.add_argument("--dest", required=True, help="destination directory")
    p.add_argument("--no-check", action="store_true",
                   help="skip the restore check")

    p = sub.add_parser("stats", help="counts + integrity for both DBs")
    _dir_args(p)

    p = sub.add_parser(
        "list-version",
        help="list atoms minted by one extractor version (re-extraction set)")
    p.add_argument("version")
    _dir_args(p)

    p = sub.add_parser(
        "review",
        help="list atoms awaiting human review (near-duplicate flags)")
    _dir_args(p)

    p = sub.add_parser(
        "mark-superseded",
        help="human review: mark an atom superseded (never deletes it)")
    p.add_argument("atom_id")
    _dir_args(p)
    p.add_argument("--by", dest="by_atom", default=None,
                   help="id of the atom that supersedes it")

    p = sub.add_parser(
        "mark-contradicted",
        help="human review: mark an atom contradicted (never deletes it)")
    p.add_argument("atom_id")
    _dir_args(p)
    p.add_argument("--by", dest="by_atom", default=None,
                   help="id of the contradicting atom")

    p = sub.add_parser(
        "reindex",
        help="(re)build the near-duplicate index for all atoms")
    _dir_args(p)

    p = sub.add_parser(
        "entity",
        help="record that an atom mentions an entity (deterministic uuid5 id)")
    p.add_argument("atom_id")
    p.add_argument("name")
    _dir_args(p)
    p.add_argument("--mention", default=None,
                   help="exact mention text (default: the name)")

    args = parser.parse_args(argv)
    lib_path, cont_path = paths_for(args.dir)
    try:
        if args.cmd == "init":
            initialize(lib_path, cont_path)
            print(f"initialized {lib_path} + {cont_path} (schema {SCHEMA_VERSION})")
        elif args.cmd == "ingest":
            summary = ingest_file(args.jsonl, lib_path, cont_path, args.batch_size)
            print(json.dumps(summary, indent=2, sort_keys=True))
        elif args.cmd == "readback":
            result = readback(args.atom_id, lib_path, cont_path)
            if result["atom"] is None:
                print(f"not found: {args.atom_id}", file=sys.stderr)
                return 1
            if args.json:
                print(json.dumps(result, indent=2, sort_keys=True, default=str))
            else:
                a = result["atom"]
                print(f"{a['id']} [{a['atom_type']}] run={a['run_id']}")
                print(f"  content: {a['content']}")
                print(f"  source: {a['source_path']} ({a['source_sha256'][:12]}…)"
                      f" offset={a['source_offset']}")
                print(f"  sources: {len(result['sources'])} row(s);"
                      f" events: {len(result['events'])};"
                      f" links out={len(result['links']['outgoing'])}"
                      f" in={len(result['links']['incoming'])}")
                print(f"  supersedes: {result['supersedes']};"
                      f" superseded_by: {result['superseded_by']}")
        elif args.cmd == "verify":
            result = verify_chain(cont_path)
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0 if result["valid"] else 1
        elif args.cmd == "search":
            for hit in search(lib_path, args.query, args.limit):
                print(f"{hit['id']} [{hit['atom_type']}] {hit['content'][:120]}")
        elif args.cmd == "link":
            result = add_link(lib_path, cont_path, args.from_atom,
                              args.to_atom, args.relation)
            print(json.dumps(result, indent=2, sort_keys=True))
        elif args.cmd == "backup":
            report = backup(lib_path, cont_path, args.dest, check=not args.no_check)
            print(json.dumps(report, indent=2, sort_keys=True))
            if report["restore_check"] and not report["restore_check"]["passed"]:
                return 1
        elif args.cmd == "stats":
            print(json.dumps(stats(lib_path, cont_path), indent=2, sort_keys=True))
        elif args.cmd == "list-version":
            rows = list_by_version(lib_path, args.version)
            print(json.dumps(rows, indent=2, sort_keys=True))
            print(f"{len(rows)} atom(s) with extractor_version={args.version}",
                  file=sys.stderr)
        elif args.cmd == "review":
            rows = list_needs_review(lib_path)
            print(json.dumps(rows, indent=2, sort_keys=True))
            print(f"{len(rows)} atom(s) awaiting review", file=sys.stderr)
        elif args.cmd == "mark-superseded":
            result = mark_superseded(lib_path, cont_path, args.atom_id,
                                     args.by_atom)
            print(json.dumps(result, indent=2, sort_keys=True))
        elif args.cmd == "mark-contradicted":
            result = mark_contradicted(lib_path, cont_path, args.atom_id,
                                       args.by_atom)
            print(json.dumps(result, indent=2, sort_keys=True))
        elif args.cmd == "reindex":
            print(json.dumps(reindex_near_dup(lib_path), indent=2, sort_keys=True))
        elif args.cmd == "entity":
            result = add_entity_mention(lib_path, args.atom_id, args.name,
                                        args.mention)
            print(json.dumps(result, indent=2, sort_keys=True))
    except DualDbError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
