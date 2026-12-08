"""Review clearance registry (WF2-04, Batch 2).

Clearance model, extending the Q5 design
(``PERSISTENT_WORKERS_RESEARCH_2026-12-08.md`` §Q5 / worker-D §4.3)
to the hardware-review workspace. It reuses the gateway registry's
rules, not a new invention:

* Default deny: no clearance row = no access. Unknown agent,
  revoked clearance, or expired grant all deny. Checks fail closed.
* No inheritance: ``review.enter`` does not imply ``review.hw``;
  ``review.hw`` does not imply ``review.restricted``; a scope of one
  host does not imply another.
* Owner-only grants; no self-grant. The grantor is recorded on every
  row. There is no permission-management operation in any agent API
  — grants happen here, by a named human/coordinator, and are
  recorded.
* Revocation is sticky and retained: the row is kept with status
  ``revoked``; a revoked agent is denied even if other rows exist.
* Clearance != capability: declaring ``review`` as a capability
  grants nothing. Clearance is a separate, owner-granted row.

Clearances in this module:

* ``review.enter`` — enter the review workspace, take review cases.
* ``review.move`` — read producer directories read-only, for review
  purposes (bundled with ``review.enter`` in practice, recorded as
  a separate row — no inheritance).
* ``review.hw`` — take hardware-change review cases (the
  hardware-review sub-workspace).
* ``review.restricted`` — enter the restricted sub-workspace
  (``review/sub/``), per worker, with recorded justification.

SQLite, stdlib only. One file, created on demand.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = "review-clearance-1"

CLEARANCES = ("review.enter", "review.move", "review.hw",
              "review.restricted")

# Short expiry for write access, per the Q5 design (7-day recommended
# default for write grants). Stored as ISO-8601; a grant with an
# expiry in the past denies exactly like an absent grant.
DEFAULT_EXPIRY_DAYS = 7


class ClearanceError(Exception):
    """Base error for clearance operations."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class ClearanceRegistry:
    """One clearance registry, backed by one SQLite file."""

    def __init__(self, db_path):
        self.db_path = str(db_path)

    # -- connection / schema ------------------------------------------

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS clearances (
                   clearance_id INTEGER PRIMARY KEY AUTOINCREMENT,
                   agent_id TEXT NOT NULL,
                   clearance TEXT NOT NULL,
                   scope TEXT NOT NULL DEFAULT '*',
                   justification TEXT,
                   granted_by TEXT NOT NULL,
                   granted_at TEXT NOT NULL,
                   expires_at TEXT,
                   status TEXT NOT NULL DEFAULT 'active',
                   revoked_at TEXT,
                   revoked_by TEXT,
                   revoke_reason TEXT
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

    # -- grants ---------------------------------------------------------

    def grant(self, agent_id, clearance, granted_by, scope="*",
              justification=None, expires_at=None):
        """Grant a clearance row.

        Refuses (ClearanceError): an unknown clearance name; a
        self-grant (``granted_by`` == ``agent_id`` — no agent grants
        itself anything); ``review.restricted`` without a recorded
        justification. An existing active row for the same
        (agent, clearance, scope) is left alone and returned — a
        grant is idempotent, never a silent overwrite.
        """
        if clearance not in CLEARANCES:
            raise ClearanceError(
                "unknown clearance %r (known: %s)"
                % (clearance, ", ".join(CLEARANCES)))
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise ClearanceError("agent_id must be a non-empty string")
        if not isinstance(granted_by, str) or not granted_by.strip():
            raise ClearanceError("granted_by must be a non-empty string")
        if granted_by.strip() == agent_id.strip():
            raise ClearanceError(
                "self-grant refused: %r cannot grant itself %r"
                % (agent_id, clearance))
        if clearance == "review.restricted" and not (
                isinstance(justification, str) and justification.strip()):
            raise ClearanceError(
                "review.restricted requires a recorded justification")
        conn = self._connect()
        try:
            existing = conn.execute(
                "SELECT * FROM clearances WHERE agent_id=? AND clearance=?"
                " AND scope=? AND status='active'",
                (agent_id, clearance, scope)).fetchone()
            if existing is not None:
                return dict(existing)
            cur = conn.execute(
                """INSERT INTO clearances
                       (agent_id, clearance, scope, justification,
                        granted_by, granted_at, expires_at, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'active')""",
                (agent_id, clearance, scope,
                 justification.strip() if isinstance(justification, str)
                 else justification,
                 granted_by.strip(), _now_iso(), expires_at))
            conn.commit()
            row = conn.execute(
                "SELECT * FROM clearances WHERE clearance_id=?",
                (cur.lastrowid,)).fetchone()
            return dict(row)
        finally:
            conn.close()

    def revoke(self, agent_id, clearance, revoked_by, reason="",
               scope="*"):
        """Revoke a clearance. The row is kept (status ``revoked``);
        revocation is sticky and takes effect immediately — there is
        no permission cache. Raises ClearanceError when no active row
        exists to revoke.
        """
        if not isinstance(revoked_by, str) or not revoked_by.strip():
            raise ClearanceError("revoked_by must be a non-empty string")
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM clearances WHERE agent_id=? AND clearance=?"
                " AND scope=? AND status='active'",
                (agent_id, clearance, scope)).fetchone()
            if row is None:
                raise ClearanceError(
                    "no active %r clearance for %r (scope %r) to revoke"
                    % (clearance, agent_id, scope))
            conn.execute(
                "UPDATE clearances SET status='revoked', revoked_at=?,"
                " revoked_by=?, revoke_reason=? WHERE clearance_id=?",
                (_now_iso(), revoked_by.strip(), reason,
                 row["clearance_id"]))
            conn.commit()
            return dict(conn.execute(
                "SELECT * FROM clearances WHERE clearance_id=?",
                (row["clearance_id"],)).fetchone())
        finally:
            conn.close()

    # -- checks (default deny, fail closed) -----------------------------

    def check(self, agent_id, clearance, scope="*") -> bool:
        """Does ``agent_id`` hold an active, unexpired ``clearance``?

        Default deny: no row, a revoked row, or an expired grant all
        return False. A ``*``-scoped row matches any scope; any other
        row matches only its exact scope. Never raises for a missing
        table or an unknown agent — those are denials, not errors.
        """
        if clearance not in CLEARANCES:
            return False
        try:
            conn = self._connect()
        except sqlite3.Error:
            return False
        try:
            rows = conn.execute(
                "SELECT * FROM clearances WHERE agent_id=? AND clearance=?"
                " AND status='active'",
                (agent_id, clearance)).fetchall()
        except sqlite3.Error:
            return False
        finally:
            conn.close()
        now = _now_iso()
        for row in rows:
            row_scope = row["scope"]
            if row_scope != "*" and row_scope != scope:
                continue
            expires_at = row["expires_at"]
            if expires_at is not None and expires_at <= now:
                continue
            return True
        return False

    def list(self, agent_id=None, clearance=None) -> list:
        """Clearance rows, optionally filtered; newest first."""
        where, params = [], []
        if agent_id is not None:
            where.append("agent_id=?")
            params.append(agent_id)
        if clearance is not None:
            where.append("clearance=?")
            params.append(clearance)
        sql = "SELECT * FROM clearances"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY clearance_id DESC"
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute(sql, params)]
        finally:
            conn.close()
