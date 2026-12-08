"""Agent registry for the AMACG gateway (default deny).

Tables (created by :func:`ensure_registry_tables`):
* ``amacg_agents`` — agent_id TEXT PK, name, owner, capabilities
  (TEXT holding a JSON list), status (``active`` / ``revoked``),
  created_at, updated_at.
* ``amacg_agent_permissions`` — (agent_id, operation) PK, allowed
  (0/1), granted_by, granted_at. FK to ``amacg_agents`` with
  ON DELETE CASCADE.

Authorization rule: **default deny**. :func:`check_permission`
returns True only when the agent exists, its status is ``active``,
and a permission row for that exact operation exists with
``allowed = 1``. Unknown agent, revoked agent, unknown operation,
or a missing permissions table all deny. The function never raises
for a missing table and never mutates anything.

All functions take an explicit connection; there are no globals and
no implicit connections. Timestamps are UTC ISO-8601 strings.
"""

import json
import sqlite3
from datetime import datetime, timezone

REGISTRY_DDL = """
CREATE TABLE IF NOT EXISTS amacg_agents (
    agent_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    owner TEXT,
    capabilities TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS amacg_agent_permissions (
    agent_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    allowed INTEGER NOT NULL DEFAULT 0,
    granted_by TEXT,
    granted_at TEXT,
    PRIMARY KEY (agent_id, operation),
    FOREIGN KEY (agent_id) REFERENCES amacg_agents (agent_id)
        ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_permissions_agent
    ON amacg_agent_permissions (agent_id);
"""

ACTIVE = "active"
REVOKED = "revoked"


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure_registry_tables(conn):
    """Create the registry tables if missing (idempotent)."""
    conn.executescript(REGISTRY_DDL)
    conn.commit()


def _row_to_agent(row):
    return {
        "agent_id": row["agent_id"],
        "name": row["name"],
        "owner": row["owner"],
        "capabilities": json.loads(row["capabilities"]),
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def register_agent(conn, agent_id, name, owner=None, capabilities=None):
    """Register a new agent with status ``active``.

    Raises ``ValueError`` if ``agent_id`` is empty or already
    registered (re-registration is a caller error, not a silent
    overwrite — use :func:`revoke_agent` + a new id, or update
    explicitly). Returns the agent dict.
    """
    if not agent_id or not str(agent_id).strip():
        raise ValueError("agent_id must be a non-empty string")
    if not name:
        raise ValueError("name must be a non-empty string")
    ensure_registry_tables(conn)
    caps = list(capabilities) if capabilities is not None else []
    now = _now()
    try:
        conn.execute(
            "INSERT INTO amacg_agents"
            "(agent_id, name, owner, capabilities, status,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (agent_id, name, owner, json.dumps(caps, sort_keys=True),
             ACTIVE, now, now),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("agent %r is already registered" % (agent_id,)) from exc
    conn.commit()
    return get_agent(conn, agent_id)


def get_agent(conn, agent_id):
    """Return the agent dict for *agent_id*, or None if not registered."""
    ensure_registry_tables(conn)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT * FROM amacg_agents WHERE agent_id = ?", (agent_id,)
    ).fetchone()
    return _row_to_agent(row) if row is not None else None


def list_agents(conn, status=None):
    """List agents, optionally filtered by status (``active``/``revoked``)."""
    ensure_registry_tables(conn)
    conn.row_factory = sqlite3.Row
    if status is None:
        rows = conn.execute(
            "SELECT * FROM amacg_agents ORDER BY agent_id").fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM amacg_agents WHERE status = ? ORDER BY agent_id",
            (status,)).fetchall()
    return [_row_to_agent(row) for row in rows]


def revoke_agent(conn, agent_id):
    """Revoke an agent (status -> ``revoked``). Returns False if unknown.

    Revocation is sticky: a revoked agent is denied by
    :func:`check_permission` even if permission rows still exist.
    Permission rows are kept (audit trail), not deleted.
    """
    ensure_registry_tables(conn)
    cur = conn.execute(
        "UPDATE amacg_agents SET status = ?, updated_at = ?"
        " WHERE agent_id = ?",
        (REVOKED, _now(), agent_id),
    )
    conn.commit()
    return cur.rowcount > 0


def grant_permission(conn, agent_id, operation, granted_by=None, allowed=True):
    """Grant (or explicitly deny) *operation* for *agent_id*.

    Upserts the permission row. Raises ``ValueError`` for an unknown
    agent or an empty operation. Returns the stored row as a dict.
    """
    if not operation or not str(operation).strip():
        raise ValueError("operation must be a non-empty string")
    ensure_registry_tables(conn)
    if get_agent(conn, agent_id) is None:
        raise ValueError("unknown agent: %r" % (agent_id,))
    conn.execute(
        "INSERT INTO amacg_agent_permissions"
        "(agent_id, operation, allowed, granted_by, granted_at)"
        " VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(agent_id, operation) DO UPDATE SET"
        " allowed = excluded.allowed,"
        " granted_by = excluded.granted_by,"
        " granted_at = excluded.granted_at",
        (agent_id, operation, 1 if allowed else 0, granted_by, _now()),
    )
    conn.commit()
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT * FROM amacg_agent_permissions"
        " WHERE agent_id = ? AND operation = ?",
        (agent_id, operation)).fetchone()
    return {
        "agent_id": row["agent_id"],
        "operation": row["operation"],
        "allowed": bool(row["allowed"]),
        "granted_by": row["granted_by"],
        "granted_at": row["granted_at"],
    }


def revoke_permission(conn, agent_id, operation):
    """Set the permission row for (*agent_id*, *operation*) to denied.

    Returns False if no such row exists. (The row is kept as an
    explicit denial rather than deleted, so the decision stays visible.)
    """
    ensure_registry_tables(conn)
    cur = conn.execute(
        "UPDATE amacg_agent_permissions SET allowed = 0"
        " WHERE agent_id = ? AND operation = ?",
        (agent_id, operation),
    )
    conn.commit()
    return cur.rowcount > 0


def check_permission(conn, agent_id, operation):
    """Default-deny permission check. Returns True only if the agent
    exists, is ``active``, and has an ``allowed = 1`` row for the exact
    *operation*. Unknown agent, revoked agent, unknown operation, or
    missing tables all return False. Read-only; never raises for a
    missing table.
    """
    try:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT status FROM amacg_agents WHERE agent_id = ?",
            (agent_id,)).fetchone()
        if row is None or row["status"] != ACTIVE:
            return False
        perm = conn.execute(
            "SELECT allowed FROM amacg_agent_permissions"
            " WHERE agent_id = ? AND operation = ?",
            (agent_id, operation)).fetchone()
        return perm is not None and bool(perm["allowed"])
    except sqlite3.OperationalError:
        # Missing table (or other schema problem): fail closed.
        return False
