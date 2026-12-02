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

SCHEMA_VERSION = "dualdb-1"
GENESIS = "GENESIS"
LIB_FILENAME = "atomic_library.db"
CONT_FILENAME = "continuity.db"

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
    supersedes TEXT REFERENCES atoms(id)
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
              reason=None, supersedes=None) -> dict:
    """Build a contract-valid atom dict (used by tests and fixtures).

    ``source_sha256`` must be the sha256 hex of the source bytes; callers
    that do not have a real source file can pass ``sha256_hex(b"...")``.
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


def initialize(lib_path, cont_path) -> None:
    """Create both databases (idempotent) and stamp the schema version."""
    lib = connect(lib_path)
    try:
        lib.executescript(LIB_DDL)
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
    }


# ---------------------------------------------------------------------------
# Ledger (continuity.db) — hash-linked append-only events
# ---------------------------------------------------------------------------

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
        "id": "evt_" + uuid.uuid4().hex,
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
    """
    now = now_iso()
    new_counts: dict[tuple[str, str], int] = {}
    seen_sources: dict[tuple[str, str], None] = {}
    new_ids: list[str] = []
    stored_new = 0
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
            " defensive, quality_reason, supersedes)"
            " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (atom["id"], atom["content"], atom["content_hash"], atom["atom_type"],
             atom["source_path"], atom["source_sha256"], atom["source_offset"],
             atom["run_id"], atom["extracted_at"], atom["defensive"],
             atom["quality_reason"], atom["supersedes"]))
        key = (atom["source_sha256"], atom["source_path"])
        seen_sources[key] = None
        if cur.rowcount == 1:
            stored_new += 1
            new_counts[key] = new_counts.get(key, 0) + 1
            new_ids.append(atom["id"])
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
    """Ids of atoms whose ``supersedes`` points at ``atom_id`` (corrections)."""
    conn = connect(lib_path)
    try:
        return [r["id"] for r in conn.execute(
            "SELECT id FROM atoms WHERE supersedes=? ORDER BY id", (atom_id,))]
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
        superseded = [r["id"] for r in conn.execute(
            "SELECT id FROM atoms WHERE supersedes=? ORDER BY id", (atom_id,))]
        return {"atom": atom, "sources": sources, "events": events,
                "links": {"outgoing": outgoing, "incoming": incoming},
                "supersedes": atom["supersedes"], "superseded_by": superseded}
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
    except DualDbError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
