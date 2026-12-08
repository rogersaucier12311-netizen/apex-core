"""Shared canonicalization and hashing helpers for AMACG.

Stdlib only. Single definition point for every canonical form used by the
mirror seed, the integrity verifiers, and the audit log, so a hash computed
in one place verifies in another.

Canonical JSON (same convention as handoff-core ``agios.util``):
``json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)``.

TEST-ONLY HASH RULE: every hash produced by these helpers over seeded or
test data is a LOCAL test fixture computed on this machine. It is NOT a
value read from the live Supabase project and must never be presented as
one. See ``amacg/README.md``.
"""

import hashlib
import json

# First entry of a hash chain has no predecessor; the literal below is the
# agreed genesis marker, matching handoff-core's ``"GENESIS"`` convention.
GENESIS = "GENESIS"


def canonical_json(value):
    """Render *value* as canonical JSON (sorted keys, tight separators)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data):
    """SHA-256 hex digest of *data* (str is UTF-8 encoded, bytes as-is)."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def parse_json_text(text, default=None):
    """Parse a JSON TEXT column value; NULL/empty returns *default*.

    A malformed value raises ``ValueError`` with the offending text attached
    (callers that must report rather than raise should catch it).
    """
    if text is None or text == "":
        return default
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError("malformed JSON text: %r" % (text,)) from exc


def canonical_event_content(row):
    """Canonical content dict for one ``continuity_events`` row.

    ``row`` is a mapping with the event columns. JSON TEXT columns are
    parsed so the hash covers the JSON *value*, not its stored spelling.
    ``event_id``, ``event_hash`` and ``previous_event_hash`` are NOT part of
    the content: the id is an opaque key and the hashes are the chain
    linkage, folded in separately by :func:`compute_event_hash`.
    """
    return {
        "sequence_no": row["sequence_no"],
        "occurred_at": row["occurred_at"],
        "recorded_at": row["recorded_at"],
        "event_type": row["event_type"],
        "workstream_id": row["workstream_id"],
        "title": row["title"],
        "summary": row["summary"],
        "payload": parse_json_text(row["payload"], None),
        "source_refs": parse_json_text(row["source_refs"], None),
        "provenance": parse_json_text(row["provenance"], None),
    }


def compute_event_hash(row, previous_event_hash):
    """Hash for one event: sha256(canonical_json(content + previous hash)).

    ``previous_event_hash`` is ``GENESIS`` for sequence_no 1, otherwise the
    previous row's stored ``event_hash``. Binding the previous hash into
    this hash means reordering or splicing rows breaks verification even
    if the individual rows are untouched.
    """
    content = canonical_event_content(row)
    content["previous_event_hash"] = previous_event_hash
    return sha256_hex(canonical_json(content))


def canonical_checkpoint_content(row):
    """Canonical content dict for one ``continuity_checkpoints`` row.

    Covers the checkpoint's own fields including its supersede link;
    ``checkpoint_id`` and ``integrity_hash`` are excluded (key and digest).
    """
    return {
        "checkpoint_name": row["checkpoint_name"],
        "version": row["version"],
        "created_at": row["created_at"],
        "state": row["state"],
        "executive_summary": row["executive_summary"],
        "checkpoint_payload": parse_json_text(row["checkpoint_payload"], None),
        "source_refs": parse_json_text(row["source_refs"], None),
        "supersedes_checkpoint_id": row["supersedes_checkpoint_id"],
    }


def compute_checkpoint_hash(row):
    """Integrity hash for a checkpoint (TEST-ONLY over seeded fixtures)."""
    return sha256_hex(canonical_json(canonical_checkpoint_content(row)))


def canonical_audit_content(row):
    """Canonical content dict for one ``amacg_audit_log`` row.

    ``audit_id``, ``audit_hash`` and ``previous_audit_hash`` are excluded
    (key and chain linkage); see :func:`compute_audit_hash`.
    """
    return {
        "audit_id": row["audit_id"],
        "occurred_at": row["occurred_at"],
        "agent_id": row["agent_id"],
        "operation": row["operation"],
        "target_type": row["target_type"],
        "target_id": row["target_id"],
        "result": row["result"],
        "detail": parse_json_text(row["detail"], None),
    }


def compute_audit_hash(row, previous_audit_hash):
    """Hash for one audit entry: sha256(canonical_json(content + prev hash))."""
    content = canonical_audit_content(row)
    content["previous_audit_hash"] = previous_audit_hash
    return sha256_hex(canonical_json(content))
