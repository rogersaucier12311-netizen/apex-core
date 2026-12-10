"""Dispatch entry point for the ``storage.*`` operations.

Mirrors :func:`amacg.gateway.service.dispatch` exactly in shape —
same result envelope, same operation-permission and workstream-scope enforcement, same idempotency
discipline, same one-audit-entry-per-call guarantee — for the four
storage operations in :mod:`amacg.storage.operations`. It exists as
a separate entry point because ``amacg/gateway/service.py`` is NOT
modified by this package (its ``OPERATIONS`` table is asserted equal
to the 12 core operations); storage operations are registered here,
not there.

Idempotency is the gateway's own mechanism, reused — not a second
one: the idempotency table and lookup/store helpers are imported
from :mod:`amacg.gateway.service`
(``amacg_idempotency_keys``; replay returns the original result with
``"replayed": true`` and writes nothing twice). Only successful
write results are stored; a replay is still permission-checked and
still audited, exactly as in the core dispatch.
"""

import sqlite3
import uuid
from datetime import datetime, timezone

from amacg.gateway.audit import ensure_audit_tables, log_action
from amacg.gateway.scope_enforcement import authorize
from amacg.gateway.service import (
    _lookup_idempotency,
    _store_idempotency,
    ensure_idempotency_tables,
)
from amacg.storage.operations import (
    ALL_STORAGE_OPERATIONS,
    WRITE_STORAGE_OPERATIONS,
    storage_replicate,
    storage_retrieve,
    storage_snapshot,
    storage_verify,
)

STORAGE_OPERATIONS = {
    "storage.retrieve": storage_retrieve,
    "storage.replicate": storage_replicate,
    "storage.snapshot": storage_snapshot,
    "storage.verify": storage_verify,
}

assert set(STORAGE_OPERATIONS) == set(ALL_STORAGE_OPERATIONS)


def _audit_denied(conn, agent_id, operation, audit_id, deny_reason,
                  detail=None):
    entry_detail = dict(detail or {})
    entry_detail["decision"] = "denied"
    entry_detail["deny_reason"] = deny_reason
    log_action(conn, agent_id, operation, result="denied",
               detail=entry_detail, audit_id=audit_id)


def storage_dispatch(conn, agent_id, operation, params=None):
    """Route one ``storage.*`` request and return its structured result.

    ``params`` is a dict (may be None). ``idempotency_key`` inside
    ``params`` is envelope-level: it is stripped before the operation
    is called and is never passed to an operation function — except
    that ``storage.replicate`` receives it as the adapter-level key,
    so a replay is idempotent at both the dispatch layer and the
    adapter layer. Every path writes exactly one audit entry.
    """
    params = dict(params or {})
    audit_id = uuid.uuid4().hex
    ensure_audit_tables(conn)
    ensure_idempotency_tables(conn)
    func = STORAGE_OPERATIONS.get(operation)
    if func is None:
        _audit_denied(conn, agent_id, "unknown_operation", audit_id,
                      "unknown_operation",
                      {"operation": operation})
        return {"ok": False, "data": None,
                "error": {"code": "unknown_operation",
                          "message": "unknown operation: %r" % (operation,),
                          "http_status": 404},
                "audit_ref": audit_id, "operation": operation}
    # workstream_id is a gateway envelope field used for scope checks;
    # it is not part of the storage adapter's operation contract.
    workstream_id = params.pop("workstream_id", None)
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
    allowed, deny_reason = authorize(conn, agent_id, operation, workstream_id)
    if not allowed:
        _audit_denied(conn, agent_id, operation, audit_id, deny_reason,
                      {"workstream_id": workstream_id})
        return {"ok": False, "data": None,
                "error": {"code": "no_permission",
                          "message": "agent %r is not permitted to perform"
                          " %r" % (agent_id, operation),
                          "http_status": 403},
                "audit_ref": audit_id, "operation": operation}
    if operation in WRITE_STORAGE_OPERATIONS and idempotency_key is not None:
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
    # storage.replicate needs the key at adapter level too (the
    # adapter's own UNIQUE idempotency_key is the second line of
    # defence for the same replay); other operations never see it.
    call_params = dict(params)
    if operation == "storage.replicate" and idempotency_key is not None:
        call_params["idempotency_key"] = idempotency_key
    try:
        result = func(conn, agent_id, **call_params)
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
    if (operation in WRITE_STORAGE_OPERATIONS and idempotency_key is not None
            and result.get("ok")):
        _store_idempotency(conn, agent_id, operation, idempotency_key,
                           result, datetime.now(timezone.utc).isoformat())
    return result


__all__ = ["STORAGE_OPERATIONS", "storage_dispatch"]
