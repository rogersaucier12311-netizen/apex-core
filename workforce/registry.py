"""Worker registry — SQLite-backed store of generated workers.

Schema ``workforce-1`` (versioned in ``schema_meta``). One SQLite
file, created on demand at the path given to :class:`WorkerRegistry`.
Stdlib only. No network calls, no Supabase access, no writes
outside its own SQLite file.

A worker is::

    id, role_id, template_version, status, capabilities,
    name, reason, triggered_by, created_at_ms, updated_at_ms

* ``id`` — ``<role_id>-<nnn>``, sequential per role (``W-GW-HTTP-001``).
* ``status`` — ``standby`` / ``active`` / ``paused`` / ``retired``.
  New workers start in ``standby``. Only ``active`` workers are
  eligible for work. ``retired`` is terminal: a retired worker is
  never re-activated.
* ``capabilities`` — copied from the worker's template at generation
  time (see ``workforce.templates``), stored as JSON.
* ``reason`` / ``triggered_by`` — provenance: why the worker was
  generated and who/what triggered it (a role definition + a trigger
  string, e.g. a batch id, a continuity event id, or a coordinator
  name). Provenance is recorded at generation and never rewritten.

Every status change writes an audit row (``worker_audit``) with the
old status, the new status, the reason, the actor, and the time —
so a worker's history is reconstructable from the registry alone.
Generation refusals (the capacity gate said no) are written to
``generation_refusals`` with the role, the reason, and the gate
detail — a refusal is a written record, never silent.
"""

import json
import sqlite3
import time
import uuid

SCHEMA_VERSION = "workforce-1"

STATUSES = ("standby", "active", "paused", "retired")

# A retired worker is never re-activated; a standby worker is never
# "deactivated" (it is already not working). These are the only
# status transitions the registry enforces at this layer; the
# generator module adds the gate and the role checks on top.
_ALLOWED_TRANSITIONS = {
    "standby": ("active", "retired"),
    "active": ("paused", "retired"),
    "paused": ("active", "retired"),
    "retired": (),
}


def _now_ms():
    return int(time.time() * 1000)


class WorkerRegistry:
    """One worker registry, backed by one SQLite file."""

    def __init__(self, db_path):
        self.db_path = str(db_path)

    # -- connection / schema ------------------------------------------

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS workers (
                   id TEXT PRIMARY KEY,
                   role_id TEXT NOT NULL,
                   template_version TEXT NOT NULL,
                   status TEXT NOT NULL DEFAULT 'standby',
                   capabilities TEXT NOT NULL DEFAULT '[]',
                   name TEXT NOT NULL,
                   reason TEXT NOT NULL,
                   triggered_by TEXT,
                   created_at_ms INTEGER NOT NULL,
                   updated_at_ms INTEGER NOT NULL
               )""")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS worker_audit (
                   id TEXT PRIMARY KEY,
                   worker_id TEXT NOT NULL,
                   action TEXT NOT NULL,
                   old_status TEXT,
                   new_status TEXT,
                   reason TEXT,
                   actor TEXT,
                   at_ms INTEGER NOT NULL
               )""")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS generation_refusals (
                   id TEXT PRIMARY KEY,
                   role_id TEXT NOT NULL,
                   reason TEXT NOT NULL,
                   gate_detail TEXT,
                   triggered_by TEXT,
                   at_ms INTEGER NOT NULL
               )""")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS schema_meta (
                   key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
        conn.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES(?, ?)",
            ("schema_version", SCHEMA_VERSION))
        conn.commit()
        return conn

    def schema_version(self):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT value FROM schema_meta WHERE key='schema_version'"
            ).fetchone()
            return row["value"] if row else None
        finally:
            conn.close()

    # -- worker CRUD ---------------------------------------------------

    def register(self, worker_id, role_id, template_version, capabilities,
                 name, reason, triggered_by=None, now_ms=None):
        """Create a worker record in ``standby``. Raises ValueError on
        a duplicate id or an invalid field. Registration alone never
        activates a worker."""
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValueError("worker id must be a non-empty string")
        if not isinstance(role_id, str) or not role_id.strip():
            raise ValueError("role id must be a non-empty string")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("worker name must be a non-empty string")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("generation needs a non-empty reason")
        if not isinstance(capabilities, list):
            raise ValueError("capabilities must be a list")
        for entry in capabilities:
            if (not isinstance(entry, dict)
                    or not isinstance(entry.get("capability"), str)
                    or not isinstance(entry.get("level"), (int, float))):
                raise ValueError("bad capability entry: %r" % (entry,))
        now = now_ms if now_ms is not None else _now_ms()
        conn = self._connect()
        try:
            try:
                conn.execute(
                    """INSERT INTO workers
                           (id, role_id, template_version, status,
                            capabilities, name, reason, triggered_by,
                            created_at_ms, updated_at_ms)
                       VALUES (?, ?, ?, 'standby', ?, ?, ?, ?, ?, ?)""",
                    (worker_id, role_id, template_version,
                     json.dumps(capabilities), name, reason, triggered_by,
                     now, now))
            except sqlite3.IntegrityError:
                raise ValueError("worker %r already registered" % worker_id)
            conn.execute(
                """INSERT INTO worker_audit
                       (id, worker_id, action, old_status, new_status,
                        reason, actor, at_ms)
                   VALUES (?, ?, 'generated', NULL, 'standby', ?, ?, ?)""",
                (uuid.uuid4().hex, worker_id, reason, triggered_by, now))
            conn.commit()
        finally:
            conn.close()
        return self.get_worker(worker_id)

    def get_worker(self, worker_id):
        """One worker as a dict, or None when not registered."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM workers WHERE id=?", (worker_id,)).fetchone()
            return self._row_to_worker(row) if row else None
        finally:
            conn.close()

    def list_workers(self, status=None, role_id=None):
        """All workers, optionally filtered by status and/or role,
        ordered by id for deterministic output."""
        if status is not None and status not in STATUSES:
            raise ValueError("unknown status %r" % (status,))
        where, params = [], []
        if status is not None:
            where.append("status=?")
            params.append(status)
        if role_id is not None:
            where.append("role_id=?")
            params.append(role_id)
        sql = "SELECT * FROM workers"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id"
        conn = self._connect()
        try:
            return [self._row_to_worker(r)
                    for r in conn.execute(sql, params)]
        finally:
            conn.close()

    def count_live_workers(self):
        """Number of workers occupying capacity: every worker except
        retired ones. Standby, active, and paused workers all count —
        they exist and will consume resources when activated, so the
        capacity gate counts them, not just the active ones."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM workers WHERE status != 'retired'"
            ).fetchone()
            return row["n"]
        finally:
            conn.close()

    @staticmethod
    def _row_to_worker(row):
        worker = dict(row)
        worker["capabilities"] = json.loads(worker["capabilities"])
        return worker

    # -- status changes + audit ----------------------------------------

    def set_status(self, worker_id, new_status, reason, actor=None,
                   now_ms=None):
        """Change a worker's status with an audit entry.

        Raises ValueError for an unknown worker, an unknown status,
        an illegal transition (e.g. retired -> active, standby ->
        paused), or an empty reason. Every change is recorded in
        ``worker_audit`` with old/new status, reason, and actor.
        """
        if new_status not in STATUSES:
            raise ValueError("unknown status %r (known: %s)"
                             % (new_status, ", ".join(STATUSES)))
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("a status change needs a non-empty reason")
        now = now_ms if now_ms is not None else _now_ms()
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT status FROM workers WHERE id=?",
                (worker_id,)).fetchone()
            if row is None:
                raise ValueError("unknown worker %r" % worker_id)
            old_status = row["status"]
            if new_status not in _ALLOWED_TRANSITIONS[old_status]:
                raise ValueError(
                    "illegal status transition %r -> %r for worker %r"
                    % (old_status, new_status, worker_id))
            conn.execute(
                "UPDATE workers SET status=?, updated_at_ms=? WHERE id=?",
                (new_status, now, worker_id))
            conn.execute(
                """INSERT INTO worker_audit
                       (id, worker_id, action, old_status, new_status,
                        reason, actor, at_ms)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (uuid.uuid4().hex, worker_id,
                 "status_change:%s->%s" % (old_status, new_status),
                 old_status, new_status, reason, actor, now))
            conn.commit()
        finally:
            conn.close()
        return self.get_worker(worker_id)

    def list_audit(self, worker_id=None):
        """Audit entries, optionally for one worker, oldest first."""
        sql = "SELECT * FROM worker_audit"
        params = []
        if worker_id is not None:
            sql += " WHERE worker_id=?"
            params.append(worker_id)
        sql += " ORDER BY at_ms, rowid"
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute(sql, params)]
        finally:
            conn.close()

    # -- generation refusals -------------------------------------------

    def record_refusal(self, role_id, reason, gate_detail=None,
                       triggered_by=None, now_ms=None):
        """Write a generation refusal to the record. Returns the
        refusal dict. A refusal is never silent: the gate's reason is
        stored with the role and the trigger that asked for the
        worker."""
        refusal_id = uuid.uuid4().hex
        now = now_ms if now_ms is not None else _now_ms()
        conn = self._connect()
        try:
            conn.execute(
                """INSERT INTO generation_refusals
                       (id, role_id, reason, gate_detail, triggered_by,
                        at_ms)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (refusal_id, role_id, reason,
                 json.dumps(gate_detail) if gate_detail is not None
                 else None, triggered_by, now))
            conn.commit()
        finally:
            conn.close()
        return self.get_refusal(refusal_id)

    def get_refusal(self, refusal_id):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM generation_refusals WHERE id=?",
                (refusal_id,)).fetchone()
            if row is None:
                return None
            refusal = dict(row)
            if refusal.get("gate_detail") is not None:
                refusal["gate_detail"] = json.loads(refusal["gate_detail"])
            return refusal
        finally:
            conn.close()

    def list_refusals(self, role_id=None):
        """Refusals, optionally for one role, oldest first."""
        sql = "SELECT * FROM generation_refusals"
        params = []
        if role_id is not None:
            sql += " WHERE role_id=?"
            params.append(role_id)
        sql += " ORDER BY at_ms, rowid"
        conn = self._connect()
        try:
            out = []
            for row in conn.execute(sql, params):
                refusal = dict(row)
                if refusal.get("gate_detail") is not None:
                    refusal["gate_detail"] = json.loads(
                        refusal["gate_detail"])
                out.append(refusal)
            return out
        finally:
            conn.close()
