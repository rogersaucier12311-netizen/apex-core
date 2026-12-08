"""Storage operations — the ``storage.*`` gateway operations.

Four operations, following the conventions of
:mod:`amacg.gateway.operations` (same result envelope, permission
gate first, strict validation, one audit entry per call):

* ``storage.retrieve`` — read one record from a location, with
  provenance. Read-only apart from the audit row.
* ``storage.replicate`` — write one continuity record to a location
  (local append / Dropbox skip-and-record / Drive stage-only).
  Idempotent via the gateway's idempotency mechanism (see
  :mod:`amacg.storage.dispatch`); a cloud skip is a successful
  outcome (``"outcome": "skipped"``), never an error — a failed
  backup must never block the continuity write.
* ``storage.snapshot`` — snapshot a local SQLite store with the
  online backup API. Local only; cloud locations refuse with
  ``unsupported_location``.
* ``storage.verify`` — verify a location and report a verdict in the
  worker-B §2.7 vocabulary (CURRENT / BEHIND / STALE-DUMP /
  UNVERIFIED / FAIL). Read-only apart from the audit row.

Backends come from :mod:`amacg.storage.registry` (explicit
registration; nothing auto-discovered). Permission is the gateway
registry's ``check_permission`` — an agent needs an explicit grant
for the exact ``storage.*`` operation, exactly like the 12 core
operations. Scope enforcement (``gateway/scope_enforcement.py``)
is NOT wired in here either — same known gap as the core gateway
(H2); storage operations record the requested location in the audit
detail.

These operations are reached through
:func:`amacg.storage.dispatch.storage_dispatch`, NOT through
``amacg.gateway.service.dispatch`` — ``service.py`` is unmodified
by this package, and its ``OPERATIONS`` table is asserted equal to
the 12 core operations.
"""

import uuid
from datetime import datetime, timezone

from amacg.gateway.audit import log_action
from amacg.gateway.registry import check_permission
from amacg.storage.common import LOCATIONS, StorageError
from amacg.storage.registry import get_backend

OP_STORAGE_RETRIEVE = "storage.retrieve"
OP_STORAGE_REPLICATE = "storage.replicate"
OP_STORAGE_SNAPSHOT = "storage.snapshot"
OP_STORAGE_VERIFY = "storage.verify"

ALL_STORAGE_OPERATIONS = (
    OP_STORAGE_RETRIEVE, OP_STORAGE_REPLICATE,
    OP_STORAGE_SNAPSHOT, OP_STORAGE_VERIFY,
)

WRITE_STORAGE_OPERATIONS = frozenset((
    OP_STORAGE_REPLICATE, OP_STORAGE_SNAPSHOT,
))

MAX_RECORD_BYTES = 64 * 1024


def _now():
    return datetime.now(timezone.utc).isoformat()


def _new_audit_id():
    return uuid.uuid4().hex


def _ok(data, audit_ref):
    return {"ok": True, "data": data, "error": None, "audit_ref": audit_ref}


def _err(code, message, audit_ref, status):
    return {"ok": False, "data": None,
            "error": {"code": code, "message": message,
                      "http_status": status},
            "audit_ref": audit_ref}


def _audit(conn, agent_id, operation, decision, audit_id,
           target_type=None, target_id=None, detail=None):
    entry_detail = dict(detail or {})
    entry_detail.setdefault("decision", decision)
    log_action(conn, agent_id, operation, target_type=target_type,
               target_id=target_id, result=decision,
               detail=entry_detail, audit_id=audit_id)
    return audit_id


def _deny(conn, agent_id, operation, audit_id, code, message, status,
          deny_reason, target_type=None, target_id=None, detail=None):
    entry_detail = dict(detail or {})
    entry_detail["deny_reason"] = deny_reason
    _audit(conn, agent_id, operation, "denied", audit_id,
           target_type=target_type, target_id=target_id,
           detail=entry_detail)
    return _err(code, message, audit_id, status)


def _gate(conn, agent_id, operation, audit_id):
    if not check_permission(conn, agent_id, operation):
        return _deny(conn, agent_id, operation, audit_id,
                     "no_permission",
                     "agent %r is not permitted to perform %r"
                     % (agent_id, operation),
                     403, "no_permission")
    return None


class _ValidationError(ValueError):
    pass


def _check_unknown(params, allowed):
    unknown = sorted(set(params) - set(allowed))
    if unknown:
        raise _ValidationError("unknown parameter(s): %s"
                               % (", ".join(unknown),))


def _require(params, name):
    if name not in params or params[name] is None:
        raise _ValidationError("missing required parameter: %r" % (name,))
    return params[name]


def _as_str(value, name):
    if not isinstance(value, str) or not value:
        raise _ValidationError("%r must be a non-empty string" % (name,))
    return value


def _as_dict(value, name):
    if not isinstance(value, dict):
        raise _ValidationError("%r must be a JSON object" % (name,))
    return value


def _location(params):
    location = _as_str(_require(params, "location"), "location")
    if location not in LOCATIONS:
        raise _ValidationError(
            "unknown storage location %r (known: %s)"
            % (location, ", ".join(sorted(LOCATIONS))))
    return location


def _backend_or_deny(conn, agent_id, operation, audit_id, location):
    try:
        return get_backend(location), None
    except StorageError as exc:
        return None, _deny(conn, agent_id, operation, audit_id,
                           exc.code, exc.message, exc.http_status,
                           "storage_unavailable")


def _storage_error(conn, agent_id, operation, audit_id, exc):
    return _deny(conn, agent_id, operation, audit_id,
                 exc.code, exc.message, exc.http_status,
                 "storage_error")


# ---------------------------------------------------------------------------
# Op S1 — storage.retrieve
# ---------------------------------------------------------------------------

def storage_retrieve(conn, agent_id, **params):
    """Read one record from a location, with provenance."""
    operation = OP_STORAGE_RETRIEVE
    audit_id = _new_audit_id()
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"location", "record_id"})
        location = _location(params)
        record_id = _as_str(_require(params, "record_id"), "record_id")
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    backend, denied = _backend_or_deny(conn, agent_id, operation,
                                       audit_id, location)
    if denied is not None:
        return denied
    try:
        record = backend.read(record_id)
    except StorageError as exc:
        return _storage_error(conn, agent_id, operation, audit_id, exc)
    _audit(conn, agent_id, operation, "allowed", audit_id,
           target_type="storage_record", target_id=record_id,
           detail={"location": location})
    return _ok({"record": record}, audit_id)


# ---------------------------------------------------------------------------
# Op S2 — storage.replicate
# ---------------------------------------------------------------------------

def storage_replicate(conn, agent_id, **params):
    """Write one continuity record to a location.

    A cloud skip (Dropbox over-quota / unreachable) is a successful
    outcome with ``"outcome": "skipped"`` — the continuity write
    that asked for the replication proceeds; the skip is in the
    manifest and in the returned data.
    """
    operation = OP_STORAGE_REPLICATE
    audit_id = _new_audit_id()
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"location", "record", "idempotency_key"})
        location = _location(params)
        record = _as_dict(_require(params, "record"), "record")
        if "record_id" not in record or "payload" not in record:
            raise _ValidationError(
                "record must carry 'record_id' and 'payload'")
        from amacg.canonical import canonical_json
        if len(canonical_json(record).encode("utf-8")) > MAX_RECORD_BYTES:
            raise _ValidationError(
                "record exceeds %d bytes" % (MAX_RECORD_BYTES,))
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    backend, denied = _backend_or_deny(conn, agent_id, operation,
                                       audit_id, location)
    if denied is not None:
        return denied
    idempotency_key = params.get("idempotency_key")
    try:
        outcome = backend.write(record,
                                idempotency_key=idempotency_key)
    except StorageError as exc:
        return _storage_error(conn, agent_id, operation, audit_id, exc)
    _audit(conn, agent_id, operation, "allowed", audit_id,
           target_type="storage_record",
           target_id=record.get("record_id"),
           detail={"location": location,
                   "outcome": outcome.get("outcome")})
    return _ok(outcome, audit_id)


# ---------------------------------------------------------------------------
# Op S3 — storage.snapshot
# ---------------------------------------------------------------------------

def storage_snapshot(conn, agent_id, **params):
    """Snapshot a local SQLite store (online backup API). Local only."""
    operation = OP_STORAGE_SNAPSHOT
    audit_id = _new_audit_id()
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"location", "dest_dir", "label"})
        location = _location(params)
        dest_dir = _as_str(_require(params, "dest_dir"), "dest_dir")
        label = params.get("label")
        if label is not None:
            _as_str(label, "label")
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    backend, denied = _backend_or_deny(conn, agent_id, operation,
                                       audit_id, location)
    if denied is not None:
        return denied
    try:
        report = backend.snapshot(dest_dir, label=label)
    except StorageError as exc:
        return _storage_error(conn, agent_id, operation, audit_id, exc)
    _audit(conn, agent_id, operation, "allowed", audit_id,
           target_type="storage_snapshot",
           detail={"location": location, "dest": report.get("dest")})
    return _ok({"snapshot": report}, audit_id)


# ---------------------------------------------------------------------------
# Op S4 — storage.verify
# ---------------------------------------------------------------------------

def storage_verify(conn, agent_id, **params):
    """Verify a location; report a verdict in the §2.7 vocabulary."""
    operation = OP_STORAGE_VERIFY
    audit_id = _new_audit_id()
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"location"})
        location = _location(params)
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    backend, denied = _backend_or_deny(conn, agent_id, operation,
                                       audit_id, location)
    if denied is not None:
        return denied
    try:
        result = backend.verify()
    except StorageError as exc:
        return _storage_error(conn, agent_id, operation, audit_id, exc)
    _audit(conn, agent_id, operation, "allowed", audit_id,
           detail={"location": location,
                   "verdict": result.get("verdict")})
    return _ok(result, audit_id)
