"""Local SQLite storage adapter (inventory B3/B5, Tier 1).

Serves the local SQLite stores: the one-store ``agios_store.db`` (B3,
canonical local atom + ledger store, 293,974,016 B, WAL mode) and the
processing-run dual-DB pairs (B5). In this batch the adapter runs
only against scratch copies in tmp (tests) — never against the live
one-store file and never against a phone/Lenovo database.

Read path
    Open the store read-only (``mode=ro`` URI), run
    ``PRAGMA integrity_check``, fetch a record from the
    ``storage_records`` table by ``record_id``. Every returned record
    carries provenance (see :mod:`amacg.storage.common`).

Write path
    Append a continuity record to the ``storage_records`` table
    (append-only by discipline; no UPDATE/DELETE function exists in
    this module). The table is keyed by ``record_id`` and has a
    UNIQUE ``idempotency_key``: a replay of the same key returns the
    stored record with ``"replayed": true`` and writes nothing twice.
    The record's payload is stored as canonical JSON with its sha256.

Snapshot path (the backup primitive)
    ``snapshot(dest_dir)`` copies the store with the SQLite online
    backup API — ``Connection.backup()`` — and then verifies the copy
    (``integrity_check`` + per-table row counts against the source).
    It NEVER uses ``cp`` on a live WAL-mode DB: ``cp`` silently drops
    committed transactions that still live only in ``-wal`` (worker-B
    §3 E4; the one-store's own ``backup()`` command follows the same
    rule). The source is never checkpointed by this adapter (a
    checkpoint would mutate the source); ``backup()`` copies
    WAL-committed data as-is.

Failure behaviour
    * Missing source file → ``StorageError`` ``storage_unavailable``
      (404). Nothing is created in its place.
    * ``integrity_check`` failure on source or on a snapshot copy →
      ``storage_corrupt`` (503). A bad snapshot copy is quarantined
      (renamed ``<name>.QUARANTINED-<UTC timestamp>``) and recorded
      in the manifest — never deleted, never trusted.
    * Row-count mismatch after a snapshot → same quarantine path.
    * Delete → ``StorageError`` ``delete_refused``. There is no
      delete path in this module.
"""

import json
import os
import sqlite3
from datetime import datetime, timezone

from amacg.canonical import canonical_json
from amacg.storage.common import (
    StorageError,
    append_manifest,
    build_provenance,
    content_hash,
    manifest_entry,
)

RECORDS_DDL = """
CREATE TABLE IF NOT EXISTS storage_records (
    record_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    idempotency_key TEXT UNIQUE,
    provenance TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _integrity_ok(conn):
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
    except sqlite3.Error:
        return False
    return row is not None and row[0] == "ok"


def _table_counts(conn):
    """Return {table_name: row_count} for every user table."""
    counts = {}
    rows = conn.execute(
        "SELECT name FROM sqlite_master"
        " WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        " ORDER BY name").fetchall()
    for (name,) in rows:
        counts[name] = conn.execute(
            "SELECT COUNT(*) FROM \"%s\"" % (name,)).fetchone()[0]
    return counts


class LocalSqliteAdapter:
    """Adapter for one local SQLite store file (B3 or B5).

    ``store_path`` is the SQLite file this adapter serves (read-only
    opens for reads; the write path appends to ``storage_records`` in
    the same file). ``manifest_path`` (optional) is the JSONL manifest
    every write / skip / snapshot / quarantine is appended to; when
    omitted, entries are kept in ``self.manifest_entries`` only.
    ``inventory_ref`` selects B3 (one-store) or B5 (run dual-DBs).
    """

    location = "local"
    VALID_INVENTORY_REFS = ("B3", "B5")

    def __init__(self, store_path, manifest_path=None, inventory_ref="B3"):
        if inventory_ref not in self.VALID_INVENTORY_REFS:
            raise ValueError(
                "inventory_ref must be one of %s, got %r"
                % (", ".join(self.VALID_INVENTORY_REFS), inventory_ref))
        self.store_path = os.path.abspath(store_path)
        self.manifest_path = (
            os.path.abspath(manifest_path) if manifest_path else None)
        self.inventory_ref = inventory_ref
        self.manifest_entries = []

    # -- manifest ------------------------------------------------------

    def _record_manifest(self, entry):
        self.manifest_entries.append(entry)
        if self.manifest_path is not None:
            append_manifest(self.manifest_path, entry)
        return entry

    # -- helpers -------------------------------------------------------

    def _connect_ro(self):
        if not os.path.exists(self.store_path):
            raise StorageError(
                "storage_unavailable",
                "local store not found: %s" % (self.store_path,),
                http_status=404)
        uri = "file:%s?mode=ro" % (self.store_path,)
        return sqlite3.connect(uri, uri=True, timeout=30.0)

    def _connect_rw(self):
        # The write path creates the store file on first write (a new
        # scratch store, like seed.py creating mirror.db). Reads and
        # snapshots refuse a missing file instead (see _connect_ro).
        return sqlite3.connect(self.store_path, timeout=30.0)

    @staticmethod
    def _row_to_record(row):
        payload = json.loads(row[2])
        provenance = json.loads(row[5])
        return {
            "record_id": row[0],
            "kind": row[1],
            "payload": payload,
            "content_sha256": row[3],
            "idempotency_key": row[4],
            "provenance": provenance,
            "created_at": row[6],
        }

    # -- read path -----------------------------------------------------

    def read(self, record_id):
        """Fetch one record by id, with provenance. Read-only."""
        if not isinstance(record_id, str) or not record_id:
            raise StorageError("validation_failed",
                               "record_id must be a non-empty string",
                               http_status=400)
        conn = self._connect_ro()
        try:
            if not _integrity_ok(conn):
                raise StorageError(
                    "storage_corrupt",
                    "integrity_check failed on local store %s"
                    % (self.store_path,))
            row = conn.execute(
                "SELECT record_id, kind, payload, content_sha256,"
                " idempotency_key, provenance, created_at"
                " FROM storage_records WHERE record_id = ?",
                (record_id,)).fetchone() if self._has_records_table(conn) \
                else None
        finally:
            conn.close()
        if row is None:
            raise StorageError(
                "storage_unavailable",
                "no record %r in local store %s"
                % (record_id, self.store_path,),
                http_status=404)
        return self._row_to_record(row)

    @staticmethod
    def _has_records_table(conn):
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table'"
            " AND name = 'storage_records'").fetchone()
        return row is not None

    def list_records(self, limit=50):
        """List stored records (newest first), with provenance."""
        conn = self._connect_ro()
        try:
            if not _integrity_ok(conn):
                raise StorageError(
                    "storage_corrupt",
                    "integrity_check failed on local store %s"
                    % (self.store_path,))
            if not self._has_records_table(conn):
                return []
            rows = conn.execute(
                "SELECT record_id, kind, payload, content_sha256,"
                " idempotency_key, provenance, created_at"
                " FROM storage_records ORDER BY created_at DESC, record_id"
                " LIMIT ?", (limit,)).fetchall()
        finally:
            conn.close()
        return [self._row_to_record(r) for r in rows]

    # -- write path ----------------------------------------------------

    def write(self, record, idempotency_key=None):
        """Append one continuity record (idempotent on the key).

        ``record`` is ``{"record_id": str, "kind": str, "payload": dict}``.
        A replay of a previously used ``idempotency_key`` returns the
        stored record with ``"replayed": true`` and writes nothing.
        Returns an outcome dict; the record itself is under ``"record"``.
        """
        if not isinstance(record, dict):
            raise StorageError("validation_failed",
                               "record must be a JSON object",
                               http_status=400)
        record_id = record.get("record_id")
        kind = record.get("kind")
        payload = record.get("payload")
        if not isinstance(record_id, str) or not record_id:
            raise StorageError("validation_failed",
                               "record.record_id must be a non-empty string",
                               http_status=400)
        if not isinstance(kind, str) or not kind:
            raise StorageError("validation_failed",
                               "record.kind must be a non-empty string",
                               http_status=400)
        if not isinstance(payload, dict):
            raise StorageError("validation_failed",
                               "record.payload must be a JSON object",
                               http_status=400)
        digest = content_hash(payload)
        provenance = build_provenance(
            self.location, record_id, digest,
            idempotency_key=idempotency_key,
            inventory_ref=self.inventory_ref)
        conn = self._connect_rw()
        try:
            conn.executescript(RECORDS_DDL)
            if idempotency_key is not None:
                existing = conn.execute(
                    "SELECT record_id, kind, payload, content_sha256,"
                    " idempotency_key, provenance, created_at"
                    " FROM storage_records WHERE idempotency_key = ?",
                    (idempotency_key,)).fetchone()
                if existing is not None:
                    stored = self._row_to_record(existing)
                    self._record_manifest(manifest_entry(
                        "write", self.location, record_id, "replayed",
                        reason="idempotency_key_replay",
                        content_sha256=digest,
                        idempotency_key=idempotency_key))
                    return {"outcome": "replayed", "replayed": True,
                            "record": stored}
            now = _now()
            try:
                conn.execute(
                    "INSERT INTO storage_records"
                    "(record_id, kind, payload, content_sha256,"
                    " idempotency_key, provenance, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (record_id, kind, canonical_json(payload), digest,
                     idempotency_key, canonical_json(provenance), now))
            except sqlite3.IntegrityError:
                conn.rollback()
                raise StorageError(
                    "validation_failed",
                    "record_id %r already exists in local store"
                    % (record_id,), http_status=400) from None
            conn.commit()
        finally:
            conn.close()
        stored = {
            "record_id": record_id, "kind": kind, "payload": payload,
            "content_sha256": digest, "idempotency_key": idempotency_key,
            "provenance": provenance, "created_at": now,
        }
        self._record_manifest(manifest_entry(
            "write", self.location, record_id, "written",
            content_sha256=digest, idempotency_key=idempotency_key))
        return {"outcome": "written", "replayed": False, "record": stored}

    # -- snapshot path (online backup API, never cp) -------------------

    def snapshot(self, dest_dir, label=None):
        """Snapshot the store with the SQLite online backup API.

        Copies ``store_path`` to ``dest_dir/<label>-<timestamp>.db``
        via ``Connection.backup()``, then verifies the copy
        (``integrity_check`` + per-table row counts vs the source).
        A copy that fails verification is quarantined (renamed
        ``.QUARANTINED-<timestamp>``) and recorded — never deleted,
        never trusted. Returns the snapshot report dict.
        """
        if not os.path.exists(self.store_path):
            raise StorageError(
                "storage_unavailable",
                "local store not found: %s" % (self.store_path,),
                http_status=404)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        base = (label or os.path.splitext(
            os.path.basename(self.store_path))[0])
        dest_path = os.path.join(
            os.path.abspath(dest_dir), "%s-%s.db" % (base, stamp))
        os.makedirs(os.path.abspath(dest_dir), exist_ok=True)
        src = sqlite3.connect(self.store_path, timeout=30.0)
        try:
            if not _integrity_ok(src):
                raise StorageError(
                    "storage_corrupt",
                    "integrity_check failed on source %s; refusing snapshot"
                    % (self.store_path,))
            source_counts = _table_counts(src)
            dst = sqlite3.connect(dest_path, timeout=30.0)
            try:
                # ONLINE BACKUP API — this is the whole point: a live
                # WAL-mode DB must never be copied with `cp`, which
                # silently drops committed transactions still in -wal.
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        # Verify the copy before trusting it.
        check = sqlite3.connect(dest_path, timeout=30.0)
        try:
            ok = _integrity_ok(check)
            dest_counts = _table_counts(check) if ok else {}
        finally:
            check.close()
        counts_match = (dest_counts == source_counts)
        digest = content_hash(
            {"file": dest_path, "counts": dest_counts})
        if not ok or not counts_match:
            quarantine = dest_path + ".QUARANTINED-" + stamp
            os.rename(dest_path, quarantine)
            self._record_manifest(manifest_entry(
                "quarantine", self.location, base, "quarantined",
                reason="storage_corrupt" if not ok else "count_mismatch",
                content_sha256=digest,
                detail={"source_counts": source_counts,
                        "dest_counts": dest_counts,
                        "quarantined_as": quarantine}))
            raise StorageError(
                "storage_corrupt",
                "snapshot copy failed verification (%s); quarantined as %s"
                % ("integrity_check failed" if not ok else
                   "row counts differ from source", quarantine))
        report = {
            "location": self.location,
            "inventory_ref": self.inventory_ref,
            "source": self.store_path,
            "dest": dest_path,
            "bytes": os.path.getsize(dest_path),
            "content_sha256": digest,
            "counts": dest_counts,
            "verified": True,
        }
        self._record_manifest(manifest_entry(
            "snapshot", self.location, base, "snapshotted",
            content_sha256=digest,
            detail={"dest": dest_path, "bytes": report["bytes"],
                    "counts": dest_counts}))
        return report

    # -- verify ----------------------------------------------------------

    def verify(self):
        """Verify the store: integrity_check + counts + record head.

        Returns ``{"verdict": ..., "checks": [...]}`` in the worker-B
        §2.7 vocabulary. A store that has never been snapshotted is
        reported UNVERIFIED, never CURRENT — a copy is not a proven
        backup until a snapshot + restore check exists.
        """
        checks = []
        if not os.path.exists(self.store_path):
            return {"location": self.location,
                    "inventory_ref": self.inventory_ref,
                    "verdict": "FAIL",
                    "checks": [{"name": "store_exists", "ok": False,
                                "detail": "store file missing"}]}
        conn = self._connect_ro()
        try:
            ok = _integrity_ok(conn)
            checks.append({"name": "integrity_check", "ok": bool(ok),
                           "detail": "ok" if ok else "failed"})
            counts = _table_counts(conn) if ok else {}
            checks.append({"name": "counts", "ok": bool(ok),
                           "detail": counts})
            records = counts.get("storage_records", 0)
            checks.append({"name": "records_present", "ok": records > 0,
                           "detail": {"storage_records": records}})
        finally:
            conn.close()
        if not all(c["ok"] for c in checks[:2]):
            verdict = "FAIL"
        elif self._has_snapshot_record():
            verdict = "CURRENT"
        else:
            # Integrity ok, but no snapshot + restore check exists for
            # this store: a copy is not a proven backup (worker-B §2.7).
            verdict = "UNVERIFIED"
        return {"location": self.location,
                "inventory_ref": self.inventory_ref,
                "verdict": verdict,
                "checks": checks}

    def _has_snapshot_record(self):
        """True if a snapshot manifest entry exists (memory or file)."""
        if any(e.get("kind") == "snapshot"
               for e in self.manifest_entries):
            return True
        if self.manifest_path is not None and os.path.exists(
                self.manifest_path):
            from amacg.storage.common import read_manifest
            return any(e.get("kind") == "snapshot"
                       for e in read_manifest(self.manifest_path))
        return False

    # -- no delete path --------------------------------------------------

    def delete(self, record_id):
        """Refused. There is no delete path for any storage location."""
        raise StorageError(
            "delete_refused",
            "deletes are not supported for location %r" % (self.location,),
            http_status=400)
