"""Per-workstream scope enforcement for the AMACG gateway.

STAGED PROPOSAL — NOT WIRED INTO THE GATEWAY. This module is a
standalone, stdlib-only implementation of handoff blocker 4 (the
per-workstream scope gap). Nothing in this file is imported by
``amacg.gateway.service`` or ``amacg.gateway.operations``; it
modifies no existing gateway file and creates no production state.
Wiring it into ``dispatch`` is a separate, owner-approved step
(see "Integration point" below).

The gap it closes
-----------------
The design (``docs/DESIGN_2026-12-08.md`` §2.3) grants permissions
per (agent, operation, scope), where scope is a workstream ID or
``*``. The built registry (``amacg.gateway.registry``) stores only
(agent, operation) — there is no scope column and
``check_permission`` takes no scope. An agent granted
``continuity.retrieve`` can therefore read *every* workstream, and
an agent granted ``event.append`` can write to *every* workstream.
Operations record the requested ``workstream_id`` in the audit
detail, but nothing enforces it (see ``operations.py`` deviation 1).

What this module adds
---------------------
A scope table, ``amacg_agent_scopes``, mirroring the registry's
shape and conventions:

* ``amacg_agent_scopes`` — (agent_id, operation, workstream_id)
  PK, allowed (0/1), granted_by, granted_at. FK to ``amacg_agents``
  with ON DELETE CASCADE.

* :func:`grant_scope` / :func:`revoke_scope` — owner-side
  administration. Grant upserts an ``allowed = 1`` row; revocation
  sets ``allowed = 0`` and keeps the row (the grant history stays
  visible, matching the registry's "rows are never deleted" rule).
  Both raise ``ValueError`` for an unknown agent or an empty
  operation / workstream_id.

* :func:`check_scope` — default deny. Returns True only when the
  agent exists, is ``active``, and holds an ``allowed = 1`` scope
  row matching (agent, operation, workstream_id), with wildcard
  matching: a row with operation ``"*"`` covers every operation,
  and a row with workstream_id ``"*"`` covers every workstream.
  Unknown agent, revoked agent, no matching row, or a missing
  table all return False. Read-only; never raises for a missing
  table (fails closed, like ``registry.check_permission``).

* :func:`authorize` — the combined gate for dispatch: operation
  permission AND scope, in one call. Returns
  ``(allowed, deny_reason)`` where ``deny_reason`` is None when
  allowed and one of ``"no_permission"`` / ``"scope_denied"``
  otherwise. Scope is checked only after the operation permission
  passes, so a scope denial never reveals whether the operation
  grant exists (the two denials are distinct codes for the audit
  log, not for the caller — the caller-facing response should
  stay a bare 403, design §3).

Rules carried over from the design:

* **Deny by default.** No scope row = denied. A scope grant for
  workstream ``AGIOS_CORE`` implies nothing about ``CONTINUITY``.
* **No inheritance.** ``"*"`` is the only wildcard, and it is
  granted explicitly, by the owner, one row at a time.
* **Global operations.** When ``workstream_id`` is None (e.g.
  ``integrity.verify``, which the design allows globally for the
  owner only), the scope check requires a ``"*"`` workstream row
  for that operation (or operation ``"*"`` + workstream ``"*"``).
  A named-workstream grant never authorises a global call.
* **Revocation is immediate.** The check reads the live table on
  every call; there is no scope cache.
* **Scope administration is owner-only, out of band.** This module
  provides the storage and the check; it exposes no API operation,
  and no agent can grant itself scope — exactly as §2.4 requires
  for permission changes.

Integration point (PROPOSED, not implemented)
---------------------------------------------
In ``service.dispatch``, after the existing ``check_permission``
call and before the idempotency lookup, extract the requested
``workstream_id`` from ``params`` (``params.get("workstream_id")``;
operations already validate that it names a real workstream) and
call :func:`authorize`. On ``(False, reason)`` return the existing
403 ``no_permission`` envelope and audit the denial with
``deny_reason`` set to ``reason``. ``integrity.verify`` passes
``workstream_id=None`` and therefore requires a ``"*"`` scope row.
That change touches ``service.py`` and needs its own review; it is
deliberately NOT made here.

All functions take an explicit connection; there are no globals and
no implicit connections. Timestamps are UTC ISO-8601 strings.
"""

import sqlite3
from datetime import datetime, timezone

from amacg.gateway.registry import check_permission, get_agent

SCOPE_DDL = """
CREATE TABLE IF NOT EXISTS amacg_agent_scopes (
    agent_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    workstream_id TEXT NOT NULL,
    allowed INTEGER NOT NULL DEFAULT 0,
    granted_by TEXT,
    granted_at TEXT,
    PRIMARY KEY (agent_id, operation, workstream_id),
    FOREIGN KEY (agent_id) REFERENCES amacg_agents (agent_id)
        ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_scopes_agent
    ON amacg_agent_scopes (agent_id);
CREATE INDEX IF NOT EXISTS idx_agent_scopes_workstream
    ON amacg_agent_scopes (workstream_id);
"""

ALL_OPERATIONS = "*"
ALL_WORKSTREAMS = "*"


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure_scope_tables(conn):
    """Create the scope table if missing (idempotent)."""
    conn.executescript(SCOPE_DDL)
    conn.commit()


def _validate_scope_args(operation, workstream_id):
    if not operation or not str(operation).strip():
        raise ValueError("operation must be a non-empty string")
    if not workstream_id or not str(workstream_id).strip():
        raise ValueError("workstream_id must be a non-empty string")


def grant_scope(conn, agent_id, operation, workstream_id,
                granted_by=None, allowed=True):
    """Grant (or explicitly deny) a workstream scope for an agent.

    Upserts the scope row for (agent_id, operation, workstream_id).
    ``operation`` or ``workstream_id`` may be ``"*"`` for an
    all-operations / all-workstreams grant (owner-only by policy;
    this function does not enforce who the caller is — scope
    administration is out of band, see the module docstring).
    Raises ``ValueError`` for an unknown agent or an empty
    operation / workstream_id. Returns the stored row as a dict.
    """
    _validate_scope_args(operation, workstream_id)
    ensure_scope_tables(conn)
    if get_agent(conn, agent_id) is None:
        raise ValueError("unknown agent: %r" % (agent_id,))
    conn.execute(
        "INSERT INTO amacg_agent_scopes"
        "(agent_id, operation, workstream_id, allowed,"
        " granted_by, granted_at)"
        " VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(agent_id, operation, workstream_id) DO UPDATE SET"
        " allowed = excluded.allowed,"
        " granted_by = excluded.granted_by,"
        " granted_at = excluded.granted_at",
        (agent_id, operation, workstream_id, 1 if allowed else 0,
         granted_by, _now()),
    )
    conn.commit()
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT * FROM amacg_agent_scopes"
        " WHERE agent_id = ? AND operation = ? AND workstream_id = ?",
        (agent_id, operation, workstream_id)).fetchone()
    return {
        "agent_id": row["agent_id"],
        "operation": row["operation"],
        "workstream_id": row["workstream_id"],
        "allowed": bool(row["allowed"]),
        "granted_by": row["granted_by"],
        "granted_at": row["granted_at"],
    }


def revoke_scope(conn, agent_id, operation, workstream_id):
    """Set the scope row for (agent_id, operation, workstream_id)
    to denied. Returns False if no such row exists. The row is
    kept as an explicit denial rather than deleted, so the
    decision stays visible (same rule as ``registry``).
    """
    _validate_scope_args(operation, workstream_id)
    ensure_scope_tables(conn)
    cur = conn.execute(
        "UPDATE amacg_agent_scopes SET allowed = 0"
        " WHERE agent_id = ? AND operation = ? AND workstream_id = ?",
        (agent_id, operation, workstream_id),
    )
    conn.commit()
    return cur.rowcount > 0


def list_scopes(conn, agent_id, operation=None):
    """List an agent's scope rows (allowed and denied), optionally
    filtered by operation. Returns [] for an unknown agent.
    """
    ensure_scope_tables(conn)
    conn.row_factory = sqlite3.Row
    if operation is None:
        rows = conn.execute(
            "SELECT * FROM amacg_agent_scopes WHERE agent_id = ?"
            " ORDER BY operation, workstream_id",
            (agent_id,)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM amacg_agent_scopes WHERE agent_id = ?"
            " AND operation = ? ORDER BY workstream_id",
            (agent_id, operation)).fetchall()
    return [{
        "agent_id": row["agent_id"],
        "operation": row["operation"],
        "workstream_id": row["workstream_id"],
        "allowed": bool(row["allowed"]),
        "granted_by": row["granted_by"],
        "granted_at": row["granted_at"],
    } for row in rows]


def check_scope(conn, agent_id, operation, workstream_id=None):
    """Default-deny scope check.

    Returns True only if the agent exists, is ``active``, and holds
    an ``allowed = 1`` scope row matching (agent, operation,
    workstream_id), where a stored ``"*"`` operation matches any
    operation and a stored ``"*"`` workstream matches any
    workstream. When ``workstream_id`` is None (a global call),
    only a stored ``"*"`` workstream row matches. Unknown agent,
    revoked agent, no matching row, or missing tables all return
    False. Read-only; never raises for a missing table.
    """
    try:
        agent = get_agent(conn, agent_id)
        if agent is None or agent["status"] != "active":
            return False
        if not operation or not str(operation).strip():
            return False
        conn.row_factory = sqlite3.Row
        if workstream_id is None:
            candidates = [(operation, ALL_WORKSTREAMS),
                          (ALL_OPERATIONS, ALL_WORKSTREAMS)]
        else:
            candidates = [
                (operation, workstream_id),
                (operation, ALL_WORKSTREAMS),
                (ALL_OPERATIONS, workstream_id),
                (ALL_OPERATIONS, ALL_WORKSTREAMS),
            ]
        for op, ws in candidates:
            row = conn.execute(
                "SELECT allowed FROM amacg_agent_scopes"
                " WHERE agent_id = ? AND operation = ?"
                " AND workstream_id = ?",
                (agent_id, op, ws)).fetchone()
            if row is not None and bool(row["allowed"]):
                return True
        return False
    except sqlite3.OperationalError:
        # Missing table (or other schema problem): fail closed.
        return False


def authorize(conn, agent_id, operation, workstream_id=None):
    """Combined dispatch gate: operation permission AND scope.

    Returns ``(allowed, deny_reason)``: ``(True, None)`` when the
    agent may perform *operation* on *workstream_id*;
    ``(False, "no_permission")`` when the operation-level grant is
    missing (unknown/revoked agent included — the caller-facing
    response must not distinguish these); ``(False,
    "scope_denied")`` when the operation is granted but no scope
    row covers the requested workstream. The scope check runs
    only after the permission check passes.
    """
    if not check_permission(conn, agent_id, operation):
        return False, "no_permission"
    if not check_scope(conn, agent_id, operation, workstream_id):
        return False, "scope_denied"
    return True, None


__all__ = [
    "ALL_OPERATIONS",
    "ALL_WORKSTREAMS",
    "authorize",
    "check_scope",
    "ensure_scope_tables",
    "grant_scope",
    "list_scopes",
    "revoke_scope",
]
