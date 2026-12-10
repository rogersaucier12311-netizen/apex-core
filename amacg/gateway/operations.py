"""AMACG gateway operations layer — the 10 operations of DESIGN §3.

Stdlib only. No network calls. All functions take an explicit
``sqlite3`` connection to the local mirror (the only database any
dev/test run touches) plus an ``agent_id``; there are no globals and
no implicit connections.

Every operation:

* checks permission first via :func:`amacg.gateway.registry.check_permission`
  (default deny — unknown agent, revoked agent, or missing grant is
  denied);
* validates its inputs (unknown fields, bad types, bad enums, length
  and size caps, unresolvable references are all rejected);
* writes an audit-log entry for allowed AND denied attempts (via
  :func:`amacg.gateway.audit.log_action`), and returns the audit
  entry's id as ``audit_ref``;
* never mutates history — no UPDATE/DELETE on ``continuity_events``
  (append-only), and ``tasks`` rows change only through an approved
  proposal (op 6);
* refuses writes when the event chain does not verify first.

Result envelope (every operation returns this shape)::

    {"ok": True|False,
     "data": {...} | None,
     "error": {"code": ..., "message": ..., "http_status": ...} | None,
     "audit_ref": "<audit_id>"}

``error["http_status"]`` mirrors the HTTP code the design assigns to
the failure (400 validation, 403 permission / separation of duties,
404 not found, 409 conflict, 503 integrity) for the future transport
adapter; there is no HTTP layer in this wave.

TEST-ONLY HASH RULE: every hash computed here over seeded or test
data is a LOCAL test fixture (``amacg.canonical`` construction).
It is NOT a live Supabase value and must never be presented as one.
The production hash construction is unconfirmed (design Q2); the
mirror uses the ``handoff-core`` construction labelled TEST-ONLY.

Canonicalization (what the hashes commit to): see
``amacg.canonical`` — ``canonical_json`` is ``json.dumps(value,
sort_keys=True, separators=(",", ":"), ensure_ascii=False)``; an
event hash is ``sha256(canonical_json(content +
{"previous_event_hash": P}))`` where ``content`` is the row's fields
with JSON TEXT columns parsed, excluding ``event_id``,
``event_hash`` and ``previous_event_hash``. A checkpoint's
``integrity_hash`` is ``sha256(canonical_json(checkpoint content))``
over its own fields including the supersede link, excluding
``checkpoint_id`` and ``integrity_hash``.

Design-contract deviations (each is labelled here, not silent):

1. **Per-workstream scope is not enforced.** The design (§2.3)
   grants permissions per (operation, scope), but the foundation
   registry (``amacg.gateway.registry``) stores only (agent,
   operation) with no scope column, and ``check_permission`` takes
   no scope. Operations therefore enforce the operation-level
   grant and record the requested ``workstream_id`` in the audit
   detail; workstream scoping needs a registry schema change
   (foundation worker / design amendment), not an operations-layer
   workaround.
2. **Proposals / handoffs / idempotency tables are created here.**
   The foundation did not create the ``amacg``-side tables, so
   :func:`ensure_operations_tables` creates ``amacg_proposals`` and
   ``amacg_handoffs`` (and ``service.py`` creates
   ``amacg_idempotency_keys``). Column sets follow design §1.4;
   ``amacg_handoffs`` additionally carries ``accepted_by`` and
   ``outcome`` (the design's transition detail has nowhere else
   to live in the row).
3. **Audit is a separate transaction from the operation.**
   ``log_action`` owns its own ``BEGIN IMMEDIATE``/commit, so an
   operation's writes and its audit row cannot be one atomic
   transaction without changing ``audit.py`` (owned by the
   foundation worker). Operations commit first, then audit
   immediately after; a crash between the two could leave an
   operation without its audit row. ``service.dispatch`` guarantees
   an audit entry per call on the normal path.
4. **Owner identity for the separation-of-duties exemption.**
   The registry stores no agent kind, so the owner agent is
   identified by agent id ``"owner-operator"`` — the dev seed
   owner agent of design §2.1. Production owner identification
   is a staging-gate item (design Q7/Q8).
5. **``integrity.verify`` counts check.** No stored last-known-good
   counts exist in the mirror, so the ``counts`` check verifies
   chain completeness (``continuity_events`` row count equals the
   head ``sequence_no``) and reports per-table counts; the
   production last-known-good comparison is a staging-gate item.
6. **Secret-field scan vs the ``key_facts`` field.** The design
   (§5.2) rejects a handoff bundle containing a field named
   ``*key*``/``*token*``/``*secret*``/``*password*`` — but its own
   §5.2 bundle shape specifies a ``key_facts`` field, which a
   literal substring rule would reject. The implementation exempts
   the specified ``key_facts`` field name and otherwise rejects
   keys containing ``password``/``secret``/``token``, or ``key``
   as a whole key / ``_key`` suffix (e.g. ``api_key``).
7. **Handoff expiry on accept.** An expired handoff transitions
   to ``expired`` in the database and the accept is refused with
   ``handoff_expired``; no continuity event is written for the
   expiry itself — expiry events belong to the gateway sweep
   (design §5.3), not to the accept path.
8. **``task_changed_since_proposal`` has no event.** The design
   specifies the 409 and the proposal → ``superseded`` transition
   but no event type for this path, so the refusal is recorded in
   the audit log only.
9. **Event-type filter on retrieval.** ``continuity.retrieve``
   accepts any non-empty ``event_type`` filter: design §3.7 says
   reading event types written by other producers is unrestricted
   by the gateway vocabulary. ``event.append`` enforces the
   controlled vocabulary.
10. **Registry has no ``suspended`` status** (only ``active`` /
    ``revoked``). Any non-``active`` status is denied, so a
    future ``suspended`` status would also deny.
"""

import re
import sqlite3
import uuid
from datetime import datetime, timezone

from amacg.canonical import (
    GENESIS,
    canonical_json,
    compute_checkpoint_hash,
    compute_event_hash,
    parse_json_text,
    sha256_hex,
)
from amacg.gateway.audit import log_action
from amacg.gateway.integrity import (
    verify_checkpoint_chain,
    verify_event_chain,
    verify_references,
)
from amacg.gateway.registry import check_permission, get_agent

GATEWAY_VERSION = "0.1"
TRANSPORT_NAME = "in-process"

# Operation names (design §3).
OP_CONTINUITY_RETRIEVE = "continuity.retrieve"
OP_TASK_DISCOVER = "task.discover"
OP_SOURCE_RETRIEVE = "source.retrieve"
OP_FINDING_REGISTER = "finding.register"
OP_TASK_UPDATE_PROPOSE = "task.update.propose"
OP_TASK_UPDATE_APPLY = "task.update.apply"
OP_EVENT_APPEND = "event.append"
OP_CHECKPOINT_CREATE = "checkpoint.create"
OP_INTEGRITY_VERIFY = "integrity.verify"
OP_HANDOFF_CREATE = "handoff.create"
OP_HANDOFF_ACCEPT = "handoff.accept"
OP_HANDOFF_COMPLETE = "handoff.complete"

ALL_OPERATIONS = (
    OP_CONTINUITY_RETRIEVE, OP_TASK_DISCOVER, OP_SOURCE_RETRIEVE,
    OP_FINDING_REGISTER, OP_TASK_UPDATE_PROPOSE, OP_TASK_UPDATE_APPLY,
    OP_EVENT_APPEND, OP_CHECKPOINT_CREATE, OP_INTEGRITY_VERIFY,
    OP_HANDOFF_CREATE, OP_HANDOFF_ACCEPT, OP_HANDOFF_COMPLETE,
)

# Operations that write (used by service.dispatch for idempotency).
WRITE_OPERATIONS = frozenset((
    OP_FINDING_REGISTER, OP_TASK_UPDATE_PROPOSE, OP_TASK_UPDATE_APPLY,
    OP_EVENT_APPEND, OP_CHECKPOINT_CREATE,
    OP_HANDOFF_CREATE, OP_HANDOFF_ACCEPT, OP_HANDOFF_COMPLETE,
))

# Controlled event-type vocabulary for gateway-written events (§3.7).
EVENT_TYPE_VOCABULARY = frozenset((
    "finding.registered",
    "task.update.proposed", "task.update.applied", "task.update.rejected",
    "gateway.agent_registered", "gateway.permission_granted",
    "gateway.permission_revoked", "gateway.agent_suspended",
    "gateway.agent_revoked", "gateway.integrity_failed",
    "gateway.integrity_verified", "checkpoint.created",
    "handoff.created", "handoff.accepted", "handoff.completed",
    "gateway.note",
))

# Fields a proposal may change (§3.5). Everything else is rejected.
PROPOSABLE_TASK_FIELDS = frozenset((
    "status", "evidence", "metadata", "acceptance_criteria",
))
# These values are pinned to the live agios.tasks CHECK contract.
TASK_STATUSES = frozenset((
    "backlog", "planned", "ready", "active", "blocked",
    "verification", "completed", "deferred",
))
BUILD_LEVELS = frozenset(("atomic", "module", "service", "node", "workflow", "system"))

# Proposal statuses (§1.4).
PROPOSAL_OPEN = "open"
PROPOSAL_APPROVED = "approved"
PROPOSAL_REJECTED = "rejected"
PROPOSAL_APPLIED = "applied"
PROPOSAL_SUPERSEDED = "superseded"

# Handoff states (§1.4).
HANDOFF_OPEN = "open"
HANDOFF_ACCEPTED = "accepted"
HANDOFF_COMPLETED = "completed"
HANDOFF_EXPIRED = "expired"
HANDOFF_REJECTED = "rejected"

# Owner agent id for the separation-of-duties exemption (§3.6).
# See deviation 4 in the module docstring.
OWNER_AGENT_IDS = frozenset(("owner-operator",))

# Size caps (design §3).
MAX_TITLE = 200
MAX_SUMMARY = 2000
MAX_RATIONALE = 4000
MAX_EXECUTIVE_SUMMARY = 4000
MAX_REVIEW_NOTE = 2000
MAX_OUTCOME = 2000
MAX_FINDING_BYTES = 32 * 1024
MAX_EVENT_PAYLOAD_BYTES = 64 * 1024
MAX_CHECKPOINT_PAYLOAD_BYTES = 256 * 1024
MAX_HANDOFF_BUNDLE_BYTES = 64 * 1024
MAX_LIST_LIMIT = 100
DEFAULT_LIST_LIMIT = 50
# Working cap for ready_only discovery (computed in Python).
DISCOVERY_WORKING_CAP = 1000

PROPOSALS_DDL = """
CREATE TABLE IF NOT EXISTS amacg_proposals (
    proposal_id TEXT PRIMARY KEY,
    proposed_by_agent_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    proposed_change TEXT NOT NULL,
    rationale TEXT NOT NULL,
    source_refs TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'open',
    reviewed_by TEXT,
    reviewed_at TEXT,
    review_note TEXT,
    continuity_event_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_proposals_target
    ON amacg_proposals (target_type, target_id);
CREATE INDEX IF NOT EXISTS idx_proposals_status
    ON amacg_proposals (status);
"""

HANDOFFS_DDL = """
CREATE TABLE IF NOT EXISTS amacg_handoffs (
    handoff_id TEXT PRIMARY KEY,
    from_agent_id TEXT NOT NULL,
    to_agent_id TEXT NOT NULL,
    task_id TEXT,
    workstream_id TEXT NOT NULL,
    context_bundle TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'open',
    expires_at TEXT,
    continuity_event_id TEXT,
    accepted_by TEXT,
    outcome TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_handoffs_state
    ON amacg_handoffs (state);
CREATE INDEX IF NOT EXISTS idx_handoffs_to_agent
    ON amacg_handoffs (to_agent_id);
"""


def ensure_operations_tables(conn):
    """Create the amacg-side proposals/handoffs tables if missing.

    Idempotent. Called by every write operation that needs these
    tables; the foundation layer does not create them.
    """
    conn.executescript(PROPOSALS_DDL)
    conn.executescript(HANDOFFS_DDL)
    conn.commit()


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

class _ValidationError(ValueError):
    """Raised for any input that fails validation (→ 400)."""


class _IntegrityError(ValueError):
    """Raised when a write is refused because a chain does not verify."""


class _NotFoundError(ValueError):
    """Raised when a referenced row does not exist (→ 404)."""


class _ConflictError(ValueError):
    """Raised for state conflicts (→ 409)."""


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
    """Append one audit entry; returns the audit id."""
    entry_detail = dict(detail or {})
    entry_detail.setdefault("decision", decision)
    log_action(conn, agent_id, operation, target_type=target_type,
               target_id=target_id, result=decision,
               detail=entry_detail, audit_id=audit_id)
    return audit_id


def _deny(conn, agent_id, operation, audit_id, code, message, status,
          deny_reason, target_type=None, target_id=None, detail=None):
    """Audit a denial and build its result dict."""
    entry_detail = dict(detail or {})
    entry_detail["deny_reason"] = deny_reason
    _audit(conn, agent_id, operation, "denied", audit_id,
           target_type=target_type, target_id=target_id,
           detail=entry_detail)
    return _err(code, message, audit_id, status)


def _gate(conn, agent_id, operation, audit_id):
    """Permission check. Returns None if allowed, else the denial result.

    Permission is checked first, before any validation (default deny).
    """
    if not check_permission(conn, agent_id, operation):
        return _deny(conn, agent_id, operation, audit_id,
                     "no_permission",
                     "agent %r is not permitted to perform %r"
                     % (agent_id, operation),
                     403, "no_permission")
    return None


def _begin_write(conn):
    """Open a single-writer transaction (``BEGIN IMMEDIATE``)."""
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError:
        # A stray transaction was open (e.g. a prior SELECT left the
        # connection mid-transaction); clear it and retry.
        conn.rollback()
        conn.execute("BEGIN IMMEDIATE")


def _safe_json(text, default=None):
    """Parse a JSON TEXT column value; malformed text returns the raw
    text instead of raising (reads must not fail on stored data)."""
    try:
        return parse_json_text(text, default)
    except ValueError:
        return text


def _json_bytes(value):
    return len(canonical_json(value).encode("utf-8"))


def _is_owner(agent_id):
    return agent_id in OWNER_AGENT_IDS


# --- validation helpers ----------------------------------------------------

def _check_unknown(params, allowed):
    unknown = sorted(set(params) - set(allowed))
    if unknown:
        raise _ValidationError("unknown parameter(s): %s"
                               % (", ".join(unknown),))


def _require(params, name):
    if name not in params or params[name] is None:
        raise _ValidationError("missing required parameter: %r" % (name,))
    return params[name]


def _as_str(value, name, max_len=None):
    if not isinstance(value, str) or not value:
        raise _ValidationError("%r must be a non-empty string" % (name,))
    if max_len is not None and len(value) > max_len:
        raise _ValidationError("%r exceeds %d characters"
                               % (name, max_len))
    return value


def _as_opt_str(value, name, max_len=None):
    if value is None:
        return None
    return _as_str(value, name, max_len=max_len)


def _as_dict(value, name):
    if not isinstance(value, dict):
        raise _ValidationError("%r must be a JSON object" % (name,))
    return value


def _as_list(value, name):
    if not isinstance(value, list):
        raise _ValidationError("%r must be a JSON array" % (name,))
    return value


def _as_bool(value, name):
    if not isinstance(value, bool):
        raise _ValidationError("%r must be a boolean" % (name,))
    return value


def _as_int(value, name, minimum=None, maximum=None):
    if isinstance(value, bool) or not isinstance(value, int):
        raise _ValidationError("%r must be an integer" % (name,))
    if minimum is not None and value < minimum:
        raise _ValidationError("%r must be >= %d" % (name, minimum))
    if maximum is not None and value > maximum:
        raise _ValidationError("%r must be <= %d" % (name, maximum))
    return value


def _as_uuid(value, name):
    if not isinstance(value, str):
        raise _ValidationError("%r must be a UUID string" % (name,))
    try:
        uuid.UUID(value)
    except (ValueError, AttributeError):
        raise _ValidationError("%r is not a valid UUID: %r"
                               % (name, value))
    return value


def _as_iso_datetime(value, name):
    if not isinstance(value, str) or not value:
        raise _ValidationError("%r must be an ISO-8601 datetime string"
                               % (name,))
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise _ValidationError("%r is not a valid ISO-8601 datetime: %r"
                               % (name, value))
    if parsed.tzinfo is None:
        raise _ValidationError("%r must carry a timezone offset" % (name,))
    return value


def _limit(params):
    return _as_int(params.get("limit", DEFAULT_LIST_LIMIT), "limit",
                   minimum=1, maximum=MAX_LIST_LIMIT)


def _cursor_offset(params):
    cursor = params.get("cursor")
    if cursor is None:
        return 0
    if isinstance(cursor, int) and not isinstance(cursor, bool):
        offset = cursor
    elif isinstance(cursor, str) and cursor.isdigit():
        offset = int(cursor)
    else:
        raise _ValidationError("cursor must be a non-negative integer")
    if offset < 0:
        raise _ValidationError("cursor must be a non-negative integer")
    return offset


# --- row helpers -----------------------------------------------------------

def _fetch_one(conn, sql, params=()):
    conn.row_factory = sqlite3.Row
    return conn.execute(sql, params).fetchone()


def _workstream(conn, workstream_id):
    return _fetch_one(conn,
                      "SELECT * FROM workstreams WHERE workstream_id = ?",
                      (workstream_id,))


def _require_workstream(conn, workstream_id):
    if _workstream(conn, workstream_id) is None:
        raise _ValidationError("unknown workstream_id: %r"
                               % (workstream_id,))


def _event_to_dict(row):
    return {
        "event_id": row["event_id"],
        "sequence_no": row["sequence_no"],
        "occurred_at": row["occurred_at"],
        "recorded_at": row["recorded_at"],
        "event_type": row["event_type"],
        "workstream_id": row["workstream_id"],
        "title": row["title"],
        "summary": row["summary"],
        "payload": _safe_json(row["payload"], None),
        "source_refs": _safe_json(row["source_refs"], None),
        "provenance": _safe_json(row["provenance"], None),
        "previous_event_hash": row["previous_event_hash"],
        "event_hash": row["event_hash"],
    }


def _checkpoint_to_dict(row):
    return {
        "checkpoint_id": row["checkpoint_id"],
        "checkpoint_name": row["checkpoint_name"],
        "version": row["version"],
        "created_at": row["created_at"],
        "state": _safe_json(row["state"], None),
        "executive_summary": row["executive_summary"],
        "checkpoint_payload": _safe_json(row["checkpoint_payload"], None),
        "source_refs": _safe_json(row["source_refs"], None),
        "integrity_hash": row["integrity_hash"],
        "supersedes_checkpoint_id": row["supersedes_checkpoint_id"],
    }


def _task_to_dict(row, ready=None, blocked_by=None):
    task = {
        "task_id": row["task_id"],
        "workstream_id": row["workstream_id"],
        "parent_task_id": row["parent_task_id"],
        "title": row["title"],
        "objective": row["objective"],
        "status": row["status"],
        "priority": row["priority"],
        "execution_lane": row["execution_lane"],
        "build_level": row["build_level"],
        "depends_on": _safe_json(row["depends_on"], []),
        "acceptance_criteria": _safe_json(row["acceptance_criteria"], None),
        "evidence": _safe_json(row["evidence"], None),
        "metadata": _safe_json(row["metadata"], None),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if ready is not None:
        task["ready"] = ready
        task["blocked_by"] = blocked_by or []
    return task


def _source_to_dict(row):
    return {
        "source_id": row["source_id"],
        "original_name": row["original_name"],
        "source_type": row["source_type"],
        "storage_uri": row["storage_uri"],
        "content_type": row["content_type"],
        "byte_size": row["byte_size"],
        "sha256": row["sha256"],
        "source_created_at": row["source_created_at"],
        "ingested_at": row["ingested_at"],
        "processing_state": row["processing_state"],
        "metadata": _safe_json(row["metadata"], None),
    }


# --- source_ref resolution -------------------------------------------------

_REF_TABLES = {
    "source": ("source_registry", "source_id"),
    "event": ("continuity_events", "event_id"),
    "task": ("tasks", "task_id"),
    "artifact": ("artifact_registry", "artifact_id"),
    "proposal": ("amacg_proposals", "proposal_id"),
}


def _ref_exists(conn, kind, ref_id):
    table, column = _REF_TABLES[kind]
    try:
        row = conn.execute(
            "SELECT 1 FROM %s WHERE %s = ? LIMIT 1" % (table, column),
            (ref_id,)).fetchone()
    except sqlite3.OperationalError:
        # Table missing (e.g. proposals table never created): the ref
        # cannot resolve — fail closed.
        return False
    return row is not None


def _resolve_ref_kind(conn, ref_id):
    for kind in ("source", "event", "task", "artifact", "proposal"):
        if _ref_exists(conn, kind, ref_id):
            return kind
    return None


def _normalise_source_refs(conn, refs):
    """Normalise caller-supplied refs to [{"kind", "id"}].

    Bare string ids are resolved against source_registry,
    continuity_events, tasks, artifact_registry, then proposals.
    Any unresolvable ref is rejected (no dangling pointers).
    """
    if refs is None:
        return []
    _as_list(refs, "source_refs")
    out = []
    for ref in refs:
        if isinstance(ref, dict):
            kind = ref.get("kind")
            ref_id = ref.get("id")
            if kind not in _REF_TABLES:
                raise _ValidationError(
                    "source_ref kind must be one of %s, got %r"
                    % (sorted(_REF_TABLES), kind))
            if not isinstance(ref_id, str) or not ref_id:
                raise _ValidationError(
                    "source_ref id must be a non-empty string")
            if not _ref_exists(conn, kind, ref_id):
                raise _ValidationError(
                    "unresolvable source_ref: %s %r" % (kind, ref_id))
            out.append({"kind": kind, "id": ref_id})
        elif isinstance(ref, str):
            kind = _resolve_ref_kind(conn, ref)
            if kind is None:
                raise _ValidationError(
                    "unresolvable source_ref: %r" % (ref,))
            out.append({"kind": kind, "id": ref})
        else:
            raise _ValidationError(
                "source_refs entries must be strings or "
                "{kind, id} objects")
    return out


# --- chain helpers ---------------------------------------------------------

def _chain_head(conn):
    return _fetch_one(
        conn,
        "SELECT sequence_no, event_hash FROM continuity_events"
        " ORDER BY sequence_no DESC LIMIT 1")


def _require_chain_ok(conn):
    """Raise _IntegrityError unless the event chain verifies.

    An empty chain is the genesis case and passes (the first event
    will use the GENESIS marker).
    """
    if _chain_head(conn) is None:
        return
    ok, problems = verify_event_chain(conn)
    if not ok:
        raise _IntegrityError(
            "event chain does not verify: %s" % ("; ".join(problems[:3]),))


def _append_event(conn, *, agent_id, audit_id, operation, workstream_id,
                  event_type, title, summary, detail, proposal_id=None,
                  task_id=None, artifact_id=None, handoff_id=None,
                  source_refs=None, occurred_at=None):
    """Insert one ``continuity_events`` row inside the caller's open
    transaction. Linkage (``sequence_no`` = max+1,
    ``previous_event_hash`` = live head) is read from the live chain
    inside the transaction; the hash is computed at insert time from
    the row's canonical content plus the previous hash. Returns the
    new event's public fields. The caller must already hold the
    write lock and must have verified the chain.
    """
    head = _chain_head(conn)
    if head is None:
        sequence_no, previous_hash = 1, GENESIS
    else:
        sequence_no = head["sequence_no"] + 1
        previous_hash = head["event_hash"]
    now = _now()
    occurred = occurred_at or now
    request_hash = sha256_hex(canonical_json({
        "operation": operation,
        "agent_id": agent_id,
        "workstream_id": workstream_id,
        "event_type": event_type,
        "title": title,
    }))
    payload = {
        "kind": event_type,
        "agent_id": agent_id,
        "detail": detail,
        "proposal_id": proposal_id,
        "task_id": task_id,
        "artifact_id": artifact_id,
        "handoff_id": handoff_id,
    }
    provenance = {
        "gateway": "amacg",
        "gateway_version": GATEWAY_VERSION,
        "agent_id": agent_id,
        "transport": TRANSPORT_NAME,
        "audit_id": audit_id,
        "request_hash": request_hash,
    }
    row = {
        "sequence_no": sequence_no,
        "occurred_at": occurred,
        "recorded_at": now,
        "event_type": event_type,
        "workstream_id": workstream_id,
        "title": title,
        "summary": summary,
        "payload": canonical_json(payload),
        "source_refs": canonical_json(source_refs or []),
        "provenance": canonical_json(provenance),
    }
    event_hash = compute_event_hash(row, previous_hash)
    event_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO continuity_events"
        "(event_id, sequence_no, occurred_at, recorded_at, event_type,"
        " workstream_id, title, summary, payload, source_refs,"
        " provenance, previous_event_hash, event_hash)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (event_id, sequence_no, occurred, now, event_type, workstream_id,
         title, summary, row["payload"], row["source_refs"],
         row["provenance"], previous_hash, event_hash),
    )
    return {
        "event_id": event_id,
        "sequence_no": sequence_no,
        "event_hash": event_hash,
        "previous_event_hash": previous_hash,
        "recorded_at": now,
    }


# ---------------------------------------------------------------------------
# Op 1 — continuity.retrieve
# ---------------------------------------------------------------------------

def continuity_retrieve(conn, agent_id, **params):
    """Fetch events (by id / workstream / sequence range) and
    checkpoints (by id). Read-only apart from the audit row."""
    operation = OP_CONTINUITY_RETRIEVE
    audit_id = _new_audit_id()
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"workstream_id", "event_type",
                                "from_sequence", "to_sequence", "event_id",
                                "checkpoint_id", "limit", "cursor"})
        limit = _limit(params)
        offset = _cursor_offset(params)
        event_id = params.get("event_id")
        checkpoint_id = params.get("checkpoint_id")
        workstream_id = params.get("workstream_id")
        event_type = params.get("event_type")
        from_seq = params.get("from_sequence")
        to_seq = params.get("to_sequence")
        if event_id is not None:
            _as_uuid(event_id, "event_id")
        if checkpoint_id is not None:
            _as_uuid(checkpoint_id, "checkpoint_id")
        if workstream_id is not None:
            _as_str(workstream_id, "workstream_id")
            _require_workstream(conn, workstream_id)
        if event_type is not None:
            _as_str(event_type, "event_type")
        if from_seq is not None:
            _as_int(from_seq, "from_sequence", minimum=1)
        if to_seq is not None:
            _as_int(to_seq, "to_sequence", minimum=1)
        if (from_seq is not None and to_seq is not None
                and from_seq > to_seq):
            raise _ValidationError(
                "from_sequence must be <= to_sequence")
        if (event_id is None and checkpoint_id is None
                and workstream_id is None and from_seq is None
                and to_seq is None):
            raise _ValidationError(
                "at least one selector is required: event_id,"
                " checkpoint_id, workstream_id, or a sequence range")
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    if event_id is not None:
        row = _fetch_one(conn,
                         "SELECT * FROM continuity_events WHERE event_id = ?",
                         (event_id,))
        if row is None:
            _audit(conn, agent_id, operation, "allowed", audit_id,
                   target_type="continuity_events", target_id=event_id,
                   detail={"outcome": "not_found"})
            return _err("not_found", "no continuity event %r" % (event_id,),
                        audit_id, 404)
        _audit(conn, agent_id, operation, "allowed", audit_id,
               target_type="continuity_events", target_id=event_id,
               detail={"rows": 1})
        return _ok({"events": [_event_to_dict(row)],
                    "next_cursor": None, "total_in_range": 1}, audit_id)
    if checkpoint_id is not None:
        row = _fetch_one(
            conn,
            "SELECT * FROM continuity_checkpoints WHERE checkpoint_id = ?",
            (checkpoint_id,))
        if row is None:
            _audit(conn, agent_id, operation, "allowed", audit_id,
                   target_type="continuity_checkpoints",
                   target_id=checkpoint_id, detail={"outcome": "not_found"})
            return _err("not_found",
                        "no checkpoint %r" % (checkpoint_id,),
                        audit_id, 404)
        _audit(conn, agent_id, operation, "allowed", audit_id,
               target_type="continuity_checkpoints", target_id=checkpoint_id,
               detail={"rows": 1})
        return _ok({"checkpoint": _checkpoint_to_dict(row)}, audit_id)
    clauses = []
    args = []
    if workstream_id is not None:
        clauses.append("workstream_id = ?")
        args.append(workstream_id)
    if event_type is not None:
        clauses.append("event_type = ?")
        args.append(event_type)
    if from_seq is not None:
        clauses.append("sequence_no >= ?")
        args.append(from_seq)
    if to_seq is not None:
        clauses.append("sequence_no <= ?")
        args.append(to_seq)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    total = conn.execute(
        "SELECT COUNT(*) FROM continuity_events" + where, args).fetchone()[0]
    rows = conn.execute(
        "SELECT * FROM continuity_events" + where +
        " ORDER BY sequence_no LIMIT ? OFFSET ?",
        args + [limit, offset]).fetchall()
    next_cursor = None
    if offset + len(rows) < total:
        next_cursor = str(offset + len(rows))
    _audit(conn, agent_id, operation, "allowed", audit_id,
           detail={"rows": len(rows), "workstream_id": workstream_id})
    return _ok({"events": [_event_to_dict(r) for r in rows],
                "next_cursor": next_cursor,
                "total_in_range": total}, audit_id)


# ---------------------------------------------------------------------------
# Op 2 — task.discover
# ---------------------------------------------------------------------------

def _task_readiness(conn, task_row):
    """Compute (ready, blocked_by) for one task row from live data.

    A task is ready when it is not already completed and every UUID
    in ``depends_on`` resolves to a task whose status is
    ``completed``. A dependency that does not exist counts as
    blocking (never trusted from a caller's claim).
    """
    depends = _safe_json(task_row["depends_on"], [])
    if not isinstance(depends, list):
        depends = []
    blocked_by = []
    for dep_id in depends:
        dep = _fetch_one(conn, "SELECT status FROM tasks WHERE task_id = ?",
                         (dep_id,))
        if dep is None or dep["status"] != "completed":
            blocked_by.append(dep_id)
    ready = task_row["status"] != "completed" and not blocked_by
    return ready, blocked_by


def task_discover(conn, agent_id, **params):
    """List tasks by status/workstream/priority/lane/build_level,
    with per-task readiness computed from live dependency rows.
    Read-only apart from the audit row."""
    operation = OP_TASK_DISCOVER
    audit_id = _new_audit_id()
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"workstream_id", "status", "priority",
                                "execution_lane", "build_level",
                                "ready_only", "limit", "cursor"})
        limit = _limit(params)
        offset = _cursor_offset(params)
        workstream_id = params.get("workstream_id")
        status = params.get("status")
        priority = params.get("priority")
        execution_lane = params.get("execution_lane")
        build_level = params.get("build_level")
        ready_only = params.get("ready_only", False)
        if workstream_id is not None:
            _as_str(workstream_id, "workstream_id")
            _require_workstream(conn, workstream_id)
        if status is not None:
            _as_str(status, "status")
            if status not in TASK_STATUSES:
                raise _ValidationError("status must be one of the canonical task statuses")
        if priority is not None:
            priority = _as_int(priority, "priority", minimum=0, maximum=100)
        if execution_lane is not None:
            _as_str(execution_lane, "execution_lane")
        if build_level is not None:
            build_level = _as_str(build_level, "build_level")
            if build_level not in BUILD_LEVELS:
                raise _ValidationError("build_level must be one of the canonical build levels")
        _as_bool(ready_only, "ready_only")
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    clauses = []
    args = []
    if workstream_id is not None:
        clauses.append("workstream_id = ?")
        args.append(workstream_id)
    if status is not None:
        clauses.append("status = ?")
        args.append(status)
    if priority is not None:
        clauses.append("priority = ?")
        args.append(priority)
    if execution_lane is not None:
        clauses.append("execution_lane = ?")
        args.append(execution_lane)
    if build_level is not None:
        clauses.append("build_level = ?")
        args.append(build_level)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = conn.execute(
        "SELECT * FROM tasks" + where +
        " ORDER BY task_id LIMIT ?",
        args + [DISCOVERY_WORKING_CAP]).fetchall()
    tasks = []
    for row in rows:
        ready, blocked_by = _task_readiness(conn, row)
        if ready_only and not ready:
            continue
        tasks.append(_task_to_dict(row, ready=ready, blocked_by=blocked_by))
    page = tasks[offset:offset + limit]
    next_cursor = None
    if offset + len(page) < len(tasks):
        next_cursor = str(offset + len(page))
    _audit(conn, agent_id, operation, "allowed", audit_id,
           detail={"rows": len(page), "workstream_id": workstream_id,
                   "ready_only": ready_only})
    return _ok({"tasks": page, "next_cursor": next_cursor}, audit_id)


# ---------------------------------------------------------------------------
# Op 3 — source.retrieve
# ---------------------------------------------------------------------------

def _ref_list_from_json(text, source_id):
    """True if a JSON TEXT column (list of ids or {kind,id} objects)
    cites *source_id*."""
    value = _safe_json(text, [])
    if not isinstance(value, list):
        return False
    for entry in value:
        if isinstance(entry, str) and entry == source_id:
            return True
        if isinstance(entry, dict) and entry.get("id") == source_id:
            return True
    return False


def source_retrieve(conn, agent_id, **params):
    """Fetch one source_registry row (+ its links) or list sources.
    Returns stored sha256/byte_size only; never fetches content.
    Read-only apart from the audit row."""
    operation = OP_SOURCE_RETRIEVE
    audit_id = _new_audit_id()
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"source_id", "workstream_id",
                                "processing_state", "source_type",
                                "limit", "cursor"})
        limit = _limit(params)
        offset = _cursor_offset(params)
        source_id = params.get("source_id")
        workstream_id = params.get("workstream_id")
        processing_state = params.get("processing_state")
        source_type = params.get("source_type")
        if source_id is not None:
            _as_str(source_id, "source_id")
        if workstream_id is not None:
            _as_str(workstream_id, "workstream_id")
            _require_workstream(conn, workstream_id)
        if processing_state is not None:
            _as_str(processing_state, "processing_state")
        if source_type is not None:
            _as_str(source_type, "source_type")
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    if source_id is not None:
        row = _fetch_one(conn,
                         "SELECT * FROM source_registry WHERE source_id = ?",
                         (source_id,))
        if row is None:
            _audit(conn, agent_id, operation, "allowed", audit_id,
                   target_type="source_registry", target_id=source_id,
                   detail={"outcome": "not_found"})
            return _err("not_found", "no source %r" % (source_id,),
                        audit_id, 404)
        linked = []
        for art in conn.execute(
                "SELECT artifact_id, derived_from FROM artifact_registry"):
            if _ref_list_from_json(art["derived_from"], source_id):
                linked.append(art["artifact_id"])
            if len(linked) >= 20:
                break
        citing = []
        for evt in conn.execute(
                "SELECT event_id, source_refs FROM continuity_events"):
            if _ref_list_from_json(evt["source_refs"], source_id):
                citing.append(evt["event_id"])
            if len(citing) >= 20:
                break
        data = _source_to_dict(row)
        data["linked_artifacts"] = linked
        data["citing_events"] = citing
        _audit(conn, agent_id, operation, "allowed", audit_id,
               target_type="source_registry", target_id=source_id,
               detail={"rows": 1})
        return _ok(data, audit_id)
    clauses = []
    args = []
    if processing_state is not None:
        clauses.append("processing_state = ?")
        args.append(processing_state)
    if source_type is not None:
        clauses.append("source_type = ?")
        args.append(source_type)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    total = conn.execute(
        "SELECT COUNT(*) FROM source_registry" + where, args).fetchone()[0]
    rows = conn.execute(
        "SELECT * FROM source_registry" + where +
        " ORDER BY source_id LIMIT ? OFFSET ?",
        args + [limit, offset]).fetchall()
    next_cursor = None
    if offset + len(rows) < total:
        next_cursor = str(offset + len(rows))
    _audit(conn, agent_id, operation, "allowed", audit_id,
           detail={"rows": len(rows), "workstream_id": workstream_id})
    return _ok({"sources": [_source_to_dict(r) for r in rows],
                "next_cursor": next_cursor,
                "total_in_range": total}, audit_id)


# ---------------------------------------------------------------------------
# Op 4 — finding.register
# ---------------------------------------------------------------------------

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _validate_proposed_change(change):
    """Validate a proposed task change dict (design §3.5 fields only)."""
    _as_dict(change, "proposed_change")
    if not change:
        raise _ValidationError("proposed_change must not be empty")
    for field, value in change.items():
        if field not in PROPOSABLE_TASK_FIELDS:
            raise _ValidationError(
                "proposed_change may not touch %r" % (field,))
        if field == "status":
            _as_str(value, "proposed_change.status")
            if value not in TASK_STATUSES:
                raise _ValidationError("proposed_change.status must be one of the canonical task statuses")
        elif field in ("evidence", "acceptance_criteria"):
            _as_list(value, "proposed_change.%s" % (field,))
        elif field == "metadata":
            _as_dict(value, "proposed_change.metadata")
    return change


def finding_register(conn, agent_id, **params):
    """Record a finding as a continuity event (+ optional proposed
    artifact row + optional proposal). Never updates a task directly.
    All writes are one transaction."""
    operation = OP_FINDING_REGISTER
    audit_id = _new_audit_id()
    ensure_operations_tables(conn)
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"workstream_id", "task_id", "title",
                                "summary", "finding", "source_refs",
                                "artifact"})
        workstream_id = _as_str(_require(params, "workstream_id"),
                                "workstream_id")
        _require_workstream(conn, workstream_id)
        task_id = params.get("task_id")
        if task_id is not None:
            _as_uuid(task_id, "task_id")
            if _fetch_one(conn, "SELECT task_id FROM tasks WHERE task_id = ?",
                          (task_id,)) is None:
                raise _NotFoundError("no task %r" % (task_id,))
        title = _as_str(_require(params, "title"), "title",
                        max_len=MAX_TITLE)
        summary = _as_str(_require(params, "summary"), "summary",
                          max_len=MAX_SUMMARY)
        finding = _as_dict(_require(params, "finding"), "finding")
        if _json_bytes(finding) > MAX_FINDING_BYTES:
            raise _ValidationError(
                "finding exceeds %d bytes" % (MAX_FINDING_BYTES,))
        source_refs = _normalise_source_refs(conn, params.get("source_refs"))
        artifact = params.get("artifact")
        artifact_id = None
        if artifact is not None:
            _as_dict(artifact, "artifact")
            _as_str(_require(artifact, "artifact_name"), "artifact_name")
            _as_str(_require(artifact, "artifact_type"), "artifact_type")
            _as_str(_require(artifact, "version"), "version")
            content_hash = artifact.get("content_hash")
            if content_hash is not None:
                if (not isinstance(content_hash, str)
                        or not _SHA256_RE.match(content_hash)):
                    raise _ValidationError(
                        "artifact content_hash must be a 64-hex-char sha256")
            derived_from = _as_list(artifact.get("derived_from", []),
                                    "artifact.derived_from")
            for entry in derived_from:
                if not isinstance(entry, str):
                    raise _ValidationError(
                        "artifact.derived_from entries must be strings")
        proposed_change = None
        if (isinstance(finding, dict) and "proposed_change" in finding
                and task_id is not None):
            proposed_change = _validate_proposed_change(
                finding["proposed_change"])
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    except _NotFoundError as exc:
        _audit(conn, agent_id, operation, "allowed", audit_id,
               detail={"outcome": "not_found"})
        return _err("not_found", str(exc), audit_id, 404)
    try:
        _begin_write(conn)
        try:
            _require_chain_ok(conn)
            if artifact is not None:
                existing = _fetch_one(
                    conn,
                    "SELECT artifact_id, derived_from FROM artifact_registry"
                    " WHERE artifact_name = ? AND version = ?",
                    (artifact["artifact_name"], artifact["version"]))
                if existing is not None:
                    if canonical_json(_safe_json(
                            existing["derived_from"], [])) == canonical_json(
                                artifact.get("derived_from", [])):
                        raise _ConflictError(
                            "duplicate_artifact: %r version %r already"
                            " exists with the same derived_from"
                            % (artifact["artifact_name"],
                               artifact["version"]))
                artifact_id = str(uuid.uuid4())
                now = _now()
                conn.execute(
                    "INSERT INTO artifact_registry"
                    "(artifact_id, artifact_name, artifact_type, version,"
                    " workstream_id, storage_uri, content_hash, status,"
                    " derived_from, metadata, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (artifact_id, artifact["artifact_name"],
                     artifact["artifact_type"], artifact["version"],
                     workstream_id, artifact.get("storage_uri"),
                     artifact.get("content_hash"), "draft",
                     canonical_json(artifact.get("derived_from", [])),
                     canonical_json({"finding_agent": agent_id}), now))
            event = _append_event(
                conn, agent_id=agent_id, audit_id=audit_id,
                operation=operation, workstream_id=workstream_id,
                event_type="finding.registered", title=title,
                summary=summary, detail=finding, task_id=task_id,
                artifact_id=artifact_id, source_refs=source_refs)
            proposal_id = None
            if proposed_change is not None:
                proposal_id = str(uuid.uuid4())
                now = _now()
                rationale = finding.get("rationale") or (
                    "Finding %r asserts a task change; see event %s"
                    % (title, event["event_id"]))
                conn.execute(
                    "INSERT INTO amacg_proposals"
                    "(proposal_id, proposed_by_agent_id, operation,"
                    " target_type, target_id, proposed_change, rationale,"
                    " source_refs, status, continuity_event_id,"
                    " created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (proposal_id, agent_id, "task.update", "task", task_id,
                     canonical_json(proposed_change), rationale,
                     canonical_json(source_refs), PROPOSAL_OPEN,
                     event["event_id"], now, now))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    except _IntegrityError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "integrity_failed", str(exc), 503, "integrity_failed")
    except _ConflictError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "duplicate_artifact", str(exc), 409,
                     "validation_failed")
    _audit(conn, agent_id, operation, "allowed", audit_id,
           target_type="continuity_events", target_id=event["event_id"],
           detail={"sequence_no": event["sequence_no"],
                   "artifact_id": artifact_id,
                   "proposal_id": proposal_id})
    return _ok({"event_id": event["event_id"],
                "sequence_no": event["sequence_no"],
                "event_hash": event["event_hash"],
                "artifact_id": artifact_id,
                "proposal_id": proposal_id}, audit_id)


# ---------------------------------------------------------------------------
# Op 5 — task.update.propose
# ---------------------------------------------------------------------------

def _insert_proposal(conn, *, agent_id, task_id, proposed_change,
                     rationale, source_refs, event_id):
    proposal_id = str(uuid.uuid4())
    now = _now()
    conn.execute(
        "INSERT INTO amacg_proposals"
        "(proposal_id, proposed_by_agent_id, operation, target_type,"
        " target_id, proposed_change, rationale, source_refs, status,"
        " continuity_event_id, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (proposal_id, agent_id, "task.update", "task", task_id,
         canonical_json(proposed_change), rationale,
         canonical_json(source_refs), PROPOSAL_OPEN, event_id, now, now))
    return proposal_id


def task_update_propose(conn, agent_id, **params):
    """Create a proposal for a task change. The proposal is a row in
    ``amacg_proposals`` plus a ``task.update.proposed`` event; the
    task itself is untouched."""
    operation = OP_TASK_UPDATE_PROPOSE
    audit_id = _new_audit_id()
    ensure_operations_tables(conn)
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"task_id", "proposed_change", "rationale",
                                "source_refs"})
        task_id = _as_uuid(_require(params, "task_id"), "task_id")
        proposed_change = _validate_proposed_change(
            _require(params, "proposed_change"))
        rationale = _as_str(_require(params, "rationale"), "rationale",
                            max_len=MAX_RATIONALE)
        source_refs = _normalise_source_refs(conn, params.get("source_refs"))
        task = _fetch_one(conn, "SELECT * FROM tasks WHERE task_id = ?",
                          (task_id,))
        if task is None:
            raise _NotFoundError("no task %r" % (task_id,))
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    except _NotFoundError as exc:
        _audit(conn, agent_id, operation, "allowed", audit_id,
               detail={"outcome": "not_found"})
        return _err("not_found", str(exc), audit_id, 404)
    try:
        _begin_write(conn)
        try:
            _require_chain_ok(conn)
            duplicate = _fetch_one(
                conn,
                "SELECT proposal_id FROM amacg_proposals"
                " WHERE target_type = 'task' AND target_id = ?"
                " AND status = ? AND proposed_change = ?",
                (task_id, PROPOSAL_OPEN, canonical_json(proposed_change)))
            if duplicate is not None:
                raise _ConflictError(
                    "duplicate_proposal: an open proposal already exists"
                    " for this task with the same change (%s)"
                    % (duplicate["proposal_id"],))
            event = _append_event(
                conn, agent_id=agent_id, audit_id=audit_id,
                operation=operation, workstream_id=task["workstream_id"],
                event_type="task.update.proposed",
                title="Proposed update to task %s" % (task_id,),
                summary=rationale[:MAX_SUMMARY],
                detail={"proposed_change": proposed_change,
                        "rationale": rationale},
                proposal_id=None, task_id=task_id,
                source_refs=source_refs)
            proposal_id = _insert_proposal(
                conn, agent_id=agent_id, task_id=task_id,
                proposed_change=proposed_change, rationale=rationale,
                source_refs=source_refs, event_id=event["event_id"])
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    except _IntegrityError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "integrity_failed", str(exc), 503, "integrity_failed")
    except _ConflictError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "duplicate_proposal", str(exc), 409,
                     "validation_failed")
    _audit(conn, agent_id, operation, "allowed", audit_id,
           target_type="amacg_proposals", target_id=proposal_id,
           detail={"task_id": task_id,
                   "sequence_no": event["sequence_no"]})
    return _ok({"proposal_id": proposal_id,
                "event_id": event["event_id"],
                "sequence_no": event["sequence_no"],
                "status": PROPOSAL_OPEN}, audit_id)


# ---------------------------------------------------------------------------
# Op 6 — task.update.apply
# ---------------------------------------------------------------------------

def _current_field_value(task_row, field):
    """Current stored value of a proposable field, as a Python value."""
    if field == "status":
        return task_row["status"]
    return _safe_json(task_row[field], None)


def _task_changed_since_proposal(task_row, proposal_row, proposed_change):
    """True if the task row was updated after the proposal was created
    AND any proposed field's current value already differs from the
    proposed value — i.e. someone else changed the field in the
    meantime and the proposal no longer applies cleanly."""
    if not (task_row["updated_at"] and proposal_row["created_at"]
            and task_row["updated_at"] > proposal_row["created_at"]):
        return False
    for field, proposed_value in proposed_change.items():
        current = _current_field_value(task_row, field)
        if canonical_json(current) != canonical_json(proposed_value):
            return True
    return False


def task_update_apply(conn, agent_id, **params):
    """Apply (or reject) an open proposal. Approved: the task row is
    updated in exactly the proposed fields, the proposal becomes
    ``applied``, and a ``task.update.applied`` event is appended.
    Separation of duties: the applying agent must differ from the
    proposing agent (owner exempt)."""
    operation = OP_TASK_UPDATE_APPLY
    audit_id = _new_audit_id()
    ensure_operations_tables(conn)
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"proposal_id", "decision", "review_note"})
        proposal_id = _as_uuid(_require(params, "proposal_id"),
                               "proposal_id")
        decision = _require(params, "decision")
        if decision not in ("approved", "rejected"):
            raise _ValidationError(
                "decision must be 'approved' or 'rejected'")
        review_note = _as_opt_str(params.get("review_note"), "review_note",
                                  max_len=MAX_REVIEW_NOTE)
        proposal = _fetch_one(
            conn, "SELECT * FROM amacg_proposals WHERE proposal_id = ?",
            (proposal_id,))
        if proposal is None:
            raise _NotFoundError("no proposal %r" % (proposal_id,))
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    except _NotFoundError as exc:
        _audit(conn, agent_id, operation, "allowed", audit_id,
               detail={"outcome": "not_found"})
        return _err("not_found", str(exc), audit_id, 404)
    if proposal["status"] != PROPOSAL_OPEN:
        return _deny(conn, agent_id, operation, audit_id,
                     "proposal_not_open",
                     "proposal %r is %s, not open"
                     % (proposal_id, proposal["status"]),
                     409, "proposal_not_open",
                     target_type="amacg_proposals", target_id=proposal_id)
    if (proposal["proposed_by_agent_id"] == agent_id
            and not _is_owner(agent_id)):
        return _deny(conn, agent_id, operation, audit_id,
                     "separation_of_duties",
                     "an agent may not apply its own proposal %r"
                     % (proposal_id,),
                     403, "separation_of_duties",
                     target_type="amacg_proposals", target_id=proposal_id)
    task_id = proposal["target_id"]
    task = _fetch_one(conn, "SELECT * FROM tasks WHERE task_id = ?",
                      (task_id,))
    if task is None:
        _audit(conn, agent_id, operation, "allowed", audit_id,
               detail={"outcome": "not_found"})
        return _err("not_found",
                    "proposal target task %r no longer exists" % (task_id,),
                    audit_id, 404)
    try:
        proposed_change = _validate_proposed_change(
            _safe_json(proposal["proposed_change"], {}))
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "invalid_stored_proposal", str(exc), 400,
                     "validation_failed")
    now = _now()
    if (decision == "approved"
            and _task_changed_since_proposal(task, proposal,
                                            proposed_change)):
        # Refuse; mark the proposal superseded (audit only — the
        # design defines no event type for this path).
        conn.execute(
            "UPDATE amacg_proposals SET status = ?, reviewed_by = ?,"
            " reviewed_at = ?, review_note = ?, updated_at = ?"
            " WHERE proposal_id = ?",
            (PROPOSAL_SUPERSEDED, agent_id, now,
             review_note or "task changed since proposal", now,
             proposal_id))
        conn.commit()
        return _deny(conn, agent_id, operation, audit_id,
                     "task_changed_since_proposal",
                     "task %r changed since proposal %r was created;"
                     " proposal marked superseded"
                     % (task_id, proposal_id),
                     409, "task_changed_since_proposal",
                     target_type="amacg_proposals", target_id=proposal_id)
    try:
        _begin_write(conn)
        try:
            _require_chain_ok(conn)
            if decision == "approved":
                assignments = []
                values = []
                for field, value in proposed_change.items():
                    if field == "status":
                        assignments.append("status = ?")
                        values.append(value)
                    else:
                        assignments.append("%s = ?" % (field,))
                        values.append(canonical_json(value))
                assignments.append("updated_at = ?")
                values.append(now)
                conn.execute(
                    "UPDATE tasks SET %s WHERE task_id = ?"
                    % (", ".join(assignments),),
                    values + [task_id])
                conn.execute(
                    "UPDATE amacg_proposals SET status = ?,"
                    " reviewed_by = ?, reviewed_at = ?, review_note = ?,"
                    " updated_at = ? WHERE proposal_id = ?",
                    (PROPOSAL_APPLIED, agent_id, now, review_note, now,
                     proposal_id))
                event = _append_event(
                    conn, agent_id=agent_id, audit_id=audit_id,
                    operation=operation,
                    workstream_id=task["workstream_id"],
                    event_type="task.update.applied",
                    title="Applied proposal %s to task %s"
                    % (proposal_id[:8], task_id[:8]),
                    summary="Proposal %s applied by %s"
                    % (proposal_id, agent_id),
                    detail={"applied_change": proposed_change,
                            "proposal_id": proposal_id,
                            "reviewed_by": agent_id},
                    proposal_id=proposal_id, task_id=task_id)
                new_status = PROPOSAL_APPLIED
            else:
                conn.execute(
                    "UPDATE amacg_proposals SET status = ?,"
                    " reviewed_by = ?, reviewed_at = ?, review_note = ?,"
                    " updated_at = ? WHERE proposal_id = ?",
                    (PROPOSAL_REJECTED, agent_id, now, review_note, now,
                     proposal_id))
                event = _append_event(
                    conn, agent_id=agent_id, audit_id=audit_id,
                    operation=operation,
                    workstream_id=task["workstream_id"],
                    event_type="task.update.rejected",
                    title="Rejected proposal %s for task %s"
                    % (proposal_id[:8], task_id[:8]),
                    summary="Proposal %s rejected by %s"
                    % (proposal_id, agent_id),
                    detail={"proposal_id": proposal_id,
                            "review_note": review_note},
                    proposal_id=proposal_id, task_id=task_id)
                new_status = PROPOSAL_REJECTED
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    except _IntegrityError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "integrity_failed", str(exc), 503, "integrity_failed")
    _audit(conn, agent_id, operation, "allowed", audit_id,
           target_type="amacg_proposals", target_id=proposal_id,
           detail={"task_id": task_id, "decision": decision,
                   "sequence_no": event["sequence_no"]})
    data = {"task_id": task_id, "proposal_id": proposal_id,
            "status": new_status, "event_id": event["event_id"],
            "sequence_no": event["sequence_no"]}
    if decision == "approved":
        data["applied_change"] = proposed_change
    return _ok(data, audit_id)


# ---------------------------------------------------------------------------
# Op 7 — event.append
# ---------------------------------------------------------------------------

def event_append(conn, agent_id, **params):
    """Append one continuity event. The gateway assigns
    ``sequence_no``/``previous_event_hash``/``event_hash``/
    ``recorded_at`` at insert time; caller-supplied values for any
    of those are rejected. Refused if the chain does not verify."""
    operation = OP_EVENT_APPEND
    audit_id = _new_audit_id()
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"workstream_id", "event_type", "title",
                                "summary", "payload", "source_refs",
                                "occurred_at"})
        for forbidden in ("sequence_no", "previous_event_hash",
                          "event_hash", "recorded_at"):
            if forbidden in params:
                raise _ValidationError(
                    "caller may not supply %r" % (forbidden,))
        workstream_id = _as_str(_require(params, "workstream_id"),
                                "workstream_id")
        _require_workstream(conn, workstream_id)
        event_type = _as_str(_require(params, "event_type"), "event_type")
        if event_type not in EVENT_TYPE_VOCABULARY:
            raise _ValidationError(
                "event_type %r is not in the gateway vocabulary"
                % (event_type,))
        title = _as_str(_require(params, "title"), "title",
                        max_len=MAX_TITLE)
        summary = _as_str(_require(params, "summary"), "summary",
                          max_len=MAX_SUMMARY)
        payload = _as_dict(_require(params, "payload"), "payload")
        if _json_bytes(payload) > MAX_EVENT_PAYLOAD_BYTES:
            raise _ValidationError(
                "payload exceeds %d bytes" % (MAX_EVENT_PAYLOAD_BYTES,))
        source_refs = _normalise_source_refs(conn, params.get("source_refs"))
        occurred_at = params.get("occurred_at")
        if occurred_at is not None:
            _as_iso_datetime(occurred_at, "occurred_at")
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    try:
        _begin_write(conn)
        try:
            _require_chain_ok(conn)
            event = _append_event(
                conn, agent_id=agent_id, audit_id=audit_id,
                operation=operation, workstream_id=workstream_id,
                event_type=event_type, title=title, summary=summary,
                detail=payload, source_refs=source_refs,
                occurred_at=occurred_at)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    except _IntegrityError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "integrity_failed", str(exc), 503, "integrity_failed")
    _audit(conn, agent_id, operation, "allowed", audit_id,
           target_type="continuity_events", target_id=event["event_id"],
           detail={"sequence_no": event["sequence_no"]})
    return _ok(event, audit_id)


# ---------------------------------------------------------------------------
# Op 8 — checkpoint.create
# ---------------------------------------------------------------------------

def checkpoint_create(conn, agent_id, **params):
    """Insert a new checkpoint superseding the current head, plus a
    ``checkpoint.created`` event. Insert-only; the supersede chain
    must verify first and the checkpoint's ``continuity_head`` must
    name a (sequence_no, event_hash) pair that exists in the live
    event chain."""
    operation = OP_CHECKPOINT_CREATE
    audit_id = _new_audit_id()
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"checkpoint_name", "version", "state",
                                "executive_summary", "checkpoint_payload",
                                "source_refs", "supersedes_checkpoint_id"})
        name = _as_str(_require(params, "checkpoint_name"),
                       "checkpoint_name", max_len=MAX_TITLE)
        version = _as_str(_require(params, "version"), "version")
        state = params.get("state")
        if state is not None:
            _as_dict(state, "state")
        executive_summary = _as_str(
            _require(params, "executive_summary"), "executive_summary",
            max_len=MAX_EXECUTIVE_SUMMARY)
        payload = _as_dict(_require(params, "checkpoint_payload"),
                           "checkpoint_payload")
        if _json_bytes(payload) > MAX_CHECKPOINT_PAYLOAD_BYTES:
            raise _ValidationError(
                "checkpoint_payload exceeds %d bytes"
                % (MAX_CHECKPOINT_PAYLOAD_BYTES,))
        head = payload.get("continuity_head")
        if not isinstance(head, dict):
            raise _ValidationError(
                "checkpoint_payload must contain a continuity_head object")
        head_seq = head.get("sequence_no")
        head_hash = head.get("event_hash")
        if (isinstance(head_seq, bool) or not isinstance(head_seq, int)
                or head_seq < 1):
            raise _ValidationError(
                "continuity_head.sequence_no must be an integer >= 1")
        if not isinstance(head_hash, str) or not head_hash:
            raise _ValidationError(
                "continuity_head.event_hash must be a non-empty string")
        source_refs = _normalise_source_refs(conn, params.get("source_refs"))
        supersedes = params.get("supersedes_checkpoint_id")
        if supersedes is not None:
            _as_uuid(supersedes, "supersedes_checkpoint_id")
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    try:
        _begin_write(conn)
        try:
            _require_chain_ok(conn)
            ok, problems = verify_checkpoint_chain(conn)
            if not ok:
                raise _IntegrityError(
                    "checkpoint chain does not verify: %s"
                    % ("; ".join(problems[:3]),))
            duplicate = _fetch_one(
                conn,
                "SELECT checkpoint_id FROM continuity_checkpoints"
                " WHERE checkpoint_name = ? AND version = ?",
                (name, version))
            if duplicate is not None:
                raise _ConflictError(
                    "duplicate_checkpoint_version: %r already has version"
                    " %r" % (name, version))
            if supersedes is not None:
                target = _fetch_one(
                    conn,
                    "SELECT checkpoint_id FROM continuity_checkpoints"
                    " WHERE checkpoint_id = ?", (supersedes,))
                if target is None:
                    raise _ValidationError(
                        "supersedes_checkpoint_id %r does not exist"
                        % (supersedes,))
                already = _fetch_one(
                    conn,
                    "SELECT checkpoint_id FROM continuity_checkpoints"
                    " WHERE supersedes_checkpoint_id = ?", (supersedes,))
                if already is not None:
                    raise _ConflictError(
                        "checkpoint_not_head: %r is already superseded by"
                        " %r" % (supersedes, already["checkpoint_id"]))
            head_row = _fetch_one(
                conn,
                "SELECT event_id FROM continuity_events"
                " WHERE sequence_no = ? AND event_hash = ?",
                (head_seq, head_hash))
            if head_row is None:
                raise _ValidationError(
                    "continuity_head (%s, %r) does not match any live"
                    " event" % (head_seq, head_hash))
            checkpoint_id = str(uuid.uuid4())
            now = _now()
            row = {
                "checkpoint_name": name,
                "version": version,
                "created_at": now,
                "state": canonical_json(state) if state is not None else None,
                "executive_summary": executive_summary,
                "checkpoint_payload": canonical_json(payload),
                "source_refs": canonical_json(source_refs),
                "supersedes_checkpoint_id": supersedes,
            }
            integrity_hash = compute_checkpoint_hash(row)
            conn.execute(
                "INSERT INTO continuity_checkpoints"
                "(checkpoint_id, checkpoint_name, version, created_at,"
                " state, executive_summary, checkpoint_payload, source_refs,"
                " integrity_hash, supersedes_checkpoint_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (checkpoint_id, name, version, now, row["state"],
                 executive_summary, row["checkpoint_payload"],
                 row["source_refs"], integrity_hash, supersedes))
            event = _append_event(
                conn, agent_id=agent_id, audit_id=audit_id,
                operation=operation, workstream_id=None,
                event_type="checkpoint.created",
                title="Checkpoint %s %s created" % (name, version),
                summary=executive_summary[:MAX_SUMMARY],
                detail={"checkpoint_id": checkpoint_id,
                        "version": version,
                        "supersedes_checkpoint_id": supersedes},
                source_refs=source_refs)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    except _IntegrityError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "integrity_failed", str(exc), 503, "integrity_failed")
    except _ConflictError as exc:
        code = ("duplicate_checkpoint_version"
                if str(exc).startswith("duplicate_checkpoint_version")
                else "checkpoint_not_head")
        return _deny(conn, agent_id, operation, audit_id,
                     code, str(exc), 409, "validation_failed")
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    _audit(conn, agent_id, operation, "allowed", audit_id,
           target_type="continuity_checkpoints", target_id=checkpoint_id,
           detail={"version": version,
                   "sequence_no": event["sequence_no"]})
    return _ok({"checkpoint_id": checkpoint_id, "version": version,
                "integrity_hash": integrity_hash,
                "event_id": event["event_id"],
                "sequence_no": event["sequence_no"]}, audit_id)


# ---------------------------------------------------------------------------
# Op 9 — integrity.verify
# ---------------------------------------------------------------------------

_VERIFY_KINDS = ("event_chain", "checkpoint_chain", "references", "counts")


def _classify_event_problem(text):
    if "gap or duplicate" in text:
        kind = "sequence_gap"
    elif "previous_event_hash" in text:
        kind = "link_break"
    elif "event_hash" in text:
        kind = "hash_mismatch"
    elif "empty" in text:
        kind = "sequence_gap"
    elif "unreadable" in text:
        kind = "verification_error"
    else:
        kind = "hash_mismatch"
    match = re.search(r"sequence_no (\d+)", text)
    return {"kind": kind, "at": match.group(1) if match else None,
            "detail": text}


def _verify_event_range(conn, from_seq, to_seq):
    """Verify the event chain over [from_seq, to_seq] only, returning
    a list of structured failures (empty when the range is clean)."""
    failures = []
    rows = conn.execute(
        "SELECT * FROM continuity_events"
        " WHERE sequence_no >= ? AND sequence_no <= ?"
        " ORDER BY sequence_no", (from_seq, to_seq)).fetchall()
    if not rows:
        failures.append({"kind": "sequence_gap", "at": str(from_seq),
                         "detail": "no events in range %d-%d"
                         % (from_seq, to_seq)})
        return failures
    if from_seq == 1:
        previous_hash = GENESIS
    else:
        prev_row = _fetch_one(
            conn,
            "SELECT event_hash FROM continuity_events"
            " WHERE sequence_no = ?", (from_seq - 1,))
        if prev_row is None:
            failures.append(
                {"kind": "sequence_gap", "at": str(from_seq),
                 "detail": "predecessor sequence_no %d is missing"
                 % (from_seq - 1,)})
            previous_hash = None
        else:
            previous_hash = prev_row["event_hash"]
    expected_seq = from_seq
    for row in rows:
        seq = row["sequence_no"]
        if seq != expected_seq:
            failures.append(
                {"kind": "sequence_gap", "at": str(seq),
                 "detail": "sequence_no %s: expected %s (gap or duplicate"
                 " in chain)" % (seq, expected_seq)})
            expected_seq = seq
        if previous_hash is not None and \
                row["previous_event_hash"] != previous_hash:
            failures.append(
                {"kind": "link_break", "at": str(seq),
                 "detail": "sequence_no %s: previous_event_hash %r !="
                 " expected %r"
                 % (seq, row["previous_event_hash"], previous_hash)})
        try:
            expected_hash = compute_event_hash(
                dict(row), previous_hash if previous_hash is not None
                else row["previous_event_hash"])
        except ValueError as exc:
            failures.append({"kind": "hash_mismatch", "at": str(seq),
                             "detail": "sequence_no %s: %s" % (seq, exc)})
            previous_hash = row["event_hash"]
            expected_seq = seq + 1
            continue
        if previous_hash is not None and row["event_hash"] != expected_hash:
            failures.append(
                {"kind": "hash_mismatch", "at": str(seq),
                 "detail": "sequence_no %s: event_hash %r != recomputed %r"
                 % (seq, row["event_hash"], expected_hash)})
        previous_hash = row["event_hash"]
        expected_seq = seq + 1
    return failures


def integrity_verify(conn, agent_id, **params):
    """Run the integrity module verifiers and return the report.

    On success a ``gateway.integrity_verified`` event is appended;
    on failure a ``gateway.integrity_failed`` event is appended
    UNLESS the event chain itself is broken — then even the failure
    event cannot be safely appended, and the failure is recorded in
    the audit log only (design §4.3). Verification never mutates the
    data it checks."""
    operation = OP_INTEGRITY_VERIFY
    audit_id = _new_audit_id()
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"workstream_id", "verify",
                                "from_sequence", "to_sequence"})
        workstream_id = params.get("workstream_id")
        if workstream_id is not None:
            _as_str(workstream_id, "workstream_id")
            _require_workstream(conn, workstream_id)
        verify = params.get("verify")
        if verify is None:
            verify = list(_VERIFY_KINDS)
        else:
            _as_list(verify, "verify")
            for kind in verify:
                if kind not in _VERIFY_KINDS:
                    raise _ValidationError(
                        "verify entries must be among %s, got %r"
                        % (list(_VERIFY_KINDS), kind))
        from_seq = params.get("from_sequence")
        to_seq = params.get("to_sequence")
        if from_seq is not None:
            _as_int(from_seq, "from_sequence", minimum=1)
        if to_seq is not None:
            _as_int(to_seq, "to_sequence", minimum=1)
        if (from_seq is not None and to_seq is not None
                and from_seq > to_seq):
            raise _ValidationError(
                "from_sequence must be <= to_sequence")
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    failures = []
    event_chain_ok = True
    counts = {}
    for table in ("workstreams", "tasks", "continuity_events",
                  "continuity_checkpoints", "source_registry",
                  "artifact_registry"):
        try:
            counts[table] = conn.execute(
                "SELECT COUNT(*) FROM %s" % (table,)).fetchone()[0]
        except sqlite3.OperationalError:
            counts[table] = None
    head_row = _chain_head(conn)
    head = None
    if head_row is not None:
        head = {"sequence_no": head_row["sequence_no"],
                "event_hash": head_row["event_hash"]}
    if "event_chain" in verify:
        if from_seq is not None or to_seq is not None:
            lo = from_seq if from_seq is not None else 1
            hi = to_seq if to_seq is not None else (
                head["sequence_no"] if head else 0)
            range_failures = _verify_event_range(conn, lo, hi)
            failures.extend(range_failures)
            if range_failures:
                event_chain_ok = False
        else:
            ok, problems = verify_event_chain(conn)
            if not ok:
                event_chain_ok = False
                failures.extend(
                    _classify_event_problem(p) for p in problems)
    if "checkpoint_chain" in verify:
        ok, problems = verify_checkpoint_chain(conn)
        if not ok:
            for problem in problems:
                match = re.search(r"checkpoint (\S+)", problem)
                failures.append(
                    {"kind": "checkpoint_break",
                     "at": match.group(1) if match else None,
                     "detail": problem})
    if "references" in verify:
        ok, problems = verify_references(conn)
        if not ok:
            for problem in problems:
                failures.append({"kind": "reference_break", "at": None,
                                 "detail": problem})
    if "counts" in verify:
        event_count = counts.get("continuity_events")
        if event_count is None or head is None:
            failures.append(
                {"kind": "count_mismatch", "at": None,
                 "detail": "continuity_events count unavailable or chain"
                 " empty"})
        elif event_count != head["sequence_no"]:
            failures.append(
                {"kind": "count_mismatch", "at": None,
                 "detail": "continuity_events has %d rows but the head"
                 " sequence_no is %d (rows missing from the chain)"
                 % (event_count, head["sequence_no"])})
    valid = not failures
    checked = {"events": counts.get("continuity_events") or 0,
               "checkpoints": counts.get("continuity_checkpoints") or 0}
    event_id = None
    if event_chain_ok:
        # The chain is intact, so the verification record itself can
        # be appended safely (success or failure).
        try:
            _begin_write(conn)
            try:
                _require_chain_ok(conn)
                event_type = ("gateway.integrity_verified" if valid
                              else "gateway.integrity_failed")
                event = _append_event(
                    conn, agent_id=agent_id, audit_id=audit_id,
                    operation=operation, workstream_id=workstream_id,
                    event_type=event_type,
                    title="Integrity verification: %s"
                    % ("valid" if valid else "FAILED",),
                    summary=("verified %d events, %d checkpoints"
                             % (checked["events"], checked["checkpoints"])),
                    detail={"valid": valid,
                            "checked": checked,
                            "failures": failures},
                    source_refs=[])
                event_id = event["event_id"]
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        except _IntegrityError:
            # Chain broke between the check and the append; record in
            # the audit log only.
            event_id = None
    _audit(conn, agent_id, operation, "allowed", audit_id,
           detail={"valid": valid, "failures": len(failures),
                   "event_id": event_id,
                   "workstream_id": workstream_id})
    return _ok({"valid": valid,
                "checked": checked,
                "head": head,
                "failures": failures,
                "verified_at": _now(),
                "event_id": event_id,
                "hash_recomputation":
                    "performed (TEST-ONLY mirror construction;"
                    " production construction unconfirmed, design Q2)",
                "counts": counts}, audit_id)


# ---------------------------------------------------------------------------
# Op 10 — handoffs
# ---------------------------------------------------------------------------

_SECRET_KEY_RE = re.compile(r"password|secret|token", re.IGNORECASE)


def _check_no_secret_fields(value, path="$"):
    """Reject any dict key that looks like credential material.

    See deviation 6 in the module docstring: the specified
    ``key_facts`` field is exempt; otherwise ``key`` as a whole key
    or ``_key`` suffix, and any key containing ``password`` /
    ``secret`` / ``token``, is rejected."""
    if isinstance(value, dict):
        for key, item in value.items():
            lowered = str(key).lower()
            if lowered == "key_facts":
                pass
            elif lowered == "key" or lowered.endswith("_key"):
                raise _ValidationError(
                    "context_bundle field %r at %s looks like credential"
                    " material" % (key, path))
            elif _SECRET_KEY_RE.search(lowered):
                raise _ValidationError(
                    "context_bundle field %r at %s looks like credential"
                    " material" % (key, path))
            _check_no_secret_fields(item, path + "." + str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _check_no_secret_fields(item, "%s[%d]" % (path, index))


def _validate_context_bundle(conn, bundle, task_id):
    """Validate the §5.2 handoff bundle shape; normalise its
    source_refs in place. Returns the normalised bundle dict."""
    _as_dict(bundle, "context_bundle")
    if _json_bytes(bundle) > MAX_HANDOFF_BUNDLE_BYTES:
        raise _ValidationError(
            "context_bundle exceeds %d bytes" % (MAX_HANDOFF_BUNDLE_BYTES,))
    summary = _as_str(_require(bundle, "summary"), "summary",
                      max_len=1000)
    state_summary = _as_dict(_require(bundle, "state_summary"),
                             "state_summary")
    for key in ("task_status", "completed", "remaining", "blocked_by"):
        if key not in state_summary:
            raise _ValidationError(
                "state_summary is missing %r" % (key,))
    context = _as_dict(_require(bundle, "context"), "context")
    for key in ("key_facts", "source_refs", "open_questions",
                "decisions_made"):
        if key not in context:
            raise _ValidationError("context is missing %r" % (key,))
    _as_list(context["key_facts"], "context.key_facts")
    _as_list(context["open_questions"], "context.open_questions")
    _as_list(context["decisions_made"], "context.decisions_made")
    refs = _normalise_source_refs(conn, context["source_refs"])
    instructions = _as_str(_require(bundle, "instructions"), "instructions",
                           max_len=MAX_OUTCOME)
    constraints = bundle.get("constraints", [])
    _as_list(constraints, "constraints")
    for entry in constraints:
        if not isinstance(entry, str):
            raise _ValidationError("constraints entries must be strings")
    _check_no_secret_fields(bundle)
    normalised = dict(bundle)
    normalised["summary"] = summary
    normalised["instructions"] = instructions
    normalised_context = dict(context)
    normalised_context["source_refs"] = refs
    normalised["context"] = normalised_context
    return normalised


def _handoff_to_event_detail(handoff_row, extra=None):
    detail = {
        "handoff_id": handoff_row["handoff_id"],
        "from_agent_id": handoff_row["from_agent_id"],
        "to_agent_id": handoff_row["to_agent_id"],
        "task_id": handoff_row["task_id"],
    }
    if extra:
        detail.update(extra)
    return detail


def handoff_create(conn, agent_id, **params):
    """Create a handoff record and its ``handoff.created`` event."""
    operation = OP_HANDOFF_CREATE
    audit_id = _new_audit_id()
    ensure_operations_tables(conn)
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"to_agent_id", "task_id", "workstream_id",
                                "context_bundle", "expires_at"})
        to_agent_id = _as_str(_require(params, "to_agent_id"),
                              "to_agent_id")
        task_id = params.get("task_id")
        if task_id is not None:
            _as_uuid(task_id, "task_id")
            if _fetch_one(conn, "SELECT task_id FROM tasks WHERE task_id = ?",
                          (task_id,)) is None:
                raise _NotFoundError("no task %r" % (task_id,))
        workstream_id = _as_str(_require(params, "workstream_id"),
                                "workstream_id")
        _require_workstream(conn, workstream_id)
        if to_agent_id == "*":
            if task_id is None:
                raise _ValidationError(
                    "a handoff to '*' must name a task_id")
        else:
            recipient = get_agent(conn, to_agent_id)
            if recipient is None:
                raise _ValidationError(
                    "unknown to_agent_id: %r" % (to_agent_id,))
            if recipient["status"] != "active":
                raise _ValidationError(
                    "to_agent_id %r is not active" % (to_agent_id,))
        bundle = _validate_context_bundle(
            conn, _require(params, "context_bundle"), task_id)
        expires_at = params.get("expires_at")
        if expires_at is not None:
            _as_iso_datetime(expires_at, "expires_at")
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    except _NotFoundError as exc:
        _audit(conn, agent_id, operation, "allowed", audit_id,
               detail={"outcome": "not_found"})
        return _err("not_found", str(exc), audit_id, 404)
    handoff_id = str(uuid.uuid4())
    bundle = dict(bundle)
    bundle["handoff_id"] = handoff_id
    bundle["from_agent_id"] = agent_id
    bundle["to_agent_id"] = to_agent_id
    bundle["task_id"] = task_id
    bundle["workstream_id"] = workstream_id
    bundle["expires_at"] = expires_at
    try:
        _begin_write(conn)
        try:
            _require_chain_ok(conn)
            event = _append_event(
                conn, agent_id=agent_id, audit_id=audit_id,
                operation=operation, workstream_id=workstream_id,
                event_type="handoff.created",
                title="Handoff %s -> %s" % (handoff_id[:8], to_agent_id),
                summary=bundle["summary"],
                detail={"handoff_id": handoff_id,
                        "from_agent_id": agent_id,
                        "to_agent_id": to_agent_id,
                        "task_id": task_id,
                        "summary": bundle["summary"],
                        "expires_at": expires_at},
                task_id=task_id, handoff_id=handoff_id,
                source_refs=bundle["context"]["source_refs"])
            now = _now()
            conn.execute(
                "INSERT INTO amacg_handoffs"
                "(handoff_id, from_agent_id, to_agent_id, task_id,"
                " workstream_id, context_bundle, state, expires_at,"
                " continuity_event_id, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (handoff_id, agent_id, to_agent_id, task_id, workstream_id,
                 canonical_json(bundle), HANDOFF_OPEN, expires_at,
                 event["event_id"], now, now))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    except _IntegrityError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "integrity_failed", str(exc), 503, "integrity_failed")
    _audit(conn, agent_id, operation, "allowed", audit_id,
           target_type="amacg_handoffs", target_id=handoff_id,
           detail={"to_agent_id": to_agent_id,
                   "sequence_no": event["sequence_no"]})
    return _ok({"handoff_id": handoff_id, "state": HANDOFF_OPEN,
                "event_id": event["event_id"],
                "sequence_no": event["sequence_no"]}, audit_id)


def _get_handoff(conn, handoff_id):
    return _fetch_one(conn, "SELECT * FROM amacg_handoffs WHERE handoff_id = ?",
                      (handoff_id,))


def handoff_accept(conn, agent_id, **params):
    """Accept an open handoff. Only the named recipient may accept
    (or, for ``*``, any active agent, who becomes the recipient)."""
    operation = OP_HANDOFF_ACCEPT
    audit_id = _new_audit_id()
    ensure_operations_tables(conn)
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"handoff_id"})
        handoff_id = _as_uuid(_require(params, "handoff_id"), "handoff_id")
        handoff = _get_handoff(conn, handoff_id)
        if handoff is None:
            raise _NotFoundError("no handoff %r" % (handoff_id,))
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    except _NotFoundError as exc:
        _audit(conn, agent_id, operation, "allowed", audit_id,
               detail={"outcome": "not_found"})
        return _err("not_found", str(exc), audit_id, 404)
    if handoff["state"] != HANDOFF_OPEN:
        return _deny(conn, agent_id, operation, audit_id,
                     "handoff_not_open",
                     "handoff %r is %s, not open"
                     % (handoff_id, handoff["state"]),
                     409, "handoff_not_open",
                     target_type="amacg_handoffs", target_id=handoff_id)
    if handoff["expires_at"] is not None and \
            handoff["expires_at"] < _now():
        conn.execute(
            "UPDATE amacg_handoffs SET state = ?, updated_at = ?"
            " WHERE handoff_id = ?",
            (HANDOFF_EXPIRED, _now(), handoff_id))
        conn.commit()
        return _deny(conn, agent_id, operation, audit_id,
                     "handoff_expired",
                     "handoff %r expired at %s"
                     % (handoff_id, handoff["expires_at"]),
                     409, "handoff_expired",
                     target_type="amacg_handoffs", target_id=handoff_id)
    if handoff["to_agent_id"] != "*" and \
            handoff["to_agent_id"] != agent_id:
        return _deny(conn, agent_id, operation, audit_id,
                     "handoff_not_recipient",
                     "handoff %r is addressed to %r, not %r"
                     % (handoff_id, handoff["to_agent_id"], agent_id),
                     403, "handoff_not_recipient",
                     target_type="amacg_handoffs", target_id=handoff_id)
    try:
        _begin_write(conn)
        try:
            _require_chain_ok(conn)
            now = _now()
            new_to = (agent_id if handoff["to_agent_id"] == "*"
                      else handoff["to_agent_id"])
            conn.execute(
                "UPDATE amacg_handoffs SET state = ?, to_agent_id = ?,"
                " accepted_by = ?, updated_at = ? WHERE handoff_id = ?",
                (HANDOFF_ACCEPTED, new_to, agent_id, now, handoff_id))
            updated = dict(handoff)
            updated["to_agent_id"] = new_to
            event = _append_event(
                conn, agent_id=agent_id, audit_id=audit_id,
                operation=operation,
                workstream_id=handoff["workstream_id"],
                event_type="handoff.accepted",
                title="Handoff %s accepted by %s"
                % (handoff_id[:8], agent_id),
                summary="Handoff %s accepted" % (handoff_id,),
                detail={"handoff_id": handoff_id,
                        "from_agent_id": handoff["from_agent_id"],
                        "to_agent_id": new_to,
                        "task_id": handoff["task_id"],
                        "accepted_by": agent_id,
                        "accepted_at": now},
                task_id=handoff["task_id"], handoff_id=handoff_id)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    except _IntegrityError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "integrity_failed", str(exc), 503, "integrity_failed")
    _audit(conn, agent_id, operation, "allowed", audit_id,
           target_type="amacg_handoffs", target_id=handoff_id,
           detail={"sequence_no": event["sequence_no"]})
    return _ok({"handoff_id": handoff_id, "state": HANDOFF_ACCEPTED,
                "event_id": event["event_id"],
                "sequence_no": event["sequence_no"]}, audit_id)


def handoff_complete(conn, agent_id, **params):
    """Complete an accepted handoff. Only the accepting agent (or the
    owner) may complete it."""
    operation = OP_HANDOFF_COMPLETE
    audit_id = _new_audit_id()
    ensure_operations_tables(conn)
    denied = _gate(conn, agent_id, operation, audit_id)
    if denied is not None:
        return denied
    try:
        _check_unknown(params, {"handoff_id", "outcome", "event_id"})
        handoff_id = _as_uuid(_require(params, "handoff_id"), "handoff_id")
        outcome = _as_str(_require(params, "outcome"), "outcome",
                          max_len=MAX_OUTCOME)
        work_event_id = params.get("event_id")
        if work_event_id is not None:
            _as_uuid(work_event_id, "event_id")
            if _fetch_one(conn,
                          "SELECT event_id FROM continuity_events"
                          " WHERE event_id = ?",
                          (work_event_id,)) is None:
                raise _NotFoundError(
                    "no continuity event %r" % (work_event_id,))
        handoff = _get_handoff(conn, handoff_id)
        if handoff is None:
            raise _NotFoundError("no handoff %r" % (handoff_id,))
    except _ValidationError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "validation_failed", str(exc), 400,
                     "validation_failed")
    except _NotFoundError as exc:
        _audit(conn, agent_id, operation, "allowed", audit_id,
               detail={"outcome": "not_found"})
        return _err("not_found", str(exc), audit_id, 404)
    if handoff["state"] != HANDOFF_ACCEPTED:
        return _deny(conn, agent_id, operation, audit_id,
                     "handoff_not_accepted",
                     "handoff %r is %s, not accepted"
                     % (handoff_id, handoff["state"]),
                     409, "handoff_not_accepted",
                     target_type="amacg_handoffs", target_id=handoff_id)
    if handoff["accepted_by"] != agent_id and not _is_owner(agent_id):
        return _deny(conn, agent_id, operation, audit_id,
                     "handoff_not_recipient",
                     "handoff %r was accepted by %r, not %r"
                     % (handoff_id, handoff["accepted_by"], agent_id),
                     403, "handoff_not_recipient",
                     target_type="amacg_handoffs", target_id=handoff_id)
    try:
        _begin_write(conn)
        try:
            _require_chain_ok(conn)
            now = _now()
            conn.execute(
                "UPDATE amacg_handoffs SET state = ?, outcome = ?,"
                " updated_at = ? WHERE handoff_id = ?",
                (HANDOFF_COMPLETED, outcome, now, handoff_id))
            event = _append_event(
                conn, agent_id=agent_id, audit_id=audit_id,
                operation=operation,
                workstream_id=handoff["workstream_id"],
                event_type="handoff.completed",
                title="Handoff %s completed by %s"
                % (handoff_id[:8], agent_id),
                summary=outcome[:MAX_SUMMARY],
                detail={"handoff_id": handoff_id,
                        "from_agent_id": handoff["from_agent_id"],
                        "to_agent_id": handoff["to_agent_id"],
                        "task_id": handoff["task_id"],
                        "outcome": outcome,
                        "event_id": work_event_id},
                task_id=handoff["task_id"], handoff_id=handoff_id)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    except _IntegrityError as exc:
        return _deny(conn, agent_id, operation, audit_id,
                     "integrity_failed", str(exc), 503, "integrity_failed")
    _audit(conn, agent_id, operation, "allowed", audit_id,
           target_type="amacg_handoffs", target_id=handoff_id,
           detail={"sequence_no": event["sequence_no"]})
    return _ok({"handoff_id": handoff_id, "state": HANDOFF_COMPLETED,
                "event_id": event["event_id"],
                "sequence_no": event["sequence_no"]}, audit_id)


__all__ = [
    "ALL_OPERATIONS", "WRITE_OPERATIONS", "EVENT_TYPE_VOCABULARY",
    "PROPOSABLE_TASK_FIELDS", "OWNER_AGENT_IDS",
    "ensure_operations_tables",
    "continuity_retrieve", "task_discover", "source_retrieve",
    "finding_register", "task_update_propose", "task_update_apply",
    "event_append", "checkpoint_create", "integrity_verify",
    "handoff_create", "handoff_accept", "handoff_complete",
]
