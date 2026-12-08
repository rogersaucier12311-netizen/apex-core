"""Gateway audit log: hash-chained, append-only, verifiable.

Table ``amacg_audit_log`` (created by :func:`ensure_audit_tables`):
    audit_id TEXT PK (uuid string), occurred_at TEXT, agent_id TEXT,
    operation TEXT, target_type TEXT, target_id TEXT, result TEXT,
    detail TEXT (canonical JSON), previous_audit_hash TEXT,
    audit_hash TEXT.

Chain rule (same shape as the event chain; see ``amacg.canonical``):
the first entry's previous hash is ``"GENESIS"``; each later entry's
``previous_audit_hash`` is the prior entry's ``audit_hash``; and::

    audit_hash = sha256_hex(canonical_json({**content,
                                            "previous_audit_hash": P}))

where content is the entry's fields except ``audit_hash`` /
``previous_audit_hash`` (detail parsed as JSON before hashing).
Append order is rowid order: entries are only ever appended by
:func:`log_action`, so the verifier walks rows in rowid order.

The log is append-only by discipline: there is no delete/update
function in this module. Tampering with any stored entry (or its
linkage) is detected by :func:`verify_audit_chain`, which returns
``(ok, problems)`` like the event-chain verifier and never mutates.
"""

import json
import sqlite3
import uuid
from datetime import datetime, timezone

from amacg.canonical import GENESIS, compute_audit_hash

AUDIT_DDL = """
CREATE TABLE IF NOT EXISTS amacg_audit_log (
    audit_id TEXT PRIMARY KEY,
    occurred_at TEXT NOT NULL,
    agent_id TEXT,
    operation TEXT NOT NULL,
    target_type TEXT,
    target_id TEXT,
    result TEXT,
    detail TEXT NOT NULL DEFAULT '{}',
    previous_audit_hash TEXT NOT NULL,
    audit_hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_agent
    ON amacg_audit_log (agent_id);
CREATE INDEX IF NOT EXISTS idx_audit_operation
    ON amacg_audit_log (operation);
"""


def ensure_audit_tables(conn):
    """Create the audit table if missing (idempotent)."""
    conn.executescript(AUDIT_DDL)
    conn.commit()


def log_action(conn, agent_id, operation, target_type=None, target_id=None,
               result=None, detail=None, occurred_at=None, audit_id=None):
    """Append one hash-chained audit entry. Returns the entry dict.

    ``detail`` is stored as canonical JSON (a dict, or any JSON value;
    None stores ``{}``). ``occurred_at`` defaults to now (UTC ISO-8601);
    ``audit_id`` defaults to a fresh uuid4 hex string. The caller must
    hold no other writer to the same connection concurrently — the
    read-head-then-append is one transaction (``BEGIN IMMEDIATE``),
    matching the single-writer discipline of handoff-core.
    """
    if not operation:
        raise ValueError("operation must be a non-empty string")
    ensure_audit_tables(conn)
    entry_id = audit_id or uuid.uuid4().hex
    when = occurred_at or datetime.now(timezone.utc).isoformat()
    detail_text = json.dumps(detail if detail is not None else {},
                             sort_keys=True, separators=(",", ":"),
                             ensure_ascii=False)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.row_factory = sqlite3.Row
        last = conn.execute(
            "SELECT audit_hash FROM amacg_audit_log"
            " ORDER BY rowid DESC LIMIT 1").fetchone()
        previous_hash = last["audit_hash"] if last is not None else GENESIS
        row = {
            "audit_id": entry_id,
            "occurred_at": when,
            "agent_id": agent_id,
            "operation": operation,
            "target_type": target_type,
            "target_id": target_id,
            "result": result,
            "detail": detail_text,
        }
        audit_hash = compute_audit_hash(row, previous_hash)
        conn.execute(
            "INSERT INTO amacg_audit_log"
            "(audit_id, occurred_at, agent_id, operation, target_type,"
            " target_id, result, detail, previous_audit_hash, audit_hash)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (entry_id, when, agent_id, operation, target_type, target_id,
             result, detail_text, previous_hash, audit_hash),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {
        "audit_id": entry_id,
        "occurred_at": when,
        "agent_id": agent_id,
        "operation": operation,
        "target_type": target_type,
        "target_id": target_id,
        "result": result,
        "detail": json.loads(detail_text),
        "previous_audit_hash": previous_hash,
        "audit_hash": audit_hash,
    }


def verify_audit_chain(conn):
    """Verify the audit hash chain (append order = rowid order).

    Checks each entry's ``previous_audit_hash`` against the expected
    value (``GENESIS`` for the first, else the prior entry's stored
    ``audit_hash``) and recomputes each ``audit_hash`` from the
    canonical entry content. Returns ``(ok, problems)``; never mutates.
    """
    problems = []
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM amacg_audit_log ORDER BY rowid").fetchall()
    except Exception as exc:
        return False, ["amacg_audit_log unreadable: %s" % (exc,)]
    previous_hash = GENESIS
    for index, row in enumerate(rows, start=1):
        if row["previous_audit_hash"] != previous_hash:
            problems.append(
                "audit entry %d (%s): previous_audit_hash %r != expected %r"
                % (index, row["audit_id"], row["previous_audit_hash"],
                   previous_hash))
        try:
            expected = compute_audit_hash(dict(row), previous_hash)
        except ValueError as exc:
            problems.append(
                "audit entry %d (%s): %s" % (index, row["audit_id"], exc))
            previous_hash = row["audit_hash"]
            continue
        if row["audit_hash"] != expected:
            problems.append(
                "audit entry %d (%s): audit_hash %r != recomputed %r"
                % (index, row["audit_id"], row["audit_hash"], expected))
        previous_hash = row["audit_hash"]
    if not rows:
        problems.append("amacg_audit_log is empty: no chain to verify")
    return (not problems), problems
