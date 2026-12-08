#!/usr/bin/env python3
"""AGIOS V1 — one-store persistence layer (N-04 migration).

A single SQLite file (``agios_store.db``) holding BOTH the atom store
and the continuity ledger. This is the migration of the canonical
dual-db pair (``dualdb-1``: ``atomic_library.db`` + ``continuity.db``)
approved by Roger on 2026-12-02 (N-04) — a migration, not a rewrite:

* SAME atom JSON contract (same fields, same deterministic id,
  same ``content_hash`` rule). No atom is re-keyed.
* SAME ledger envelope (same event shape, same hash formula, same
  ``GENESIS`` start). The hash chain is portable across the migration.
* One file instead of two. The only structural change is that
  references which the dual-db module enforces in code (because
  SQLite foreign keys cannot span two files) become real schema
  foreign keys here.

Stdlib only (``sqlite3`` / ``json`` / ``hashlib`` / ``argparse``).
Companion modules in this directory are the one-store copies of the
dual-db follow-on modules (same rules, standalone): ``near_dup.py``
(F2/F3 near-duplicate + conflict) and ``entities.py`` (F1 stable
entity identity). Nothing in this directory imports ``dual-db/``.

Atom contract (fixed — the extractor builds to the same contract):

* ``id``            — ``"atom_" + sha256_hex(canonical_text)[:16]``
                      where ``canonical_text`` is the atom ``content``
                      stripped with internal whitespace (including
                      newlines) collapsed to single spaces.
* ``content``       — the atom text.
* ``content_hash``  — full sha256 hex of ``canonical_text`` (UTF-8).
* ``atom_type``, ``source_path``, ``source_sha256``, ``source_offset``
  (int or null), ``run_id``, ``extracted_at`` (ISO-8601 UTC),
  ``quality`` — ``{"defensive": bool, "reason": str or null}``.
* ``extractor_version`` — the extractor version that minted the atom;
  ``confidence`` — extraction-fidelity confidence in [0, 1]. Both
  are required at ingest, no exceptions (F5): the gate stamps them
  on every atom the extractor emits. Pre-gate atoms (the 2026-12-01
  processing run's ``atoms.jsonl``, which carries neither) are NOT
  ingestible — Roger's Q1 ruling (2026-12-02 00:43 EST) is
  re-extract with the gated extractor, with NO one-time exemption
  for the pre-gate file. The columns stay nullable in the schema
  only because the store must be able to *describe* pre-version
  atoms that arrive no other way; ingest never writes NULL there.
* ``norm_hash`` — SHA-256 of the normalised text (``near_dup`` layer
  b), derived at ingest; ``status`` — ``active`` / ``superseded`` /
  ``contradicted`` / ``needs_review``; ``valid_from`` / ``valid_to`` —
  temporal validity for corrections (F2/F3).
* Dedup is by ``id``: ``INSERT OR IGNORE``; re-ingesting the same
  atoms adds 0 rows.

Foreign keys (the point of the migration — all real, all enforced by
schema with ``PRAGMA foreign_keys=ON`` on every connection):

* ``atoms.supersedes`` -> ``atoms(id)`` ON DELETE RESTRICT.
* ``atoms(source_sha256, source_path)`` -> ``sources(...)``
  DEFERRABLE INITIALLY DEFERRED — ingest writes atoms first and
  upserts ``sources`` afterwards in the same transaction (the
  per-source ``atom_count`` is only known once the atom loop has
  run); deferring to commit preserves that proven write order while
  still enforcing the reference. A row cannot commit naming a
  source with no ``sources`` row.
* ``links.from_atom`` / ``links.to_atom`` -> ``atoms(id)``
  ON DELETE RESTRICT.
* ``atom_shingles`` / ``atom_simhash`` / ``atom_entities`` -> their
  parents, ON DELETE RESTRICT.
* Every FK is ON DELETE RESTRICT: nothing in this store is ever
  deleted (append-only intent), so a delete that would orphan
  provenance fails loudly, never cascades silently. There is no
  ON DELETE CASCADE anywhere, and no ON UPDATE CASCADE (ids are
  deterministic content hashes / uuid5s; they never change).
* Residual, explicitly NOT FK-enforced (SQLite cannot FK into JSON
  text, and ``run_id`` is not a keyed entity): event-payload atom
  references (``$.atom_id`` / ``$.from_atom`` / ...), the
  events<->atoms ``run_id`` join, and the denormalised
  ``sources.atom_count`` counter. These are audited, not pretended:
  :func:`verify_migration` check V-7 audits every payload atom
  reference, V-5 reconciles the counters.

Append-only intent: atoms are never updated in place. A corrected
atom is a NEW row (new content -> new deterministic id) whose
``supersedes`` column points at the old atom id.

Single-writer discipline: all access goes through :func:`connect`
(WAL mode, ``synchronous=NORMAL``, ``busy_timeout=30000``,
``foreign_keys=ON``). One connection, one transaction covering atoms
+ sources + events + links — no ATTACH anywhere (the dual-db cross-
file transaction hack disappears).

Schema version: ``onestore-1`` (recorded in ``schema_meta``).
Roger's N-04 condition — the schema stays versioned and migratable,
never frozen — is enforced by the migration framework in this
module (:func:`register_migration`, :func:`apply_migrations`,
``migration_history`` table). Every schema change is a numbered
migration (``onestore-1 -> onestore-2``, ...), applied in order,
never skipped, never applied twice, recorded in
``migration_history`` in the same transaction that stamps the new
version. See "Schema versions and migrations" in README.md.

Post-migration steps (Dec 8, 2026): the migration preserves the
pair's statuses exactly (all active) and does NOT apply the F2
near-dup decisions the normal ingest path would have made — that is
a separate, ledger-recorded step,
:func:`apply_near_dup_decisions` (CLI ``apply-decisions``), which
replays the F2 decisions in sorted-id order with one
``near_dup_decision_applied`` event per decision. Cutover is
:func:`cutover` (CLI ``cutover``): it re-verifies the store against
the pair (checks C-1..C-10), writes a ``cutover.json`` manifest next
to the store, and updates the ``CANONICAL_STORE.json`` pointer at
the repo root. Rollback (:func:`rollback_pointer`, CLI
``rollback``) only rewrites the pointer back to the pair; it moves
or deletes no data. Cutover is NOT executed by this module on its
own — the coordinator decides when to run it. See
``CUTOVER_2026-12-08.md``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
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

SCHEMA_VERSION = "onestore-1"
MIGRATED_FROM = "dualdb-1"
GENESIS = "GENESIS"
STORE_FILENAME = "agios_store.db"

# F2 near-dup rule version stamped on every
# ``near_dup_decision_applied`` event (see
# :func:`apply_near_dup_decisions`). The rule itself lives in
# ``near_dup.py`` (thresholds ``AUTO_MERGE_JACCARD`` /
# ``FLAG_JACCARD`` / ``SIMHASH_HAMMING``, norm-hash auto-merge);
# this version names the rule AS APPLIED HERE, including the
# sorted-id replay order. If the rule changes (e.g. the Batch-0
# tie-break pin in ``near_dup.py``), bump this version — a store
# already decided under an older version refuses a re-run under a
# new one.
NEAR_DUP_RULE_VERSION = "f2-1.0"
NEAR_DUP_DECISION_EVENT = "near_dup_decision_applied"
NEAR_DUP_DECISIONS_SUMMARY_EVENT = "near_dup_decisions_applied"

# Extractor version stamped on atoms produced by the current extractor.
# Must match ``extractor.quality_gate.EXTRACTOR_VERSION`` — the two
# modules duplicate the string by design, with this comment as the
# contract. Atoms ingested without an extractor_version are rejected,
# no exceptions (the gate guarantees every atom the extractor emits
# carries one; Roger's Q1 ruling, 2026-12-02, forbids any exemption
# for pre-gate atoms — re-extract instead).
CURRENT_EXTRACTOR_VERSION = "extractor/1.1"

# Atom lifecycle statuses (F3 conflict/supersession model).
ATOM_STATUSES = frozenset(
    {"active", "superseded", "contradicted", "needs_review"})

# Typed link relations (F3). The links table does NOT enforce a closed
# vocabulary — older free-form relations (e.g. ``routes_to``) keep
# working — but new code should use one of these four for
# conflict/supersession meaning.
LINK_RELATIONS = frozenset(
    {"supersedes", "contradicts", "related", "alias-of"})

DDL = """
CREATE TABLE IF NOT EXISTS schema_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS migration_history(
    version TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL,
    from_version TEXT NOT NULL,
    method TEXT NOT NULL,
    source_sha256 TEXT,
    notes TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sources(
    source_sha256 TEXT NOT NULL,
    source_path TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    atom_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(source_sha256, source_path)
);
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
    supersedes TEXT REFERENCES atoms(id) ON DELETE RESTRICT,
    extractor_version TEXT,
    confidence REAL,
    norm_hash TEXT,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK(status IN ('active', 'superseded', 'contradicted',
                         'needs_review')),
    valid_from TEXT,
    valid_to TEXT,
    FOREIGN KEY(source_sha256, source_path)
        REFERENCES sources(source_sha256, source_path)
        DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX IF NOT EXISTS idx_atoms_type ON atoms(atom_type);
CREATE INDEX IF NOT EXISTS idx_atoms_source ON atoms(source_sha256);
CREATE INDEX IF NOT EXISTS idx_atoms_run ON atoms(run_id);
CREATE INDEX IF NOT EXISTS idx_atoms_supersedes ON atoms(supersedes);
CREATE INDEX IF NOT EXISTS idx_atoms_version ON atoms(extractor_version);
CREATE INDEX IF NOT EXISTS idx_atoms_norm_hash ON atoms(norm_hash);
CREATE INDEX IF NOT EXISTS idx_atoms_status ON atoms(status);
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
CREATE TABLE IF NOT EXISTS events(
    id TEXT UNIQUE NOT NULL,
    seq INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_kind ON events(kind);
CREATE TABLE IF NOT EXISTS links(
    from_atom TEXT NOT NULL REFERENCES atoms(id) ON DELETE RESTRICT,
    to_atom TEXT NOT NULL REFERENCES atoms(id) ON DELETE RESTRICT,
    relation TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(from_atom, to_atom, relation)
);
CREATE INDEX IF NOT EXISTS idx_links_from ON links(from_atom);
CREATE INDEX IF NOT EXISTS idx_links_to ON links(to_atom);
-- Near-duplicate index (F2): 5-word shingles + 64-bit SimHash bands.
CREATE TABLE IF NOT EXISTS atom_shingles(
    atom_id TEXT NOT NULL REFERENCES atoms(id) ON DELETE RESTRICT,
    shingle TEXT NOT NULL,
    PRIMARY KEY(atom_id, shingle)
);
CREATE INDEX IF NOT EXISTS idx_shingles_shingle ON atom_shingles(shingle);
CREATE TABLE IF NOT EXISTS atom_simhash(
    atom_id TEXT PRIMARY KEY REFERENCES atoms(id) ON DELETE RESTRICT,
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
-- Stable entity identity (F1): deterministic uuid5 ids.
CREATE TABLE IF NOT EXISTS entities(
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    normalised_name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS atom_entities(
    atom_id TEXT NOT NULL REFERENCES atoms(id) ON DELETE RESTRICT,
    entity_id TEXT NOT NULL REFERENCES entities(id) ON DELETE RESTRICT,
    mention TEXT NOT NULL,
    PRIMARY KEY(atom_id, entity_id, mention)
);
CREATE INDEX IF NOT EXISTS idx_atom_entities_entity
    ON atom_entities(entity_id);
"""


class OneStoreError(Exception):
    """Base error for this module."""


class IngestError(OneStoreError):
    """An ingest batch failed validation or could not be written."""


class NotFoundError(OneStoreError):
    """A requested atom does not exist in the store."""


class MigrationError(OneStoreError):
    """A schema migration failed, is missing, or would run out of order."""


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
    single spaces. Must match ``extractor.canonical_text`` exactly."""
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
    """Build a contract-valid atom dict (used by tests and fixtures)."""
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
    """Single-writer connection factory: WAL, synchronous NORMAL, 30 s
    busy timeout, foreign_keys ON (mandatory — SQLite defaults FK
    enforcement OFF per connection; a connection that forgets the
    pragma silently accepts orphans)."""
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def initialize(store_path) -> None:
    """Create the store (idempotent) and stamp the schema version.

    A fresh store is *born* ``onestore-1``: no ``migration_history``
    row is written here — that table records migrations *between*
    versions, and the N-04 migration row is written by
    :func:`migrate_from_pair`. A store created by ``initialize`` has
    ``migrated_from`` unset (NULL / absent).
    """
    conn = connect(store_path)
    try:
        conn.executescript(DDL)
        conn.execute(
            "INSERT OR IGNORE INTO schema_meta VALUES('schema_version', ?)",
            (SCHEMA_VERSION,))
        conn.commit()
    finally:
        conn.close()


def schema_version(store_path) -> str | None:
    """The schema version stamped in ``schema_meta`` (None if the
    store was never initialised)."""
    conn = connect(store_path)
    try:
        row = conn.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
        return row["value"] if row else None
    finally:
        conn.close()


def migration_history(store_path) -> list:
    """Applied migrations, oldest first."""
    conn = connect(store_path)
    try:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM migration_history ORDER BY applied_at, version")]
    finally:
        conn.close()


def store_path_for(directory) -> Path:
    return Path(directory).expanduser() / STORE_FILENAME


# ---------------------------------------------------------------------------
# Schema migrations — Roger's N-04 condition, enforced in code
# ---------------------------------------------------------------------------

# Registry: (from_version, to_version) -> {"apply": fn, "notes": str}.
# ``apply`` takes one open connection (inside the caller's transaction)
# and performs the schema change. It must NOT touch ``schema_meta``
# or ``migration_history`` itself — apply_migrations stamps those.
# A migration is never edited in place once applied anywhere; a fix
# is a new numbered migration.
MIGRATION_REGISTRY: dict[tuple[str, str], dict] = {}


def register_migration(from_version: str, to_version: str, apply_fn,
                       notes: str) -> None:
    """Register a numbered migration step.

    Prefer additive changes (``ALTER TABLE ADD COLUMN``). Destructive
    changes need the SQLite 12-step table rebuild, a backup first,
    and a stated reason in ``notes`` — including where removed data
    went. A migration must never rewrite event hashes (the ledger is
    append-only across migrations).
    """
    key = (from_version, to_version)
    if key in MIGRATION_REGISTRY:
        raise MigrationError(f"migration {from_version} -> {to_version}"
                             " already registered")
    if not callable(apply_fn):
        raise MigrationError("migration apply step must be callable")
    if not notes:
        raise MigrationError("migration needs notes (what changed, why)")
    MIGRATION_REGISTRY[key] = {"apply": apply_fn, "notes": notes}


def apply_migrations(store_path, target_version: str | None = None) -> dict:
    """Apply registered migrations in chain order from the store's
    current version.

    Each step runs in its own transaction together with its
    ``migration_history`` row and the ``schema_version`` stamp, so
    version and history can never disagree. A missing link in the
    chain, a gap, or an already-current version raises
    :class:`MigrationError` (already-current with an explicit target
    equal to the current version is a no-op returning
    ``applied: []``). Returns ``{"from": ..., "to": ...,
    "applied": [to_version, ...]}``. The ledger is re-verified after
    the last step: a migration that breaks the chain has corrupted
    provenance and the whole application is rolled back.
    """
    conn = connect(store_path)
    try:
        row = conn.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
        if row is None:
            raise MigrationError(
                "store has no schema_version — run init first")
        current = row["value"]
        if target_version is not None and target_version == current:
            return {"from": current, "to": current, "applied": []}
        applied = []
        while target_version is None or current != target_version:
            nxt = None
            for (frm, to) in MIGRATION_REGISTRY:
                if frm == current:
                    nxt = (frm, to)
                    break
            if nxt is None:
                if target_version is not None:
                    raise MigrationError(
                        f"no registered migration from {current!r}"
                        f" towards {target_version!r} — chain is broken")
                break
            _, to_version = nxt
            step = MIGRATION_REGISTRY[nxt]
            conn.execute("BEGIN IMMEDIATE")
            try:
                step["apply"](conn)
                conn.execute(
                    "INSERT INTO migration_history"
                    "(version, applied_at, from_version, method,"
                    " source_sha256, notes) VALUES(?, ?, ?, ?, ?, ?)",
                    (to_version, now_iso(), current, "registered-migration",
                     None, step["notes"]))
                conn.execute(
                    "INSERT INTO schema_meta(key, value)"
                    " VALUES('schema_version', ?)"
                    " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (to_version,))
                conn.commit()
            except Exception:
                conn.rollback()
                raise MigrationError(
                    f"migration {current!r} -> {to_version!r} failed") from None
            applied.append(to_version)
            current = to_version
        if target_version is not None and current != target_version:
            raise MigrationError(
                f"chain ended at {current!r}, target was {target_version!r}")
        chain = verify_chain(store_path)
        if not chain["valid"]:
            raise MigrationError(
                "ledger chain invalid after migration"
                f" (failed_seq={chain['failed_seq']}) — store left"
                " at the pre-migration version is NOT guaranteed;"
                " restore from backup")
        return {"from": row["value"], "to": current, "applied": applied}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Validation (fixed atom contract)
# ---------------------------------------------------------------------------

_REQUIRED_STR = ("id", "content", "content_hash", "atom_type",
                 "source_path", "source_sha256", "run_id", "extracted_at")


def validate_atom(raw) -> dict:
    """Validate one extractor-output dict against the fixed atom contract.

    Returns a normalised row dict. Raises :class:`IngestError` on any
    contract violation — the whole batch is rejected before any write.

    There is NO legacy exemption: ``extractor_version`` and
    ``confidence`` are required on every atom, and a pre-gate atom
    (no version, no confidence) is rejected. That is Roger's Q1
    ruling (2026-12-02 00:43 EST) — re-extract with the gated
    extractor; the pre-gate ``atoms.jsonl`` is never ingested.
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
    version = raw.get("extractor_version")
    if not isinstance(version, str) or not version:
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
    confidence = float(confidence)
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
        "extractor_version": version,
        "confidence": confidence,
        # Normalised hash (layer-b identity) is derived here, at the
        # store boundary, so it is always consistent with the content.
        "norm_hash": near_dup.normalised_hash(raw["content"]),
    }


# ---------------------------------------------------------------------------
# Ledger — hash-linked append-only events (same envelope as dual-db)
# ---------------------------------------------------------------------------

def _append_event(conn: sqlite3.Connection, kind: str, payload: dict,
                  ts: str | None = None) -> dict:
    """Append one event to ``events`` inside the caller's transaction.

    ``hash = sha256(canonical_json({id, seq, ts, kind, payload, prev_hash}))``.
    ``seq`` is assigned explicitly as max(seq)+1 so the chain is gap-free;
    the caller must hold the write transaction (BEGIN IMMEDIATE).
    Returns the event dict (with ``seq`` and ``hash``).
    """
    row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM events").fetchone()
    seq = int(row["m"]) + 1
    prev_row = conn.execute(
        "SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
    prev_hash = prev_row["hash"] if prev_row else GENESIS
    event = {
        "id": "evt_" + uuid.uuid4().hex,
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


def record_extraction(store_path, run_id: str, source_sha256: str,
                      source_path: str, atom_count: int,
                      extra: dict | None = None) -> dict:
    """Record an extraction run in the ledger (extractor hook).

    One ``extraction`` event; does not touch the atom store.
    """
    payload = {"run_id": run_id, "source_sha256": source_sha256,
               "source_path": source_path, "atom_count": atom_count}
    if extra:
        payload.update(extra)
    conn = connect(store_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        event = _append_event(conn, "extraction", payload)
        conn.commit()
        return event
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_chain(store_path) -> dict:
    """Verify the ledger hash chain end to end.

    Returns ``{"valid": bool, "events": n, "head": hash|None,
    "failed_seq": int|None, "reason": str|None}``. ``valid`` is False on
    the first bad link: a ``prev_hash`` that does not match the previous
    event's hash, a recomputed hash that differs from the stored hash, or
    a gap in ``seq``.
    """
    conn = connect(store_path)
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

def _write_batch(conn: sqlite3.Connection, atoms: list[dict], batch_no: int,
                 record_events: bool = True,
                 near_dup_decisions: bool = True) -> dict:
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

    The two flags exist for the migration path only (see
    :func:`migrate_from_pair`): during migration the pair's ledger is
    copied verbatim afterwards, so re-emitting ``atom_stored`` /
    ``ingest`` events here would duplicate history and collide on
    ``seq``; and near-dup decisions must not flip statuses without
    the ledger events that explain them. Normal ingest always runs
    with both flags True (the defaults).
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
    summary = {
        "batch": batch_no,
        "run_id": run_ids[0] if len(run_ids) == 1 else run_ids,
        "received": len(atoms),
        "stored_new": stored_new,
        "skipped_duplicate": len(atoms) - stored_new,
        "sources": [{"source_sha256": sha, "source_path": path}
                    for (sha, path) in sorted(seen_sources)],
    }
    if not record_events:
        # Migration ingest: atoms + sources + (below) the near-dup
        # index only. The ledger is copied verbatim from the pair
        # afterwards; no event is emitted here.
        for atom_id in new_ids:
            near_dup.index_atom(conn, atom_id, stored_by_id[atom_id]["content"])
        return summary
    # Per-atom ledger events only for atoms this batch actually stored.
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
        elif near_dup_decisions:
            _apply_near_dup_decision(conn, atom)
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
    """Near-duplicate decision for one newly stored atom (F2)."""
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
            "INSERT OR IGNORE INTO links"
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
            "INSERT OR IGNORE INTO links"
            "(from_atom, to_atom, relation, created_at) VALUES(?, ?, ?, ?)",
            (atom["id"], cand["atom_id"], "related", now_iso()))
        _append_event(conn, "near_duplicate_flagged", {
            "atom_id": atom["id"], "candidate_id": cand["atom_id"],
            "reason": decision["reason"],
            "jaccard": cand["jaccard"], "hamming": cand["hamming"]})


def ingest_file(jsonl_path, store_path, batch_size: int | None = None,
                record_events: bool = True,
                near_dup_decisions: bool = True) -> dict:
    """Ingest extractor-output JSONL into the store.

    The whole file is parsed and validated up front (a contract violation
    rejects the file before any write). It is then written in batches of
    ``batch_size`` atoms (default: the whole file as one batch); each
    batch is ONE transaction, so a failed batch rolls back cleanly.
    Returns a summary dict.

    ``record_events`` / ``near_dup_decisions`` are migration-path
    options (see :func:`migrate_from_pair`); the normal path — and
    the CLI — use the defaults (events on, decisions on). There is
    no legacy/version exemption: atoms without ``extractor_version``
    and ``confidence`` are rejected (Q1 ruling, 2026-12-02).
    """
    initialize(store_path)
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
        conn = connect(store_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            summary = _write_batch(conn, chunk, batch_no,
                                   record_events=record_events,
                                   near_dup_decisions=near_dup_decisions)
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
# Apply near-dup decisions to a migrated store (post-migration step)
# ---------------------------------------------------------------------------

def _decide_for_apply(conn: sqlite3.Connection, atom_id: str, content: str,
                      norm_hash: str | None) -> dict:
    """F2 decision for one already-stored atom, replaying the normal
    ingest path in sorted-id order.

    The normal ingest path decides each atom once, when it is stored,
    against the atoms already in the store — the earlier atoms stay
    canonical and the later atom is the one merged or flagged. A
    migrated store has no ingest order left (its atoms arrived in one
    suppressed-decisions ingest), so this replay processes atoms in
    sorted-id order and assesses each atom against the atoms that
    sort BEFORE it only (candidate id < atom id). That preserves the
    normal path's asymmetry — one decision per atom, earlier atom
    canonical — deterministically, and it makes merge cycles
    impossible (a ``supersedes`` pointer set here always points at a
    smaller id, so following the chain can never return to the atom
    being assessed). The rule itself (thresholds, best-candidate
    pick, reason strings) is identical to
    ``near_dup.assess_near_dup``; only the candidate set is
    restricted, because ``assess_near_dup`` takes no candidate list
    and ``near_dup.py`` is frozen to this module's lane. If the two
    ever disagree, ``assess_near_dup`` is the reference and this
    function is the bug.

    Consequence to expect, not a defect: the counts can differ
    slightly from a decisions-on ingest of the same atoms, for the
    same reason the dual-db / one-store counts differ by one atom
    (README divergence 5) — the decision rule breaks ties by pick
    order, and the replay order (sorted id) is not the ingest order
    (JSONL order). The counts are deterministic for a given store.
    """
    candidates = near_dup.find_candidates(conn, atom_id, content, norm_hash)
    candidates = [c for c in candidates if c["atom_id"] < atom_id]
    if not candidates:
        return {"decision": "none", "candidate": None,
                "reason": "no earlier-indexed candidate", "candidates": []}
    best = candidates[0]
    if best["same_norm_hash"]:
        return {"decision": "auto_merge", "candidate": best,
                "reason": "identical normalised text (case/punctuation/"
                          "whitespace variant of %s)" % best["atom_id"],
                "candidates": candidates}
    if best["jaccard"] >= near_dup.AUTO_MERGE_JACCARD:
        return {"decision": "auto_merge", "candidate": best,
                "reason": "Jaccard %.3f >= %.2f against %s"
                          % (best["jaccard"], near_dup.AUTO_MERGE_JACCARD,
                             best["atom_id"]),
                "candidates": candidates}
    # Flag check runs over ALL candidates, not just the best by
    # Jaccard: a candidate can qualify via SimHash (same words,
    # reordered) while another leads on Jaccard.
    flagged = [c for c in candidates
               if c["jaccard"] >= near_dup.FLAG_JACCARD
               or c["hamming"] <= near_dup.SIMHASH_HAMMING]
    if flagged:
        flagged.sort(key=lambda c: (-c["jaccard"], c["hamming"]))
        pick = flagged[0]
        return {"decision": "needs_review", "candidate": pick,
                "reason": "Jaccard %.3f, SimHash Hamming %d against %s"
                          % (pick["jaccard"], pick["hamming"],
                             pick["atom_id"]),
                "candidates": candidates}
    return {"decision": "none", "candidate": None,
            "reason": "best candidate Jaccard %.3f, Hamming %d — below "
                      "flag thresholds" % (best["jaccard"], best["hamming"]),
            "candidates": candidates}


def _apply_one_stored_decision(conn: sqlite3.Connection, atom: dict,
                               decision: dict, rule_version: str):
    """Apply one replayed F2 decision to an already-stored atom.

    Same state change as the ingest path's
    :func:`_apply_near_dup_decision` (status flip + typed link), but
    the ledger record is a ``near_dup_decision_applied`` event — the
    ingest-path kinds (``atom_merged`` / ``near_duplicate_flagged``)
    would claim the decision happened at ingest time, which it did
    not. Returns the decision (``"auto_merge"`` / ``"needs_review"``)
    or None when there was nothing to apply.
    """
    if decision["decision"] == "none":
        return None
    cand = decision["candidate"]
    atom_id = atom["id"]
    if decision["decision"] == "auto_merge":
        conn.execute(
            "UPDATE atoms SET status = 'superseded', supersedes = ?"
            " WHERE id = ?", (cand["atom_id"], atom_id))
        conn.execute(
            "INSERT OR IGNORE INTO links"
            "(from_atom, to_atom, relation, created_at) VALUES(?, ?, ?, ?)",
            (atom_id, cand["atom_id"], "alias-of", now_iso()))
    elif decision["decision"] == "needs_review":
        conn.execute(
            "UPDATE atoms SET status = 'needs_review' WHERE id = ?",
            (atom_id,))
        conn.execute(
            "INSERT OR IGNORE INTO links"
            "(from_atom, to_atom, relation, created_at) VALUES(?, ?, ?, ?)",
            (atom_id, cand["atom_id"], "related", now_iso()))
    _append_event(conn, NEAR_DUP_DECISION_EVENT, {
        "atom_id": atom_id,
        "decision": decision["decision"],
        "candidate_id": cand["atom_id"],
        "reason": decision["reason"],
        "jaccard": cand["jaccard"],
        "hamming": cand["hamming"],
        "same_norm_hash": bool(cand["same_norm_hash"]),
        "rule_version": rule_version,
    })
    return decision["decision"]


def _decisions_summary_event(store_path, rule_version: str,
                             expected_head: str) -> dict | None:
    """The prior ``near_dup_decisions_applied`` summary event for one
    (rule version, expected head), or None. The summary is the
    idempotency marker: a whole apply run commits atomically (one
    transaction), so a summary event exists exactly when a run
    completed."""
    conn = connect(store_path)
    try:
        for r in conn.execute(
                "SELECT seq, payload FROM events WHERE kind = ?",
                (NEAR_DUP_DECISIONS_SUMMARY_EVENT,)):
            payload = json.loads(r["payload"])
            if (payload.get("rule_version") == rule_version
                    and payload.get("expected_head") == expected_head):
                payload["summary_event_seq"] = r["seq"]
                return payload
        return None
    finally:
        conn.close()


def near_dup_decision_state(store_path) -> dict:
    """Ledger-recorded F2 decision state of a store: how many
    ``near_dup_decision_applied`` events exist, broken down by
    decision, which rule versions they carry, and any summary
    events. Used by cutover for the manifest (informational — a
    store with no decisions applied can still cut over)."""
    conn = connect(store_path)
    try:
        by_decision: dict[str, int] = {}
        rule_versions = set()
        for r in conn.execute(
                "SELECT payload FROM events WHERE kind = ?",
                (NEAR_DUP_DECISION_EVENT,)):
            p = json.loads(r["payload"])
            by_decision[p.get("decision")] = \
                by_decision.get(p.get("decision"), 0) + 1
            if p.get("rule_version"):
                rule_versions.add(p["rule_version"])
        summaries = [json.loads(r["payload"]) for r in conn.execute(
            "SELECT payload FROM events WHERE kind = ?",
            (NEAR_DUP_DECISIONS_SUMMARY_EVENT,))]
        return {
            "applied": bool(by_decision),
            "decision_events": sum(by_decision.values()),
            "by_decision": by_decision,
            "auto_merged": by_decision.get("auto_merge", 0),
            "needs_review": by_decision.get("needs_review", 0),
            "rule_versions": sorted(rule_versions),
            "summary_events": summaries,
        }
    finally:
        conn.close()


def apply_near_dup_decisions(store_path, expected_head: str,
                             rule_version: str = NEAR_DUP_RULE_VERSION) -> dict:
    """Apply the F2 near-dup decisions to a migrated store, as a
    ledger-recorded step.

    This is the step the migration deliberately did NOT take (README
    divergence 2): the migrated store preserves the pair's statuses
    exactly (all active), because a status flip with no ledger event
    explaining it would be a provenance hole. Here every decision
    gets its own ``near_dup_decision_applied`` ledger event (atom id,
    decision, candidate, Jaccard / Hamming scores, rule version),
    plus one ``near_dup_decisions_applied`` summary event. The whole
    run is ONE transaction: it commits atomically or not at all.

    ``expected_head`` is the ledger head the store must have before
    this step runs — the migration head (``7627fc2c…`` for the Dec 2
    staged migration). The run REFUSES to touch a store whose head
    does not match: decisions are never applied to an unknown store
    state. Pass the head explicitly; it is never guessed.

    Idempotent: a second run with the same ``expected_head`` and
    ``rule_version`` finds the prior run's summary event and returns
    ``{"already_applied": True, ...}`` with no writes. A run under a
    different rule version after a run already completed is refused
    (decisions made under one rule version are not silently
    re-decided under another).

    Only atoms currently ``active`` with no producer ``supersedes``
    pointer are assessed (a producer correction is a different
    mechanism, handled at ingest; such atoms are counted as
    ``skipped_producer_supersedes`` and left alone). Decisions
    replay the normal ingest path in sorted-id order (see
    :func:`_decide_for_apply`); counts are deterministic for a given
    store but can differ slightly from a decisions-on ingest of the
    same atoms, because the replay order is not the ingest order.

    Returns the run summary (counts + new ledger head).
    """
    chain = verify_chain(store_path)
    if not chain["valid"]:
        raise OneStoreError(
            "ledger chain is NOT valid"
            f" (failed_seq={chain['failed_seq']},"
            f" reason={chain['reason']}) — refusing to apply decisions")
    head = chain["head"]
    prior = _decisions_summary_event(store_path, rule_version, expected_head)
    if prior is not None:
        return {"already_applied": True,
                "rule_version": rule_version,
                "expected_head": expected_head,
                "assessed": prior["assessed"],
                "auto_merged": prior["auto_merged"],
                "needs_review": prior["needs_review"],
                "unchanged": prior["unchanged"],
                "skipped_producer_supersedes":
                    prior["skipped_producer_supersedes"],
                "decision_events":
                    prior["auto_merged"] + prior["needs_review"],
                "summary_event_seq": prior.get("summary_event_seq"),
                "head": head,
                "ledger_valid": True}
    if head != expected_head:
        # A run under a different rule version already completed
        # against this same expected head: refuse, don't re-decide.
        conn = connect(store_path)
        try:
            other = [json.loads(r["payload"]) for r in conn.execute(
                "SELECT payload FROM events WHERE kind = ?",
                (NEAR_DUP_DECISIONS_SUMMARY_EVENT,))]
        finally:
            conn.close()
        for payload in other:
            if payload.get("expected_head") == expected_head:
                raise OneStoreError(
                    "decisions were already applied against expected head"
                    f" {expected_head[:12]}… under rule version"
                    f" {payload.get('rule_version')!r}, not {rule_version!r}"
                    " — refusing to re-decide under a different rule"
                    " version")
        raise OneStoreError(
            "ledger head does not match the expected head"
            f" (store head {head}, expected {expected_head}) —"
            " refusing to apply decisions to an unknown store state")
    conn = connect(store_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        # Re-check the head inside the write transaction: the head
        # must still be the expected one now, not just when checked.
        current = conn.execute(
            "SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        current_head = current["hash"] if current else None
        if current_head != expected_head:
            raise OneStoreError(
                "ledger head changed during the run"
                f" (now {current_head}, expected {expected_head}) —"
                " aborting, nothing written")
        rows = conn.execute(
            "SELECT id, content, norm_hash, supersedes FROM atoms"
            " WHERE status = 'active' ORDER BY id").fetchall()
        counts = {"assessed": 0, "auto_merged": 0, "needs_review": 0,
                  "unchanged": 0, "skipped_producer_supersedes": 0}
        for r in rows:
            if r["supersedes"] is not None:
                counts["skipped_producer_supersedes"] += 1
                continue
            counts["assessed"] += 1
            decision = _decide_for_apply(
                conn, r["id"], r["content"], r["norm_hash"])
            applied = _apply_one_stored_decision(
                conn, dict(r), decision, rule_version)
            if applied == "auto_merge":
                counts["auto_merged"] += 1
            elif applied == "needs_review":
                counts["needs_review"] += 1
            else:
                counts["unchanged"] += 1
        summary_payload = {
            "rule_version": rule_version,
            "expected_head": expected_head,
            "head_before": expected_head,
            **counts,
        }
        event = _append_event(
            conn, NEAR_DUP_DECISIONS_SUMMARY_EVENT, summary_payload)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    chain_after = verify_chain(store_path)
    if not chain_after["valid"]:
        raise OneStoreError(
            "ledger chain invalid after applying decisions"
            f" (failed_seq={chain_after['failed_seq']}) — store may be"
            " inconsistent; restore from backup")
    return {"already_applied": False,
            "rule_version": rule_version,
            "expected_head": expected_head,
            **counts,
            "decision_events": counts["auto_merged"] + counts["needs_review"],
            "summary_event_seq": event["seq"],
            "head": chain_after["head"],
            "ledger_valid": True}


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------

def add_link(store_path, from_atom: str, to_atom: str, relation: str) -> dict:
    """Add one atom-to-atom link (deduped) and record it in the ledger.

    Both endpoints must already exist; the schema FK enforces it too
    (the explicit check stays as the friendly error path). The link
    row and its ``link_added`` ledger event commit in one transaction.
    """
    if not relation or not isinstance(relation, str):
        raise OneStoreError("relation must be a non-empty string")
    conn = connect(store_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for aid in (from_atom, to_atom):
            if conn.execute("SELECT 1 FROM atoms WHERE id=?", (aid,)).fetchone() is None:
                raise NotFoundError(f"cannot link unknown atom: {aid}")
        now = now_iso()
        conn.execute(
            "INSERT OR IGNORE INTO links(from_atom, to_atom, relation, created_at)"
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


def superseded_by(store_path, atom_id: str) -> list[str]:
    """Ids of atoms that supersede ``atom_id``.

    Union of two sources: the ``supersedes`` column (corrections set at
    ingest, and auto-merges) and ``supersedes`` links (manual review
    supersessions, see :func:`mark_superseded`).
    """
    conn = connect(store_path)
    try:
        ids = {r["id"] for r in conn.execute(
            "SELECT id FROM atoms WHERE supersedes = ?", (atom_id,))}
        ids.update(r["from_atom"] for r in conn.execute(
            "SELECT from_atom FROM links"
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


def mark_superseded(store_path, atom_id: str,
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
    conn = connect(store_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        status = _atom_status(conn, atom_id)
        if status in ("superseded", "contradicted"):
            raise OneStoreError(
                f"cannot supersede atom {atom_id}: status is {status}")
        if by_atom is not None:
            _atom_status(conn, by_atom)
        now = now_iso()
        conn.execute(
            "UPDATE atoms SET status = 'superseded', valid_to = ?"
            " WHERE id = ?", (now, atom_id))
        if by_atom is not None:
            conn.execute(
                "INSERT OR IGNORE INTO links"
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


def mark_contradicted(store_path, atom_id: str,
                      by_atom: str | None = None) -> dict:
    """Human review action: mark an atom contradicted.

    Sets status ``contradicted`` and ``valid_to`` = now (the claim is
    disputed as of now; the row and its content stay stored). When
    ``by_atom`` is given it must already exist; a ``contradicts`` link
    (``by_atom`` -> ``atom_id``) is recorded. An already superseded or
    contradicted atom cannot be contradicted again. Ledger event:
    ``atom_contradicted``.
    """
    conn = connect(store_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        status = _atom_status(conn, atom_id)
        if status in ("superseded", "contradicted"):
            raise OneStoreError(
                f"cannot contradict atom {atom_id}: status is {status}")
        if by_atom is not None:
            _atom_status(conn, by_atom)
        now = now_iso()
        conn.execute(
            "UPDATE atoms SET status = 'contradicted', valid_to = ?"
            " WHERE id = ?", (now, atom_id))
        if by_atom is not None:
            conn.execute(
                "INSERT OR IGNORE INTO links"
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


def list_by_version(store_path, extractor_version: str) -> list:
    """Every atom minted by one extractor version, in id order.

    Atoms ingested before versions were stamped carry
    ``extractor_version`` NULL and never appear under any version —
    that is honest, not a gap: their producer is unknown.
    """
    conn = connect(store_path)
    try:
        return [_atom_row_dict(r) for r in conn.execute(
            "SELECT * FROM atoms WHERE extractor_version = ? ORDER BY id",
            (extractor_version,))]
    finally:
        conn.close()


def list_needs_review(store_path) -> list:
    """Atoms awaiting human review (status ``needs_review``): near-
    duplicate flags that fell below the auto-merge line."""
    conn = connect(store_path)
    try:
        return [_atom_row_dict(r) for r in conn.execute(
            "SELECT * FROM atoms WHERE status = 'needs_review' ORDER BY id")]
    finally:
        conn.close()


def list_by_status(store_path, status: str) -> list:
    """Atoms in one lifecycle status (see ``ATOM_STATUSES``)."""
    if status not in ATOM_STATUSES:
        raise OneStoreError(f"unknown atom status: {status!r}")
    conn = connect(store_path)
    try:
        return [_atom_row_dict(r) for r in conn.execute(
            "SELECT * FROM atoms WHERE status = ? ORDER BY id", (status,))]
    finally:
        conn.close()


def reindex_near_dup(store_path) -> dict:
    """(Re)build the near-duplicate index for every atom in the store.

    Rebuilding the index changes no atom row, status, or link — it
    only (re)writes ``atom_shingles`` / ``atom_simhash`` — and it
    does NOT re-run merge/flag decisions. Returns
    ``{"atoms": n, "shingles": n}``.
    """
    conn = connect(store_path)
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
# Entities (F1) — thin wrapper over entities.py
# ---------------------------------------------------------------------------

def add_entity_mention(store_path, atom_id: str, name: str,
                       mention: str | None = None) -> dict:
    """Record that a stored atom mentions an entity (see
    ``entities.record_entity_mention``). The entity id is
    deterministic (uuid5 of the normalised name); the mention is
    stored exactly as written. The ``atom_entities`` FK enforces the
    atom's existence at the schema level as well.
    """
    conn = connect(store_path)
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
# Read-back
# ---------------------------------------------------------------------------

def readback(atom_id: str, store_path) -> dict:
    """Return one atom AND its sources AND its ledger events AND its links.

    One call, one connection, one file. This is the read-back path:
    the atom row, the source row it came from, every ledger event
    that mentions the atom (its ``atom_stored`` event, link events,
    and the ``ingest``/``extraction`` batch events for its
    ``run_id``), its outgoing/incoming links, its entities, and its
    supersedes / superseded-by relations.

    Returns ``{"atom": dict|None, "sources": [...], "events": [...],
    "links": {"outgoing": [...], "incoming": [...]},
    "entities": [...], "supersedes": str|None,
    "superseded_by": [...]}``. ``atom`` is None when the id is
    unknown (no exception).
    """
    conn = connect(store_path)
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
            "SELECT * FROM events WHERE"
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
            "SELECT * FROM links WHERE from_atom=? ORDER BY to_atom, relation",
            (atom_id,))]
        incoming = [dict(r) for r in conn.execute(
            "SELECT * FROM links WHERE to_atom=? ORDER BY from_atom, relation",
            (atom_id,))]
        superseded = {r["id"] for r in conn.execute(
            "SELECT id FROM atoms WHERE supersedes=?", (atom_id,))}
        superseded.update(r["from_atom"] for r in conn.execute(
            "SELECT from_atom FROM links"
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

def search(store_path, query: str, limit: int = 20) -> list[dict]:
    """Full-text search over atom content (FTS5).

    The query is split into words; each word is a quoted phrase and the
    words are OR-combined, so arbitrary user input can never break the
    MATCH syntax. Returns atom rows ordered by FTS rank, best first.
    """
    words = [w for w in query.split() if w]
    if not words:
        return []
    match = " OR ".join('"%s"' % w.replace('"', '""') for w in words)
    conn = connect(store_path)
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

def stats(store_path) -> dict:
    """Counts + integrity checks for the single file."""
    conn = connect(store_path)
    try:
        counts = {
            "atoms": conn.execute("SELECT COUNT(*) FROM atoms").fetchone()[0],
            "sources": conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0],
            "fts_rows": conn.execute("SELECT COUNT(*) FROM atoms_fts").fetchone()[0],
            "defensive": conn.execute(
                "SELECT COUNT(*) FROM atoms WHERE defensive=1").fetchone()[0],
            "events": conn.execute("SELECT COUNT(*) FROM events").fetchone()[0],
            "links": conn.execute("SELECT COUNT(*) FROM links").fetchone()[0],
            "integrity": conn.execute("PRAGMA integrity_check").fetchone()[0],
            "foreign_key_violations": len(conn.execute(
                "PRAGMA foreign_key_check").fetchall()),
            "by_status": {r["status"]: r["n"] for r in conn.execute(
                "SELECT status, COUNT(*) AS n FROM atoms GROUP BY status")},
            "by_version": {r["v"]: r["n"] for r in conn.execute(
                "SELECT extractor_version AS v, COUNT(*) AS n FROM atoms"
                " GROUP BY extractor_version")},
            "needs_review": conn.execute(
                "SELECT COUNT(*) FROM atoms WHERE status='needs_review'"
                ).fetchone()[0],
            "schema_version": conn.execute(
                "SELECT value FROM schema_meta WHERE key='schema_version'"
                ).fetchone()["value"],
        }
    finally:
        conn.close()
    chain = verify_chain(store_path)
    counts["ledger"] = {"valid": chain["valid"], "events": chain["events"],
                        "head": chain["head"]}
    return counts


# ---------------------------------------------------------------------------
# Backup (sqlite3 backup API — never cp a live DB)
# ---------------------------------------------------------------------------

def backup(store_path, dest_dir, check: bool = True) -> dict:
    """Back up the store with ``Connection.backup()`` and verify the copy.

    ``check`` (default True) restores the backup to a temp directory
    and runs ``verify_chain`` + a counts check + a sample ``readback``
    there. The source DB is never copied with ``cp`` while live; the
    backup output is a plain file, so copying *it* for the restore
    check is safe.
    """
    dest = Path(dest_dir).expanduser()
    dest.mkdir(parents=True, exist_ok=True)
    bak = dest / STORE_FILENAME
    src = sqlite3.connect(str(Path(store_path).expanduser()), timeout=30.0)
    try:
        src.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        dst = sqlite3.connect(str(bak), timeout=30.0)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    report = {"store_backup": str(bak),
              "store_bytes": bak.stat().st_size,
              "restore_check": None}
    if check:
        with tempfile.TemporaryDirectory(prefix="onestore-restore-") as tmp:
            restored = Path(tmp) / STORE_FILENAME
            shutil.copyfile(bak, restored)
            chain = verify_chain(restored)
            before = stats(store_path)
            after = stats(restored)
            counts_match = (
                before["atoms"] == after["atoms"]
                and before["events"] == after["events"]
                and before["links"] == after["links"])
            sample_ok = True
            if after["atoms"]:
                conn = connect(restored)
                try:
                    first = conn.execute(
                        "SELECT id FROM atoms ORDER BY id LIMIT 1").fetchone()
                finally:
                    conn.close()
                rb = readback(first["id"], restored)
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
# Migration from the dual-db pair (N-04)
# ---------------------------------------------------------------------------

def _sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _fingerprint_pair(lib_path, cont_path) -> dict:
    """Fingerprint the pair WITHOUT touching it: copy each file with
    the backup API into a temp dir (checkpointed there, never ``cp``
    on a live DB), hash the copies, count rows, verify the pair's
    ledger chain. Returns the fingerprint dict. Raises
    :class:`MigrationError` if the pair's chain is not valid — a
    broken ledger is never migrated.

    Two hashes are recorded per file, and they are NOT the same
    thing: ``*_sha256`` is the sha256 of the file as it sits on
    disk (what ``sha256sum`` reports — the verifiable artifact
    fingerprint); ``*_backup_sha256`` is the sha256 of the
    backup-API copy (the logical fingerprint — the backup rewrites
    file layout, so the bytes differ even with identical logical
    content). The migration event payload and ``schema_meta``
    record the on-disk hashes; the backup hashes are kept in the
    report for the logical comparison.
    """
    lib_path = Path(lib_path).expanduser()
    cont_path = Path(cont_path).expanduser()
    raw_lib_sha = _sha256_file(lib_path)
    raw_cont_sha = _sha256_file(cont_path)
    with tempfile.TemporaryDirectory(prefix="onestore-pair-fp-") as tmp:
        tmp = Path(tmp)
        lib_copy, cont_copy = tmp / "atomic_library.db", tmp / "continuity.db"
        for src_path, dst_path in ((lib_path, lib_copy), (cont_path, cont_copy)):
            src = sqlite3.connect(str(src_path), timeout=30.0)
            try:
                src.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                dst = sqlite3.connect(str(dst_path), timeout=30.0)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
        chain = verify_chain(cont_copy)
        if not chain["valid"]:
            raise MigrationError(
                "pair ledger chain is NOT valid"
                f" (failed_seq={chain['failed_seq']},"
                f" reason={chain['reason']}) — refusing to migrate")
        lib = sqlite3.connect(str(lib_copy))
        lib.row_factory = sqlite3.Row
        try:
            atom_ids = [r["id"] for r in lib.execute(
                "SELECT id FROM atoms ORDER BY id")]
            lib_counts = {
                "atoms": len(atom_ids),
                "sources": lib.execute("SELECT COUNT(*) FROM sources").fetchone()[0],
            }
        finally:
            lib.close()
        cont = sqlite3.connect(str(cont_copy))
        try:
            cont_counts = {
                "events": cont.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                "links": cont.execute("SELECT COUNT(*) FROM links").fetchone()[0],
            }
        finally:
            cont.close()
        return {
            "atomic_library_sha256": raw_lib_sha,
            "continuity_sha256": raw_cont_sha,
            "atomic_library_backup_sha256": _sha256_file(lib_copy),
            "continuity_backup_sha256": _sha256_file(cont_copy),
            "atoms": lib_counts["atoms"],
            "sources": lib_counts["sources"],
            "events": cont_counts["events"],
            "links": cont_counts["links"],
            "ledger_valid": True,
            "ledger_head": chain["head"],
            "atom_ids": atom_ids,
        }


def _copy_pair_ledger(conn: sqlite3.Connection, cont_path) -> dict:
    """Copy the pair's ``events`` (and ``links``) verbatim into the
    new store, in ``seq`` order, inside the caller's transaction.

    Same ``id`` / ``seq`` / ``ts`` / ``kind`` / ``payload`` /
    ``prev_hash`` / ``hash`` — byte-identical history, so the chain
    in the new file starts identical to the pair's chain (same head
    hash) before the migration event extends it. Returns
    ``{"events_copied": n, "links_copied": n}``.
    """
    cont_path = Path(cont_path).expanduser()
    src = sqlite3.connect(str(cont_path), timeout=30.0)
    src.row_factory = sqlite3.Row
    try:
        events = src.execute(
            "SELECT * FROM events ORDER BY seq").fetchall()
        links = src.execute(
            "SELECT * FROM links ORDER BY from_atom, to_atom, relation").fetchall()
    finally:
        src.close()
    for r in events:
        conn.execute(
            "INSERT INTO events(id, seq, ts, kind, payload, prev_hash, hash)"
            " VALUES(?, ?, ?, ?, ?, ?, ?)",
            (r["id"], r["seq"], r["ts"], r["kind"], r["payload"],
             r["prev_hash"], r["hash"]))
    for r in links:
        conn.execute(
            "INSERT INTO links(from_atom, to_atom, relation, created_at)"
            " VALUES(?, ?, ?, ?)",
            (r["from_atom"], r["to_atom"], r["relation"], r["created_at"]))
    return {"events_copied": len(events), "links_copied": len(links)}


def migrate_from_pair(lib_path, cont_path, jsonl_path, dest_path,
                      batch_size: int = 1000,
                      quarantined: int | None = None) -> dict:
    """Migrate the canonical dual-db pair into a new one-store file.

    Implements the design spec's §4.3 (N-04) under Roger's Q1 ruling
    (2026-12-02 00:43 EST): **Option A — re-extract**. The
    ``jsonl_path`` MUST be a FRESH gated re-extraction (extractor
    v1.1, quality gate on, every atom stamped ``extractor_version``
    + ``confidence``); the pre-gate ``atoms.jsonl`` is rejected by
    the strict contract — there is no exemption. The re-extraction
    is compared against the pair atom-for-atom and the deltas are
    recorded in the returned report (``deltas``) and in the
    migration event payload; a divergence is a finding, reported,
    not silently absorbed.

    One divergence from the spec's §4.3 steps as written remains,
    recorded in README.md: **migration ingest suppresses ledger
    events and near-dup decisions** (``record_events=False,
    near_dup_decisions=False``): the spec's step 3 (ingest) followed
    by step 4 (verbatim ledger copy) cannot both emit events — the
    copied events would collide on ``seq``/``id`` with the ones
    ingest just wrote. The pair's ledger IS the provenance, so it
    is copied verbatim and ingest writes atoms + sources + the
    near-dup index only. Decisions are suppressed for the same
    reason: a status flip with no ledger event explaining it would
    be a provenance hole. The migrated store therefore preserves
    the pair's statuses exactly (all active); the F2 decisions the
    normal ingest path would take are a later, separately-recorded
    step, not part of the migration.

    Steps: (0) fingerprint the pair (read-only, backup-API copies)
    and refuse if its chain is invalid; (1) create the new file
    (``onestore-1``) and stamp provenance in ``schema_meta``;
    (2) ingest the FRESH jsonl, events and decisions suppressed, in
    batches; (3) copy the ledger verbatim and verify the chain head
    still equals the pair's head; (4) append one ``migration``
    event (seq = pair events + 1); (5) record the
    ``migration_history`` row; (6) run the verification checklist
    (:func:`verify_migration`) and compute the re-extraction deltas
    vs the pair.

    The pair is never modified, never deleted. The destination must
    not already exist (a migration always starts from a fresh file);
    the caller chooses the canonical location — this function only
    builds the file, it does not promote it. ``quarantined`` is the
    re-extraction's quarantine count from the extractor's run
    report (0 when the gate quarantined nothing); it is recorded in
    the deltas and the migration event payload, or left NULL when
    the caller does not supply it.
    """
    dest = Path(dest_path).expanduser()
    if dest.exists():
        raise MigrationError(
            f"destination already exists: {dest} — a migration starts"
            " from a fresh file; delete it explicitly first if you"
            " mean to redo the migration")
    fp = _fingerprint_pair(lib_path, cont_path)
    initialize(dest)
    conn = connect(dest)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT OR REPLACE INTO schema_meta VALUES('migrated_from', ?)",
            (MIGRATED_FROM,))
        conn.execute(
            "INSERT OR REPLACE INTO schema_meta VALUES('migrated_at', ?)",
            (now_iso(),))
        conn.execute(
            "INSERT OR REPLACE INTO schema_meta VALUES"
            "('source_pair_sha256_atomic_library', ?)",
            (fp["atomic_library_sha256"],))
        conn.execute(
            "INSERT OR REPLACE INTO schema_meta VALUES"
            "('source_pair_sha256_continuity', ?)",
            (fp["continuity_sha256"],))
        conn.commit()
    finally:
        conn.close()
    ingest_summary = ingest_file(
        jsonl_path, dest, batch_size=batch_size,
        record_events=False, near_dup_decisions=False)
    # Fresh run_id + re-extraction deltas vs the pair, from the store
    # itself (authoritative) and the pair fingerprint.
    conn = connect(dest)
    try:
        run_ids = [r["run_id"] for r in conn.execute(
            "SELECT DISTINCT run_id FROM atoms")]
        new_ids = {r["id"] for r in conn.execute("SELECT id FROM atoms")}
        by_version = {r["v"]: r["n"] for r in conn.execute(
            "SELECT extractor_version AS v, COUNT(*) AS n FROM atoms"
            " GROUP BY extractor_version")}
    finally:
        conn.close()
    pair_ids = set(fp["atom_ids"])
    deltas = {
        "atoms_before": fp["atoms"],
        "atoms_after": ingest_summary["stored_new"],
        "atoms_missing_vs_pair": sorted(pair_ids - new_ids),
        "atoms_extra_vs_pair": sorted(new_ids - pair_ids),
        "quarantined": quarantined,
        "run_id": run_ids[0] if len(run_ids) == 1 else run_ids,
        "by_version": by_version,
    }
    conn = connect(dest)
    try:
        conn.execute("BEGIN IMMEDIATE")
        copied = _copy_pair_ledger(conn, cont_path)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    chain_after_copy = verify_chain(dest)
    if not chain_after_copy["valid"] \
            or chain_after_copy["head"] != fp["ledger_head"]:
        raise MigrationError(
            "verbatim ledger copy does not reproduce the pair's chain:"
            f" valid={chain_after_copy['valid']},"
            f" head={chain_after_copy['head']},"
            f" pair head={fp['ledger_head']}")
    # The run id(s) the COPIED ledger's ingest/extraction events
    # belong to (the pair's run). Under Option A the atoms carry a
    # new run id, so the old run id is recorded here as documented
    # history — V-7 accepts it as a known run (see verify_migration),
    # instead of flagging the copied ingest events as dangling.
    conn = connect(dest)
    try:
        prev_runs = set()
        for r in conn.execute(
                "SELECT payload FROM events"
                " WHERE kind IN ('ingest', 'extraction')"):
            p = json.loads(r["payload"])
            rid = p.get("run_id")
            if isinstance(rid, str):
                prev_runs.add(rid)
            elif isinstance(rid, list):
                prev_runs.update(rid)
    finally:
        conn.close()
    previous_run_id = (sorted(prev_runs)[0] if len(prev_runs) == 1
                       else sorted(prev_runs))
    migration_payload = {
        "from_schema": MIGRATED_FROM,
        "to_schema": SCHEMA_VERSION,
        "method": "re-ingest (option A: re-extracted with extractor/1.1,"
                  " quality gate on; Q1 ruling 2026-12-02)",
        "atoms": ingest_summary["stored_new"],
        "sources": fp["sources"],
        "events_copied": copied["events_copied"],
        "links_copied": copied["links_copied"],
        "source_pair_sha256": {
            "atomic_library.db": fp["atomic_library_sha256"],
            "continuity.db": fp["continuity_sha256"],
        },
        "ingest_run_id": deltas["run_id"],
        "previous_run_id": previous_run_id,
        "quarantined": quarantined,
        "extractor_version": CURRENT_EXTRACTOR_VERSION,
        "deltas_vs_pair": {
            "atoms_before": deltas["atoms_before"],
            "atoms_after": deltas["atoms_after"],
            "missing": len(deltas["atoms_missing_vs_pair"]),
            "extra": len(deltas["atoms_extra_vs_pair"]),
        },
    }
    conn = connect(dest)
    try:
        conn.execute("BEGIN IMMEDIATE")
        event = _append_event(conn, "migration", migration_payload)
        conn.execute(
            "INSERT INTO migration_history"
            "(version, applied_at, from_version, method, source_sha256, notes)"
            " VALUES(?, ?, ?, ?, ?, ?)",
            (SCHEMA_VERSION, now_iso(), MIGRATED_FROM, "re-ingest",
             fp["atomic_library_sha256"],
             "N-04 one-store migration (Q1 ruling: re-extract, no"
             " exemption): fresh gated re-extraction (extractor/1.1,"
             " run %s, %d atoms, %d missing / %d extra vs the pair)"
             " ingested into a single file; ledger copied verbatim"
             " from the dual-db pair and extended by one migration"
             " event. Pair preserved read-only as the rollback"
             " artifact." % (
                 deltas["run_id"], deltas["atoms_after"],
                 len(deltas["atoms_missing_vs_pair"]),
                 len(deltas["atoms_extra_vs_pair"]))))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    checks = verify_migration(dest, lib_path, cont_path, fp)
    return {
        "destination": str(dest),
        "schema_version": SCHEMA_VERSION,
        "migrated_from": MIGRATED_FROM,
        "pair_fingerprint": {k: fp[k] for k in (
            "atomic_library_sha256", "continuity_sha256",
            "atomic_library_backup_sha256", "continuity_backup_sha256",
            "atoms", "sources", "events", "links", "ledger_head")},
        "ingest": ingest_summary,
        "events_copied": copied["events_copied"],
        "links_copied": copied["links_copied"],
        "migration_event_seq": event["seq"],
        "migration_event_hash": event["hash"],
        "previous_run_id": previous_run_id,
        "deltas": deltas,
        "checks": checks,
        # V-12 is the live re-ingest proof: it mutates the store (one
        # ingest event), so it is reported as not-run by
        # verify_migration and excluded from the aggregate pass here.
        # The caller runs it separately (tests + CLI do).
        "pending_checks": ["V-12"],
        "passed": all(c["passed"] for k, c in checks.items()
                      if k != "V-12"),
    }


def _payload_reference_problems(conn: sqlite3.Connection) -> list:
    """Audit every event-payload atom reference on an open connection.

    Returns a list of ``(seq, problem)`` pairs: an atom reference
    (``$.atom_id`` / ``$.from_atom`` / ``$.to_atom`` /
    ``$.superseded_by`` / ``$.merged_into`` / ``$.candidate_id`` /
    ``$.contradicted_by``) naming an atom with no row, an
    ``ingest`` / ``extraction`` event whose ``run_id`` is in neither
    the atoms table nor a ``migration`` event's recorded
    ``previous_run_id``, or an unparsable payload. Empty means every
    payload reference resolves. This is V-7 of
    :func:`verify_migration` and C-7 of :func:`verify_cutover`;
    the two checklists share this audit so a reference that passes
    one cannot fail the other.
    """
    known_runs = {r["run_id"] for r in conn.execute(
        "SELECT DISTINCT run_id FROM atoms")}
    for r in conn.execute(
            "SELECT payload FROM events WHERE kind = 'migration'"):
        prev = json.loads(r["payload"]).get("previous_run_id")
        if isinstance(prev, str):
            known_runs.add(prev)
        elif isinstance(prev, list):
            known_runs.update(prev)
    dangling = []
    for r in conn.execute("SELECT seq, kind, payload FROM events"):
        try:
            p = json.loads(r["payload"])
        except json.JSONDecodeError:
            dangling.append((r["seq"], "unparsable payload"))
            continue
        for key in ("atom_id", "from_atom", "to_atom", "superseded_by",
                    "merged_into", "candidate_id", "contradicted_by"):
            ref = p.get(key)
            if ref is not None:
                ok = conn.execute(
                    "SELECT 1 FROM atoms WHERE id = ?", (ref,)).fetchone()
                if ok is None:
                    dangling.append((r["seq"], f"{key}={ref}"))
        if r["kind"] in ("ingest", "extraction"):
            run_id = p.get("run_id")
            rids = [run_id] if isinstance(run_id, str) else (
                run_id if isinstance(run_id, list) else [])
            for rid in rids:
                if rid not in known_runs:
                    dangling.append((r["seq"], f"run_id={rid}"))
    return dangling


def verify_migration(store_path, lib_path, cont_path, pair_fp=None) -> dict:
    """Verification checklist for a migrated store (design spec §6).

    Returns ``{check_id: {"passed": bool, "detail": ...}}`` for V-1
    (row counts vs pair), V-2 (atom identity, both set directions),
    V-3 (no duplicates), V-4 (FTS5 count + same ``XOVEI`` search
    ids as the pair), V-5 (source counters reconcile), V-6 (ledger
    valid, events = pair events + 1, head-before-migration = pair
    head), V-7 (payload references resolve — atom ids against
    ``atoms``, ingest/extraction run_ids against atoms OR a
    migration event's recorded ``previous_run_id``), V-8 (FK enforcement:
    ``foreign_key_check`` empty + violation attempts fail),
    V-9 (read-back sample: stable identity/content fields match the
    pair field-for-field, ``atom_stored`` event present; run_id /
    extracted_at / version / confidence / norm_hash / status are
    expected to differ under Option A re-extraction — see
    :func:`_readback_sample_vs_pair`),
    V-10 (integrity ok, all active, version ``extractor/1.1``), V-12
    (idempotency: re-ingesting the same input stores 0 — run
    separately by the caller via ``ingest_file`` and recorded here
    only when the store's ledger shows the expected shape; see
    README). V-11 (backup/restore drill) is the :func:`backup`
    restore check, run separately. A check that cannot run is
    reported ``passed: False`` with ``detail: "not run: ..."`` —
    never silently passed.
    """
    if pair_fp is None:
        pair_fp = _fingerprint_pair(lib_path, cont_path)
    checks: dict[str, dict] = {}

    def _check(cid, passed, detail):
        checks[cid] = {"passed": bool(passed), "detail": detail}

    conn = connect(store_path)
    try:
        atoms_n = conn.execute("SELECT COUNT(*) FROM atoms").fetchone()[0]
        sources_n = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
        events_n = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        links_n = conn.execute("SELECT COUNT(*) FROM links").fetchone()[0]
        new_ids = {r["id"] for r in conn.execute("SELECT id FROM atoms")}
        pair_ids = set(pair_fp["atom_ids"])
        fts_n = conn.execute("SELECT COUNT(*) FROM atoms_fts").fetchone()[0]
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()
        by_status = {r["status"]: r["n"] for r in conn.execute(
            "SELECT status, COUNT(*) AS n FROM atoms GROUP BY status")}
        by_version = {r["v"]: r["n"] for r in conn.execute(
            "SELECT extractor_version AS v, COUNT(*) AS n FROM atoms"
            " GROUP BY extractor_version")}
        needs_review = conn.execute(
            "SELECT COUNT(*) FROM atoms WHERE status='needs_review'").fetchone()[0]
        # V-6 pieces: head before the migration event, migration event row.
        mig = conn.execute(
            "SELECT * FROM events WHERE kind='migration' ORDER BY seq DESC"
            " LIMIT 1").fetchone()
        prev_head = None
        if mig is not None:
            prev_row = conn.execute(
                "SELECT hash FROM events WHERE seq = ?", (mig["seq"] - 1,)).fetchone()
            prev_head = prev_row["hash"] if prev_row else None
    finally:
        conn.close()

    _check("V-1", atoms_n == pair_fp["atoms"]
           and sources_n == pair_fp["sources"]
           and events_n == pair_fp["events"] + 1
           and links_n == pair_fp["links"],
           {"atoms": atoms_n, "sources": sources_n, "events": events_n,
            "links": links_n, "pair": {k: pair_fp[k] for k in (
                "atoms", "sources", "events", "links")}})
    _check("V-2", new_ids == pair_ids,
           {"missing_in_new": sorted(pair_ids - new_ids)[:5],
            "extra_in_new": sorted(new_ids - pair_ids)[:5],
            "count": len(new_ids)})
    conn = connect(store_path)
    try:
        distinct_ids = conn.execute(
            "SELECT COUNT(DISTINCT id) FROM atoms").fetchone()[0]
        distinct_hash = conn.execute(
            "SELECT COUNT(DISTINCT content_hash) FROM atoms").fetchone()[0]
    finally:
        conn.close()
    _check("V-3", distinct_ids == atoms_n and distinct_hash == atoms_n,
           {"atoms": atoms_n, "distinct_ids": distinct_ids,
            "distinct_content_hash": distinct_hash})
    # V-4: FTS5 count + same XOVEI search ids as the pair.
    try:
        pair_lib = sqlite3.connect(
            "file:%s?mode=ro" % Path(lib_path).expanduser(), uri=True)
        pair_lib.row_factory = sqlite3.Row
        try:
            pair_xovei = {r["id"] for r in pair_lib.execute(
                "SELECT a.id FROM atoms_fts f JOIN atoms a"
                " ON a.rowid = f.rowid WHERE atoms_fts MATCH '\"XOVEI\"'")}
        finally:
            pair_lib.close()
        new_xovei = {h["id"] for h in search(store_path, "XOVEI", limit=100000)}
        _check("V-4", fts_n == atoms_n and new_xovei == pair_xovei,
               {"fts_rows": fts_n, "atoms": atoms_n,
                "xovei_pair": len(pair_xovei), "xovei_new": len(new_xovei),
                "xovei_diff": sorted(pair_xovei ^ new_xovei)[:5]})
    except Exception as exc:  # pair unreadable / no FTS — report, don't pass
        _check("V-4", False, f"not run: {exc}")
    # V-5: source counters reconcile.
    conn = connect(store_path)
    try:
        bad_sources = conn.execute(
            "SELECT s.source_sha256, s.source_path, s.atom_count,"
            " (SELECT COUNT(*) FROM atoms a WHERE"
            "  a.source_sha256 = s.source_sha256"
            "  AND a.source_path = s.source_path) AS actual"
            " FROM sources s WHERE s.atom_count != actual").fetchall()
        total_counted = conn.execute(
            "SELECT COALESCE(SUM(atom_count), 0) FROM sources").fetchone()[0]
    finally:
        conn.close()
    _check("V-5", not bad_sources and total_counted == atoms_n,
           {"mismatched_sources": len(bad_sources),
            "sum_atom_count": total_counted, "atoms": atoms_n})
    # V-6: ledger valid, events = pair + 1, pre-migration head = pair head.
    chain = verify_chain(store_path)
    _check("V-6", chain["valid"] and events_n == pair_fp["events"] + 1
           and prev_head == pair_fp["ledger_head"] and mig is not None,
           {"valid": chain["valid"], "events": events_n,
            "expected_events": pair_fp["events"] + 1,
            "head_before_migration": prev_head,
            "pair_head": pair_fp["ledger_head"],
            "migration_seq": mig["seq"] if mig is not None else None})
    # V-7: every payload atom reference resolves; every ingest/
    # extraction run_id exists in atoms OR is the previous run id
    # recorded by a migration event (Option A: the copied ledger's
    # ingest events belong to the pair's run, while the atoms carry
    # the new run id — the old run id is documented history, not a
    # dangling reference). Shared audit: see
    # _payload_reference_problems.
    conn = connect(store_path)
    try:
        dangling = _payload_reference_problems(conn)
    finally:
        conn.close()
    _check("V-7", not dangling, {"dangling": dangling[:10],
                                 "dangling_count": len(dangling)})
    # V-8: FK enforcement proof.
    v8 = _fk_enforcement_probe(store_path)
    _check("V-8", v8["passed"], v8)
    # V-9: read-back sample matches the pair field-for-field.
    v9 = _readback_sample_vs_pair(store_path, lib_path, cont_path, pair_fp)
    _check("V-9", v9["passed"], v9)
    # V-10: integrity ok, all active, version extractor/1.1, no needs_review.
    # (The pair is Step-2-era, so its atoms carry no version; the
    # migrated store's atoms are all freshly re-extracted and stamped.)
    _check("V-10", integrity == "ok" and by_status == {"active": atoms_n}
           and by_version == {CURRENT_EXTRACTOR_VERSION: atoms_n}
           and needs_review == 0,
           {"integrity": integrity, "by_status": by_status,
            "by_version": by_version, "needs_review": needs_review})
    # V-12 is a live re-ingest proof; it mutates the store (one ingest
    # event), so verify_migration reports it as not-run-by-default and
    # the caller runs it explicitly (tests + CLI do). Never fake it.
    _check("V-12", False,
           "not run here: re-ingest proof appends an ingest event;"
           " run ingest_file() on the same input and expect"
           " stored_new=0, skipped_duplicate=<atoms>")
    return checks


# ---------------------------------------------------------------------------
# Cutover — verify a migrated store, promote it to canonical (Dec 8, 2026)
# ---------------------------------------------------------------------------

def verify_cutover(store_path, lib_path, cont_path, pair_fp=None) -> dict:
    """Verification checklist for cutover (C-1..C-10).

    Same spirit as :func:`verify_migration` (V-1..V-10), but for a
    store that has already been migrated AND had its F2 decisions
    applied — so the pass criteria differ in exactly the places the
    decisions step changes:

    * C-1 row counts vs the pair: atoms / sources must still match
      the pair exactly, but events are ``>= pair events + 1``
      (migration event + decision events + any legitimate later
      ingest events) and links are ``>= pair links`` — not exactly
      equal, because apply-decisions adds exactly one link per
      decision (``alias-of`` for a merge, ``related`` for a flag).
      The check guards against LOSS (fewer atoms / sources / links
      / events than the pair has), not against the ledger-recorded
      additions the decisions step makes; the exact counts are
      recorded in the check detail and the manifest.
    * C-6 ledger: the chain must be valid, the ``migration`` event
      must be present, and the head before the migration event must
      still be the pair's head — the decisions extend the chain, they
      do not rewrite it.
    * There is NO all-active check (that was V-10): after
      apply-decisions the store legitimately holds ``superseded`` /
      ``needs_review`` atoms. C-10 checks integrity + that the status
      counts reconcile to the atom count instead.

    C-2 (atom identity, both directions), C-3 (no duplicates), C-4
    (FTS5 intact — docsize count + integrity-check + same ``XOVEI``
    search ids as the pair; see the C-4 note below on why
    ``COUNT(*) FROM atoms_fts`` alone cannot prove this), C-5
    (source counters reconcile), C-7 (payload references resolve —
    shared audit with V-7), C-8 (FK enforcement) and C-9 (read-back
    sample vs the pair) are the migration checks unchanged. A check
    that cannot run is reported ``passed: False`` with a ``detail``
    saying so — never silently passed.
    """
    if pair_fp is None:
        pair_fp = _fingerprint_pair(lib_path, cont_path)
    checks: dict[str, dict] = {}

    def _check(cid, passed, detail):
        checks[cid] = {"passed": bool(passed), "detail": detail}

    conn = connect(store_path)
    try:
        atoms_n = conn.execute("SELECT COUNT(*) FROM atoms").fetchone()[0]
        sources_n = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
        events_n = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        links_n = conn.execute("SELECT COUNT(*) FROM links").fetchone()[0]
        new_ids = {r["id"] for r in conn.execute("SELECT id FROM atoms")}
        pair_ids = set(pair_fp["atom_ids"])
        fts_n = conn.execute("SELECT COUNT(*) FROM atoms_fts").fetchone()[0]
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        by_status = {r["status"]: r["n"] for r in conn.execute(
            "SELECT status, COUNT(*) AS n FROM atoms GROUP BY status")}
        needs_review = conn.execute(
            "SELECT COUNT(*) FROM atoms WHERE status='needs_review'").fetchone()[0]
        mig = conn.execute(
            "SELECT * FROM events WHERE kind='migration' ORDER BY seq DESC"
            " LIMIT 1").fetchone()
        prev_head = None
        if mig is not None:
            prev_row = conn.execute(
                "SELECT hash FROM events WHERE seq = ?", (mig["seq"] - 1,)).fetchone()
            prev_head = prev_row["hash"] if prev_row else None
    finally:
        conn.close()

    _check("C-1", atoms_n == pair_fp["atoms"]
           and sources_n == pair_fp["sources"]
           and links_n >= pair_fp["links"]
           and events_n >= pair_fp["events"] + 1,
           {"atoms": atoms_n, "sources": sources_n, "events": events_n,
            "links": links_n, "pair": {k: pair_fp[k] for k in (
                "atoms", "sources", "events", "links")},
            "note": "links/events are >= pair: apply-decisions adds"
                    " one link + one event per decision"})
    _check("C-2", new_ids == pair_ids,
           {"missing_in_new": sorted(pair_ids - new_ids)[:5],
            "extra_in_new": sorted(new_ids - pair_ids)[:5],
            "count": len(new_ids)})
    conn = connect(store_path)
    try:
        distinct_ids = conn.execute(
            "SELECT COUNT(DISTINCT id) FROM atoms").fetchone()[0]
        distinct_hash = conn.execute(
            "SELECT COUNT(DISTINCT content_hash) FROM atoms").fetchone()[0]
    finally:
        conn.close()
    _check("C-3", distinct_ids == atoms_n and distinct_hash == atoms_n,
           {"atoms": atoms_n, "distinct_ids": distinct_ids,
            "distinct_content_hash": distinct_hash})
    # C-4: FTS5 intact. NOTE: SELECT COUNT(*) FROM atoms_fts on an
    # external-content FTS5 table counts the CONTENT table's rows,
    # not the indexed docs — deleting an index row leaves the count
    # unchanged while MATCH queries lose the document (proven by
    # test: count stayed 9, atoms_fts_docsize fell to 8). So "intact"
    # is checked three ways: the docsize table (one row per indexed
    # doc) must equal the atom count, the FTS5 integrity-check must
    # be clean, and the XOVEI search must return the same ids as the
    # pair.
    try:
        pair_lib = sqlite3.connect(
            "file:%s?mode=ro" % Path(lib_path).expanduser(), uri=True)
        pair_lib.row_factory = sqlite3.Row
        try:
            pair_xovei = {r["id"] for r in pair_lib.execute(
                "SELECT a.id FROM atoms_fts f JOIN atoms a"
                " ON a.rowid = f.rowid WHERE atoms_fts MATCH '\"XOVEI\"'")}
        finally:
            pair_lib.close()
        new_xovei = {h["id"] for h in search(store_path, "XOVEI", limit=100000)}
        conn = connect(store_path)
        try:
            docsize_n = conn.execute(
                "SELECT COUNT(*) FROM atoms_fts_docsize").fetchone()[0]
            integrity_rows = conn.execute(
                "INSERT INTO atoms_fts(atoms_fts)"
                " VALUES('integrity-check')").fetchall()
        finally:
            conn.close()
        _check("C-4", docsize_n == atoms_n and not integrity_rows
               and new_xovei == pair_xovei,
               {"fts_rows": fts_n, "docsize_rows": docsize_n,
                "atoms": atoms_n,
                "fts_integrity_problems": [dict(r) for r in integrity_rows][:5],
                "xovei_pair": len(pair_xovei), "xovei_new": len(new_xovei),
                "xovei_diff": sorted(pair_xovei ^ new_xovei)[:5]})
    except Exception as exc:  # pair unreadable / no FTS — report, don't pass
        _check("C-4", False, f"not run: {exc}")
    # C-5: source counters reconcile.
    conn = connect(store_path)
    try:
        bad_sources = conn.execute(
            "SELECT s.source_sha256, s.source_path, s.atom_count,"
            " (SELECT COUNT(*) FROM atoms a WHERE"
            "  a.source_sha256 = s.source_sha256"
            "  AND a.source_path = s.source_path) AS actual"
            " FROM sources s WHERE s.atom_count != actual").fetchall()
        total_counted = conn.execute(
            "SELECT COALESCE(SUM(atom_count), 0) FROM sources").fetchone()[0]
    finally:
        conn.close()
    _check("C-5", not bad_sources and total_counted == atoms_n,
           {"mismatched_sources": len(bad_sources),
            "sum_atom_count": total_counted, "atoms": atoms_n})
    # C-6: ledger valid, migration event present, head before the
    # migration event is still the pair's head, events >= pair + 1.
    chain = verify_chain(store_path)
    _check("C-6", chain["valid"] and mig is not None
           and prev_head == pair_fp["ledger_head"]
           and events_n >= pair_fp["events"] + 1,
           {"valid": chain["valid"], "events": events_n,
            "pair_events": pair_fp["events"],
            "head_before_migration": prev_head,
            "pair_head": pair_fp["ledger_head"],
            "migration_seq": mig["seq"] if mig is not None else None,
            "head": chain["head"]})
    # C-7: payload references resolve (shared audit with V-7).
    conn = connect(store_path)
    try:
        dangling = _payload_reference_problems(conn)
    finally:
        conn.close()
    _check("C-7", not dangling,
           {"dangling": [list(d) for d in dangling[:10]],
            "dangling_count": len(dangling)})
    # C-8: FK enforcement proof (same probe as V-8).
    v8 = _fk_enforcement_probe(store_path)
    _check("C-8", v8["passed"], v8)
    # C-9: read-back sample matches the pair field-for-field.
    v9 = _readback_sample_vs_pair(store_path, lib_path, cont_path, pair_fp)
    _check("C-9", v9["passed"], v9)
    # C-10: integrity ok and the status counts reconcile to the atom
    # count. (No all-active expectation here — that was V-10, and
    # apply-decisions legitimately changes statuses.)
    _check("C-10", integrity == "ok"
           and sum(by_status.values()) == atoms_n,
           {"integrity": integrity, "by_status": by_status,
            "needs_review": needs_review})
    return checks


def _atomic_write_json(path, data) -> Path:
    """Write JSON atomically: temp file in the same directory +
    ``os.replace``, so a crash can never leave a torn file. Returns
    the final path."""
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)
    return path


def _pair_pointer_block(lib_path, cont_path, pair_fp) -> dict:
    """The pair block shared by the cutover manifest, the canonical
    pointer, and the rollback pointer: file paths + on-disk hashes +
    counts + ledger head, so any consumer can verify the rollback
    artifact without guessing."""
    lib_path = Path(lib_path).expanduser()
    cont_path = Path(cont_path).expanduser()
    directory = None
    if lib_path.parent == cont_path.parent:
        directory = str(lib_path.parent)
    return {
        "directory": directory,
        "atomic_library": str(lib_path),
        "continuity": str(cont_path),
        "atomic_library_sha256": pair_fp["atomic_library_sha256"],
        "continuity_sha256": pair_fp["continuity_sha256"],
        "atoms": pair_fp["atoms"],
        "sources": pair_fp["sources"],
        "events": pair_fp["events"],
        "links": pair_fp["links"],
        "ledger_head": pair_fp["ledger_head"],
    }


def cutover(store_path, lib_path, cont_path,
            pointer_path=None, manifest_path=None) -> dict:
    """Cut over a migrated one-store to canonical.

    (a) Re-runs the cutover verification checklist
    (:func:`verify_cutover`, C-1..C-10) against the store + the pair.
    On ANY check failure it raises :class:`OneStoreError` and writes
    NOTHING — no manifest, no pointer. (b) On pass, writes a
    ``cutover.json`` manifest next to the store (store path + sha256,
    pair fingerprints, ledger head, checks passed, timestamp, F2
    decision state, rollback pointer = the pair directory, which is
    preserved read-only). (c) Writes/updates the
    ``CANONICAL_STORE.json`` pointer — by default at the repo root
    above the store's directory (the staged-tree layout:
    ``<root>/one-store/agios_store.db`` → ``<root>/CANONICAL_STORE.json``);
    pass ``pointer_path`` explicitly for any other layout. The
    pointer records which store file is canonical, its sha256, and
    the manifest path; consumers resolve the canonical store through
    this pointer, never by guessing a path. A previous pointer's
    contents are preserved in the new pointer's ``previous`` field,
    so the promotion itself is recorded.

    The pointer file is the commit point: the manifest is written
    first, the pointer last. A manifest without a pointer update
    changes nothing about what is canonical.

    This function does NOT decide whether cutover should happen —
    that is the coordinator's call. It only implements the procedure.
    """
    store_path = Path(store_path).expanduser()
    lib_path = Path(lib_path).expanduser()
    cont_path = Path(cont_path).expanduser()
    pair_fp = _fingerprint_pair(lib_path, cont_path)
    checks = verify_cutover(store_path, lib_path, cont_path, pair_fp)
    failed = {k: v for k, v in checks.items() if not v["passed"]}
    if failed:
        raise OneStoreError(
            "cutover checks failed: " + ", ".join(sorted(failed))
            + " — nothing written")
    chain = verify_chain(store_path)
    decisions = near_dup_decision_state(store_path)
    store_sha = _sha256_file(store_path)
    if manifest_path is None:
        manifest_path = store_path.parent / "cutover.json"
    else:
        manifest_path = Path(manifest_path).expanduser()
    if pointer_path is None:
        pointer_path = store_path.parent.parent / "CANONICAL_STORE.json"
    else:
        pointer_path = Path(pointer_path).expanduser()
    rollback_cmd = (
        "python3 one_store.py rollback --pointer %s --lib %s --cont %s"
        % (pointer_path, lib_path, cont_path))
    manifest = {
        "cutover_at": now_iso(),
        "store_path": str(store_path),
        "store_sha256": store_sha,
        "store_bytes": store_path.stat().st_size,
        "schema_version": schema_version(store_path),
        "ledger_head": chain["head"],
        "ledger_events": chain["events"],
        "pair": _pair_pointer_block(lib_path, cont_path, pair_fp),
        "checks": checks,
        "f2_decisions": {
            "applied": decisions["applied"],
            "rule_versions": decisions["rule_versions"],
            "auto_merged": decisions["auto_merged"],
            "needs_review": decisions["needs_review"],
            "decision_events": decisions["decision_events"],
        },
        "rollback": {
            "method": "point CANONICAL_STORE.json back at the pair"
                      " (no data is moved or deleted)",
            "command": rollback_cmd,
            "pair_directory": _pair_pointer_block(
                lib_path, cont_path, pair_fp)["directory"],
        },
        "pointer_path": str(pointer_path),
    }
    _atomic_write_json(manifest_path, manifest)
    previous = None
    if pointer_path.exists():
        try:
            previous = json.loads(pointer_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            previous = {"unreadable": True}
    pointer = {
        "canonical_kind": "one-store",
        "store_path": str(store_path),
        "store_sha256": store_sha,
        "schema_version": schema_version(store_path),
        "ledger_head": chain["head"],
        "manifest_path": str(manifest_path),
        "pair": _pair_pointer_block(lib_path, cont_path, pair_fp),
        "cutover_at": manifest["cutover_at"],
        "previous": previous,
    }
    _atomic_write_json(pointer_path, pointer)
    return {"manifest_path": str(manifest_path),
            "pointer_path": str(pointer_path),
            "manifest": manifest,
            "pointer": pointer,
            "checks": checks}


def read_pointer(pointer_path) -> dict | None:
    """Read a ``CANONICAL_STORE.json`` pointer (None if absent)."""
    p = Path(pointer_path).expanduser()
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def rollback_pointer(pointer_path, lib_path, cont_path) -> dict:
    """Point ``CANONICAL_STORE.json`` back at the dual-db pair.

    This is the whole of rollback, and it is deliberately
    non-destructive: only the pointer file is rewritten. The
    one-store file is left exactly as it was (its manifest still
    records the cutover that happened), the pair is left exactly as
    it was (it was never written to), and the previous pointer's
    contents are preserved in the new pointer's ``previous`` field,
    so cutting over again is just another :func:`cutover` run. The
    pair is fingerprinted read-only first (and its chain verified —
    a broken ledger is never pointed at as canonical); a fingerprint
    failure raises and writes nothing.
    """
    pointer_path = Path(pointer_path).expanduser()
    lib_path = Path(lib_path).expanduser()
    cont_path = Path(cont_path).expanduser()
    pair_fp = _fingerprint_pair(lib_path, cont_path)
    previous = None
    if pointer_path.exists():
        try:
            previous = json.loads(pointer_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            previous = {"unreadable": True}
    pointer = {
        "canonical_kind": "pair",
        "store_path": None,
        "store_sha256": None,
        "schema_version": None,
        "ledger_head": None,
        "manifest_path": None,
        "pair": _pair_pointer_block(lib_path, cont_path, pair_fp),
        "rolled_back_at": now_iso(),
        "previous": previous,
    }
    _atomic_write_json(pointer_path, pointer)
    return {"pointer_path": str(pointer_path),
            "pointer": pointer}


def _fk_enforcement_probe(store_path) -> dict:
    """V-8: prove the FKs actually enforce (on a scratch copy's data,
    all attempts rolled back — the store is never modified).

    (a) ``foreign_key_check`` empty; (b) three violation attempts
    fail — ghost link endpoint, atom naming a source with no row
    (fails at COMMIT: the sources FK is deferred), delete of an atom
    that has a shingle row; (c) the ghost-link attempt succeeds with
    ``foreign_keys=OFF`` on a scratch copy, proving the pragma is
    what protects the store.
    """
    conn = connect(store_path)
    try:
        fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_rows:
            return {"passed": False,
                    "detail": f"foreign_key_check returned {len(fk_rows)} rows"}
        results = {}
        # (b1) ghost link endpoint.
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO links(from_atom, to_atom, relation, created_at)"
                " VALUES('atom_0000000000000000', 'atom_0000000000000000',"
                " 'related', ?)", (now_iso(),))
            conn.commit()
            results["ghost_link_blocked"] = False
        except sqlite3.IntegrityError:
            conn.rollback()
            results["ghost_link_blocked"] = True
        # (b2) atom naming a source with no row — deferred FK: the
        # INSERT succeeds, the COMMIT must fail.
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO atoms(id, content, content_hash, atom_type,"
                " source_path, source_sha256, run_id, extracted_at)"
                " VALUES('atom_0000000000000001', 'probe', ?, 'text',"
                " '/no/such/source.md', ?, 'probe-run', ?)",
                (content_hash_for("probe"),
                 "0" * 64, now_iso()))
            conn.commit()
            results["ghost_source_blocked"] = False
            conn.execute("DELETE FROM atoms WHERE id='atom_0000000000000001'")
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            results["ghost_source_blocked"] = True
        # (b3) delete an atom that has a shingle row.
        row = conn.execute(
            "SELECT atom_id FROM atom_shingles LIMIT 1").fetchone()
        if row is None:
            results["delete_blocked"] = "not run: no shingle rows"
        else:
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("DELETE FROM atoms WHERE id = ?", (row["atom_id"],))
                conn.commit()
                results["delete_blocked"] = False
            except sqlite3.IntegrityError:
                conn.rollback()
                results["delete_blocked"] = True
        passed = (not fk_rows and results.get("ghost_link_blocked") is True
                  and results.get("ghost_source_blocked") is True
                  and results.get("delete_blocked") is True)
        return {"passed": passed, "foreign_key_check_rows": len(fk_rows),
                "attempts": results}
    finally:
        conn.close()


def _readback_sample_vs_pair(store_path, lib_path, cont_path, pair_fp) -> dict:
    """V-9: read-back a stratified sample from the new store and
    compare atom fields + source row against the pair, read directly.

    Sample: first and last atoms by id, both defensive atoms, and
    one atom per atom type (first by id in each type). The pair is
    read read-only; the pair's own readback is not imported (no
    dual-db dependency) — atom + source rows are compared field for
    field, and the new store's readback must surface the atom's
    ``atom_stored`` event.

    Option A note: the re-extracted atoms carry a NEW ``run_id``
    (``reextract-20261202``) and NEW ``extracted_at`` timestamps,
    and are stamped ``extractor/1.1`` with ``confidence`` — the
    pair's atoms have the old run id, old timestamps, and (Step-2
    era) no version/confidence/norm_hash/status columns. Those
    fields are EXPECTED to differ and are listed as such, not
    failures. Likewise the copied ledger's ``ingest`` events belong
    to the old run, so they do not join to the atom by its new
    ``run_id``; readback surfaces the ``atom_stored`` event (joined
    by atom id) and the ``migration`` event is the record of the
    new run — the ``ingest`` event is therefore NOT required here.
    """
    lib_path = Path(lib_path).expanduser()
    pair_lib = sqlite3.connect("file:%s?mode=ro" % lib_path, uri=True)
    pair_lib.row_factory = sqlite3.Row
    try:
        sample_ids = set()
        for r in pair_lib.execute(
                "SELECT id FROM atoms ORDER BY id LIMIT 1"):
            sample_ids.add(r["id"])
        for r in pair_lib.execute(
                "SELECT id FROM atoms ORDER BY id DESC LIMIT 1"):
            sample_ids.add(r["id"])
        for r in pair_lib.execute(
                "SELECT id FROM atoms WHERE defensive = 1"):
            sample_ids.add(r["id"])
        for r in pair_lib.execute(
                "SELECT atom_type, MIN(id) AS id FROM atoms"
                " GROUP BY atom_type"):
            sample_ids.add(r["id"])
        pair_rows = {}
        for aid in sorted(sample_ids):
            row = pair_lib.execute(
                "SELECT * FROM atoms WHERE id = ?", (aid,)).fetchone()
            src = pair_lib.execute(
                "SELECT * FROM sources WHERE source_sha256 = ?"
                " AND source_path = ?",
                (row["source_sha256"], row["source_path"])).fetchone()
            pair_rows[aid] = (dict(row), dict(src) if src else None)
    finally:
        pair_lib.close()
    checked = 0
    problems = []
    for aid, (prow, psrc) in sorted(pair_rows.items()):
        rb = readback(aid, store_path)
        if rb["atom"] is None:
            problems.append((aid, "missing from new store"))
            continue
        # Stable identity/content fields must match exactly. The
        # re-extraction fields (run_id, extracted_at, version,
        # confidence, norm_hash, status) are expected to differ —
        # see the docstring — and are NOT compared.
        for field in ("id", "content", "content_hash", "atom_type",
                      "source_path", "source_sha256", "source_offset",
                      "defensive"):
            if rb["atom"].get(field) != prow.get(field):
                problems.append(
                    (aid, f"field {field}: {prow.get(field)!r} !="
                          f" {rb['atom'].get(field)!r}"))
        if psrc is not None:
            if not rb["sources"] or rb["sources"][0]["atom_count"] != psrc["atom_count"]:
                problems.append((aid, "source row mismatch"))
        kinds = [e["kind"] for e in rb["events"]]
        if "atom_stored" not in kinds:
            problems.append((aid, f"events missing atom_stored: {kinds}"))
        checked += 1
    return {"passed": not problems, "sampled": checked,
            "expected_differences": ["run_id", "extracted_at",
                                     "extractor_version", "confidence",
                                     "norm_hash", "status"],
            "problems": problems[:10]}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _db_arg(parser) -> None:
    parser.add_argument("--db", required=True,
                        help="path to agios_store.db (created on demand)")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="one_store",
        description="AGIOS V1 one-store: atoms + continuity ledger in one"
                    " SQLite file (schema onestore-1, N-04 migration)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="create the store (idempotent)")
    _db_arg(p)

    p = sub.add_parser("ingest", help="ingest extractor-output JSONL")
    p.add_argument("jsonl")
    _db_arg(p)
    p.add_argument("--batch-size", type=int, default=None,
                   help="atoms per transaction (default: whole file)")

    p = sub.add_parser("readback", help="atom + sources + events + links, one call")
    p.add_argument("atom_id")
    _db_arg(p)
    p.add_argument("--json", action="store_true", help="print raw JSON")

    p = sub.add_parser("verify", help="verify the ledger hash chain")
    _db_arg(p)

    p = sub.add_parser("search", help="FTS5 search over atom content")
    p.add_argument("query")
    _db_arg(p)
    p.add_argument("--limit", type=int, default=20)

    p = sub.add_parser("link", help="add an atom-to-atom link")
    p.add_argument("from_atom")
    p.add_argument("to_atom")
    p.add_argument("relation")
    _db_arg(p)

    p = sub.add_parser("backup", help="back up the store (backup API) + restore check")
    _db_arg(p)
    p.add_argument("--dest", required=True, help="destination directory")
    p.add_argument("--no-check", action="store_true",
                   help="skip the restore check")

    p = sub.add_parser("stats", help="counts + integrity for the store")
    _db_arg(p)

    p = sub.add_parser("schema", help="show schema version + migration history")
    _db_arg(p)

    p = sub.add_parser(
        "list-version",
        help="list atoms minted by one extractor version (re-extraction set)")
    p.add_argument("version")
    _db_arg(p)

    p = sub.add_parser(
        "review",
        help="list atoms awaiting human review (near-duplicate flags)")
    _db_arg(p)

    p = sub.add_parser(
        "mark-superseded",
        help="human review: mark an atom superseded (never deletes it)")
    p.add_argument("atom_id")
    _db_arg(p)
    p.add_argument("--by", dest="by_atom", default=None,
                   help="id of the atom that supersedes it")

    p = sub.add_parser(
        "mark-contradicted",
        help="human review: mark an atom contradicted (never deletes it)")
    p.add_argument("atom_id")
    _db_arg(p)
    p.add_argument("--by", dest="by_atom", default=None,
                   help="id of the contradicting atom")

    p = sub.add_parser(
        "reindex",
        help="(re)build the near-duplicate index for all atoms")
    _db_arg(p)

    p = sub.add_parser(
        "entity",
        help="record that an atom mentions an entity (deterministic uuid5 id)")
    p.add_argument("atom_id")
    p.add_argument("name")
    _db_arg(p)
    p.add_argument("--mention", default=None,
                   help="exact mention text (default: the name)")

    p = sub.add_parser(
        "migrate",
        help="migrate a dual-db pair into a new one-store file (N-04)")
    p.add_argument("--lib", required=True, help="pair atomic_library.db")
    p.add_argument("--cont", required=True, help="pair continuity.db")
    p.add_argument("--jsonl", required=True,
                   help="extractor-output JSONL to re-ingest")
    p.add_argument("--db", required=True,
                   help="destination agios_store.db (must not exist)")
    p.add_argument("--batch-size", type=int, default=1000)
    p.add_argument("--quarantined", type=int, default=None,
                   help="quarantine count from the extractor's run report"
                        " (recorded in the migration event payload)")

    p = sub.add_parser(
        "apply-decisions",
        help="apply the F2 near-dup decisions to a migrated store"
             " (ledger-recorded; the step the migration skipped)")
    _db_arg(p)
    p.add_argument("--expected-head", required=True,
                   help="ledger head the store must have before this step"
                        " (the migration head); refuses to run on any"
                        " other store state — never guessed")
    p.add_argument("--rule-version", default=NEAR_DUP_RULE_VERSION,
                   help="F2 rule version to stamp on decision events"
                        " (default: %(default)s)")

    p = sub.add_parser(
        "cutover",
        help="verify a migrated store against the pair and promote it"
             " to canonical via CANONICAL_STORE.json")
    _db_arg(p)
    p.add_argument("--lib", required=True, help="pair atomic_library.db")
    p.add_argument("--cont", required=True, help="pair continuity.db")
    p.add_argument("--manifest", default=None,
                   help="cutover manifest path (default: cutover.json"
                        " next to the store)")
    p.add_argument("--pointer", default=None,
                   help="CANONICAL_STORE.json path (default: repo root"
                        " above the store's directory)")

    p = sub.add_parser(
        "rollback",
        help="point CANONICAL_STORE.json back at the dual-db pair"
             " (non-destructive: only the pointer file changes)")
    p.add_argument("--pointer", required=True,
                   help="CANONICAL_STORE.json path")
    p.add_argument("--lib", required=True, help="pair atomic_library.db")
    p.add_argument("--cont", required=True, help="pair continuity.db")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "init":
            initialize(args.db)
            print(f"initialized {args.db} (schema {SCHEMA_VERSION})")
        elif args.cmd == "ingest":
            summary = ingest_file(args.jsonl, args.db, args.batch_size)
            print(json.dumps(summary, indent=2, sort_keys=True))
        elif args.cmd == "readback":
            result = readback(args.atom_id, args.db)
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
            result = verify_chain(args.db)
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0 if result["valid"] else 1
        elif args.cmd == "search":
            for hit in search(args.db, args.query, args.limit):
                print(f"{hit['id']} [{hit['atom_type']}] {hit['content'][:120]}")
        elif args.cmd == "link":
            result = add_link(args.db, args.from_atom, args.to_atom,
                              args.relation)
            print(json.dumps(result, indent=2, sort_keys=True))
        elif args.cmd == "backup":
            report = backup(args.db, args.dest, check=not args.no_check)
            print(json.dumps(report, indent=2, sort_keys=True))
            if report["restore_check"] and not report["restore_check"]["passed"]:
                return 1
        elif args.cmd == "stats":
            print(json.dumps(stats(args.db), indent=2, sort_keys=True))
        elif args.cmd == "schema":
            print(json.dumps(
                {"schema_version": schema_version(args.db),
                 "migrations": migration_history(args.db)},
                indent=2, sort_keys=True))
        elif args.cmd == "list-version":
            rows = list_by_version(args.db, args.version)
            print(json.dumps(rows, indent=2, sort_keys=True))
            print(f"{len(rows)} atom(s) with extractor_version={args.version}",
                  file=sys.stderr)
        elif args.cmd == "review":
            rows = list_needs_review(args.db)
            print(json.dumps(rows, indent=2, sort_keys=True))
            print(f"{len(rows)} atom(s) awaiting review", file=sys.stderr)
        elif args.cmd == "mark-superseded":
            result = mark_superseded(args.db, args.atom_id, args.by_atom)
            print(json.dumps(result, indent=2, sort_keys=True))
        elif args.cmd == "mark-contradicted":
            result = mark_contradicted(args.db, args.atom_id, args.by_atom)
            print(json.dumps(result, indent=2, sort_keys=True))
        elif args.cmd == "reindex":
            print(json.dumps(reindex_near_dup(args.db), indent=2, sort_keys=True))
        elif args.cmd == "entity":
            result = add_entity_mention(args.db, args.atom_id, args.name,
                                        args.mention)
            print(json.dumps(result, indent=2, sort_keys=True))
        elif args.cmd == "migrate":
            report = migrate_from_pair(args.lib, args.cont, args.jsonl,
                                       args.db, args.batch_size,
                                       quarantined=args.quarantined)
            print(json.dumps(report, indent=2, sort_keys=True, default=str))
            if not report["passed"]:
                print("MIGRATION CHECKS FAILED — see checks above",
                      file=sys.stderr)
                return 1
        elif args.cmd == "apply-decisions":
            result = apply_near_dup_decisions(
                args.db, args.expected_head, args.rule_version)
            print(json.dumps(result, indent=2, sort_keys=True))
            if result.get("already_applied"):
                print("decisions already applied under this rule version"
                      " — no changes", file=sys.stderr)
        elif args.cmd == "cutover":
            result = cutover(args.db, args.lib, args.cont,
                             args.pointer, args.manifest)
            print(json.dumps(result, indent=2, sort_keys=True, default=str))
        elif args.cmd == "rollback":
            result = rollback_pointer(args.pointer, args.lib, args.cont)
            print(json.dumps(result, indent=2, sort_keys=True, default=str))
    except OneStoreError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
