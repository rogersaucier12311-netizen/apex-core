"""AMACG gateway dispatch layer — thin routing over the operations.

:func:`dispatch` is the single entry point for agent requests in
this wave: it routes an (operation, params) pair to the matching
function in :mod:`amacg.gateway.operations`, enforces operation
permission and per-workstream scope via
:func:`amacg.gateway.scope_enforcement.authorize` before the operation
runs, catches unexpected errors into structured results,
and guarantees an audit entry per call.

No network code and no HTTP server in this wave — dispatch only.
The transport adapter (a later wave) calls :func:`dispatch` and
serialises its return value.

Idempotency (design §3): write operations accept an
``idempotency_key`` (a UUID string) in ``params``. Replaying a key
returns the original result with ``"replayed": true`` and writes
nothing twice. Keys are stored in ``amacg_idempotency_keys``
(agent_id, operation, key) — the SQLite-mirror form of the
design's ``amacg.idempotency_keys`` table. Only successful write
results are stored; a replay is still permission-checked (a
revoked agent's replay is denied) and still audited.

Result envelope (same as the operations)::

    {"ok": True|False, "data": {...} | None,
     "error": {"code": ..., "message": ..., "http_status": ...} | None,
     "audit_ref": "<audit_id>", "operation": "<name>",
     "replayed": True}   # only on idempotent replays
"""

import json
import sqlite3
import uuid

from amacg.canonical import canonical_json
from amacg.gateway.audit import ensure_audit_tables, log_action
from amacg.gateway.operations import (
    ALL_OPERATIONS,
    WRITE_OPERATIONS,
    checkpoint_create,
    continuity_retrieve,
    event_append,
    finding_register,
    handoff_accept,
    handoff_complete,
    handoff_create,
    integrity_verify,
    source_retrieve,
    task_discover,
    task_update_apply,
    task_update_propose,
)
from amacg.gateway.scope_enforcement import authorize

OPERATIONS = {
    "continuity.retrieve": continuity_retrieve,
    "task.discover": task_discover,
    "source.retrieve": source_retrieve,
    "finding.register": finding_register,
    "task.update.propose": task_update_propose,
    "task.update.apply": task_update_apply,
    "event.append": event_append,
    "checkpoint.create": checkpoint_create,
    "integrity.verify": integrity_verify,
    "handoff.create": handoff_create,
    "handoff.accept": handoff_accept,
    "handoff.complete": handoff_complete,
}

assert set(OPERATIONS) == set(ALL_OPERATIONS)

IDEMPOTENCY_DDL = """
CREATE TABLE IF NOT EXISTS amacg_idempotency_keys (
    agent_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    result TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (agent_id, operation, idempotency_key)
);
"""


def ensure_idempotency_tables(conn):
    """Create the idempotency table if missing (idempotent)."""
    conn.executescript(IDEMPOTENCY_DDL)
    conn.commit()


def _lookup_idempotency(conn, agent_id, operation, key):
    ensure_idempotency_tables(conn)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT result FROM amacg_idempotency_keys"
        " WHERE agent_id = ? AND operation = ? AND idempotency_key = ?",
        (agent_id, operation, key)).fetchone()
    if row is None:
        return None
    return json.loads(row["result"])


def _store_idempotency(conn, agent_id, operation, key, result, now):
    ensure_idempotency_tables(conn)
    conn.execute(
        "INSERT OR IGNORE INTO amacg_idempotency_keys"
        "(agent_id, operation, idempotency_key, result, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (agent_id, operation, key, canonical_json(result), now))
    conn.commit()


def _audit_denied(conn, agent_id, operation, audit_id, deny_reason,
                  detail=None):
    entry_detail = dict(detail or {})
    entry_detail["decision"] = "denied"
    entry_detail["deny_reason"] = deny_reason
    log_action(conn, agent_id, operation, result="denied",
               detail=entry_detail, audit_id=audit_id)


def dispatch(conn, agent_id, operation, params=None):
    """Route one request and return its structured result.

    ``params`` is a dict (may be None). ``idempotency_key`` inside
    ``params`` is envelope-level: it is stripped before the
    operation is called and is never passed to an operation
    function. Every path — allowed, denied, unknown operation,
    unexpected error — writes exactly one audit entry for the call
    (operations audit their own outcome; dispatch audits the paths
    that never reach an operation).
    """
    from datetime import datetime, timezone

    params = dict(params or {})
    audit_id = uuid.uuid4().hex
    ensure_audit_tables(conn)
    ensure_idempotency_tables(conn)
    func = OPERATIONS.get(operation)
    if func is None:
        _audit_denied(conn, agent_id, "unknown_operation", audit_id,
                      "unknown_operation",
                      {"operation": operation})
        return {"ok": False, "data": None,
                "error": {"code": "unknown_operation",
                          "message": "unknown operation: %r" % (operation,),
                          "http_status": 404},
                "audit_ref": audit_id, "operation": operation}
    idempotency_key = params.pop("idempotency_key", None)
    if idempotency_key is not None:
        try:
            uuid.UUID(str(idempotency_key))
        except (ValueError, AttributeError):
            _audit_denied(conn, agent_id, operation, audit_id,
                          "validation_failed",
                          {"reason": "idempotency_key must be a UUID"})
            return {"ok": False, "data": None,
                    "error": {"code": "validation_failed",
                              "message": "idempotency_key must be a UUID",
                              "http_status": 400},
                    "audit_ref": audit_id, "operation": operation}
        idempotency_key = str(idempotency_key)
    # Operation permission AND workstream scope are enforced here before
    # any operation/idempotency replay. Missing scope tables fail closed.
    allowed, deny_reason = authorize(
        conn, agent_id, operation, params.get("workstream_id"))
    if not allowed:
        _audit_denied(conn, agent_id, operation, audit_id, deny_reason,
                      {"workstream_id": params.get("workstream_id")})
        return {"ok": False, "data": None,
                "error": {"code": "no_permission",
                          "message": "agent %r is not permitted to perform"
                          " %r" % (agent_id, operation),
                          "http_status": 403},
                "audit_ref": audit_id, "operation": operation}
    if operation in WRITE_OPERATIONS and idempotency_key is not None:
        stored = _lookup_idempotency(conn, agent_id, operation,
                                     idempotency_key)
        if stored is not None:
            log_action(conn, agent_id, operation, result="allowed",
                       detail={"decision": "allowed", "replayed": True},
                       audit_id=audit_id)
            replayed = dict(stored)
            replayed["replayed"] = True
            replayed["audit_ref"] = audit_id
            replayed["operation"] = operation
            return replayed
    try:
        result = func(conn, agent_id, **params)
    except Exception as exc:  # noqa: BLE001 — dispatch must not leak
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        log_action(conn, agent_id, operation, result="error",
                   detail={"decision": "error",
                           "error": "%s: %s" % (type(exc).__name__, exc)},
                   audit_id=audit_id)
        return {"ok": False, "data": None,
                "error": {"code": "internal_error",
                          "message": "unexpected %s: %s"
                          % (type(exc).__name__, exc),
                          "http_status": 500},
                "audit_ref": audit_id, "operation": operation}
    if not isinstance(result, dict):
        log_action(conn, agent_id, operation, result="error",
                   detail={"decision": "error",
                           "error": "operation returned a non-dict"},
                   audit_id=audit_id)
        return {"ok": False, "data": None,
                "error": {"code": "internal_error",
                          "message": "operation returned a non-dict result",
                          "http_status": 500},
                "audit_ref": audit_id, "operation": operation}
    # Guarantee an audit entry per call: operations audit their own
    # outcome, so a missing audit_ref means the operation failed to
    # audit — write a fallback entry rather than leaving the call
    # untraced.
    if not result.get("audit_ref"):
        log_action(conn, agent_id, operation, result="allowed",
                   detail={"decision": "allowed",
                           "note": "fallback audit: operation did not"
                           " return an audit_ref"},
                   audit_id=audit_id)
        result = dict(result)
        result["audit_ref"] = audit_id
    result = dict(result)
    result.setdefault("operation", operation)
    if (operation in WRITE_OPERATIONS and idempotency_key is not None
            and result.get("ok")):
        _store_idempotency(conn, agent_id, operation, idempotency_key,
                           result, datetime.now(timezone.utc).isoformat())
    return result


__all__ = ["OPERATIONS", "dispatch", "ensure_idempotency_tables"]
