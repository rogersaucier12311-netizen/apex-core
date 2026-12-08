"""Integrity verification for the AMACG mirror (read-only, never mutates).

Three verifiers, each returning ``(ok: bool, problems: list[str])``:

* :func:`verify_event_chain` — the hash-chained ``continuity_events``
  ledger: sequence contiguity from 1, previous-hash linkage, and
  recomputed event hashes.
* :func:`verify_checkpoint_chain` — the ``continuity_checkpoints``
  supersede chain: every link resolves, no cycles, no self-links.
* :func:`verify_references` — foreign-key references: workstream ids,
  ``parent_task_id``, and ``depends_on`` entries (plus event/artifact
  workstream ids).

Canonicalization (the exact rule the hashes commit to)
------------------------------------------------------
Event hash, for a row at sequence_no ``n`` with predecessor hash ``P``
(``"GENESIS"`` when n == 1)::

    content = {
        "sequence_no": ..., "occurred_at": ..., "recorded_at": ...,
        "event_type": ..., "workstream_id": ..., "title": ...,
        "summary": ..., "payload": <parsed JSON or null>,
        "source_refs": <parsed JSON or null>,
        "provenance": <parsed JSON or null>,
    }
    event_hash = sha256_hex(canonical_json({**content,
                                            "previous_event_hash": P}))

where ``canonical_json`` is ``json.dumps(value, sort_keys=True,
separators=(",", ":"), ensure_ascii=False)`` and JSON TEXT columns are
parsed before hashing, so the hash covers the JSON *value*, not its
stored spelling. ``event_id`` is not hashed (opaque key). The
implementation lives in ``amacg.canonical``; the seed uses the same
functions, so a correctly seeded mirror verifies clean.

TEST-ONLY HASH RULE: hashes recomputed here over seeded fixtures are
local test values, NOT live Supabase values. A mirror seeded from
real live rows (a future step, read-only, owner-approved) would carry
the live hashes instead; the verifier logic is identical either way.
"""

import json
import sqlite3

from amacg.canonical import (
    GENESIS,
    compute_event_hash,
    parse_json_text,
)


def _rows(conn, sql, params=()):
    conn.row_factory = sqlite3.Row
    return conn.execute(sql, params).fetchall()


def verify_event_chain(conn):
    """Verify the ``continuity_events`` hash chain.

    Checks, in ``sequence_no`` order:
    1. the first sequence_no is 1 and each next is exactly +1 (no gaps,
       no duplicates — duplicates are also caught by the UNIQUE
       constraint, but a tampered mirror may lack it);
    2. each row's ``previous_event_hash`` equals the expected value
       (``GENESIS`` for sequence_no 1, else the prior row's stored
       ``event_hash``);
    3. each row's ``event_hash`` equals the recomputed hash over its
       canonical content plus the previous hash (see module docstring).

    A row whose JSON TEXT columns are malformed is reported as a
    problem (its hash cannot be recomputed) rather than raising.
    """
    problems = []
    try:
        rows = _rows(conn, "SELECT * FROM continuity_events ORDER BY sequence_no")
    except Exception as exc:  # e.g. table missing
        return False, ["continuity_events unreadable: %s" % (exc,)]
    expected_seq = 1
    previous_hash = GENESIS
    for row in rows:
        seq = row["sequence_no"]
        if seq != expected_seq:
            problems.append(
                "sequence_no %s: expected %s (gap or duplicate in chain)"
                % (seq, expected_seq))
            # Keep walking with the observed seq so later rows are still
            # checked for linkage/hash problems.
            expected_seq = seq
        if row["previous_event_hash"] != previous_hash:
            problems.append(
                "sequence_no %s: previous_event_hash %r != expected %r"
                % (seq, row["previous_event_hash"], previous_hash))
        try:
            expected_hash = compute_event_hash(dict(row), previous_hash)
        except ValueError as exc:
            problems.append("sequence_no %s: %s" % (seq, exc))
            previous_hash = row["event_hash"]
            expected_seq = seq + 1
            continue
        if row["event_hash"] != expected_hash:
            problems.append(
                "sequence_no %s: event_hash %r != recomputed %r"
                % (seq, row["event_hash"], expected_hash))
        previous_hash = row["event_hash"]
        expected_seq = seq + 1
    if not rows:
        problems.append("continuity_events is empty: no chain to verify")
    return (not problems), problems


def verify_checkpoint_chain(conn):
    """Verify the ``continuity_checkpoints`` supersede chain.

    Checks: every non-NULL ``supersedes_checkpoint_id`` points at an
    existing checkpoint, no checkpoint supersedes itself, and following
    supersede links from any checkpoint terminates (no cycles).
    """
    problems = []
    try:
        rows = _rows(conn, "SELECT * FROM continuity_checkpoints")
    except Exception as exc:
        return False, ["continuity_checkpoints unreadable: %s" % (exc,)]
    by_id = {row["checkpoint_id"]: row for row in rows}
    for row in rows:
        target = row["supersedes_checkpoint_id"]
        if target is None:
            continue
        if target == row["checkpoint_id"]:
            problems.append(
                "checkpoint %s (%s): supersedes itself"
                % (row["checkpoint_id"], row["version"]))
            continue
        if target not in by_id:
            problems.append(
                "checkpoint %s (%s): supersedes missing checkpoint %s"
                % (row["checkpoint_id"], row["version"], target))
    # Cycle detection: walk each chain with a visited set.
    for row in rows:
        seen = [row["checkpoint_id"]]
        current = row["supersedes_checkpoint_id"]
        while current is not None and current in by_id:
            if current in seen:
                problems.append(
                    "checkpoint supersede cycle: %s"
                    % (" -> ".join(seen + [current])))
                break
            seen.append(current)
            current = by_id[current]["supersedes_checkpoint_id"]
    if not rows:
        problems.append("continuity_checkpoints is empty: no chain to verify")
    return (not problems), problems


def verify_references(conn):
    """Verify foreign-key references across the mirror tables.

    Checks:
    * ``tasks.workstream_id`` -> ``workstreams`` (when not NULL);
    * ``tasks.parent_task_id`` -> ``tasks`` (when not NULL);
    * every entry of ``tasks.depends_on`` (JSON array) -> ``tasks``;
      a malformed ``depends_on`` value is itself a problem;
    * ``continuity_events.workstream_id`` -> ``workstreams``;
    * ``artifact_registry.workstream_id`` -> ``workstreams``.
    """
    problems = []
    try:
        workstream_ids = {
            r[0] for r in conn.execute("SELECT workstream_id FROM workstreams")
        }
        task_ids = {r[0] for r in conn.execute("SELECT task_id FROM tasks")}
        tasks = _rows(conn, "SELECT task_id, workstream_id, parent_task_id,"
                            " depends_on FROM tasks")
        events = _rows(conn, "SELECT event_id, sequence_no, workstream_id"
                             " FROM continuity_events")
        artifacts = _rows(conn, "SELECT artifact_id, workstream_id"
                                " FROM artifact_registry")
    except Exception as exc:
        return False, ["reference tables unreadable: %s" % (exc,)]

    for task in tasks:
        tid = task["task_id"]
        ws = task["workstream_id"]
        if ws is not None and ws not in workstream_ids:
            problems.append(
                "task %s: workstream_id %r does not exist" % (tid, ws))
        parent = task["parent_task_id"]
        if parent is not None and parent not in task_ids:
            problems.append(
                "task %s: parent_task_id %r does not exist" % (tid, parent))
        raw_depends = task["depends_on"]
        if raw_depends is None or raw_depends == "":
            continue
        try:
            depends = parse_json_text(raw_depends, None)
        except ValueError as exc:
            problems.append("task %s: depends_on malformed: %s" % (tid, exc))
            continue
        if not isinstance(depends, list):
            problems.append(
                "task %s: depends_on is not a JSON array: %r" % (tid, raw_depends))
            continue
        for dep in depends:
            if dep not in task_ids:
                problems.append(
                    "task %s: depends_on entry %r does not exist" % (tid, dep))

    for event in events:
        ws = event["workstream_id"]
        if ws is not None and ws not in workstream_ids:
            problems.append(
                "continuity_event seq %s (%s): workstream_id %r does not exist"
                % (event["sequence_no"], event["event_id"], ws))

    for artifact in artifacts:
        ws = artifact["workstream_id"]
        if ws is not None and ws not in workstream_ids:
            problems.append(
                "artifact %s: workstream_id %r does not exist"
                % (artifact["artifact_id"], ws))

    return (not problems), problems
