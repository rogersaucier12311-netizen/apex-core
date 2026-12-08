#!/usr/bin/env python3
"""Handoff records — the ONLY thing that crosses a workspace boundary.

Research worker D §4.5: exactly three crossings exist, each in
exactly one form, and every crossing is a handoff record (or a
proposal) with a mandatory continuity event. No raw files, draft
notes, or credentials ever cross a boundary. No informal crossing —
no file copied by hand between workspaces, no chat message
substituting for the record.

* Submission for review (lab -> review): handoff record + read-only
  snapshot reference — deliverable path, content hash (sha256),
  task_id, workstream, producer agent/team, acceptance criteria,
  test command + expected result. Never credentials, never the live
  working directory, never draft notes.
* Review report (review -> lab): handoff record + issued report in
  ``review/findings/`` — verdict per criterion, failing evidence
  attached, reviewer identity, case id, snapshot hash reviewed.
  Never draft deliberation.
* Rework instruction (review -> lab, via coordinator): proposal
  record or new task assignment — the exact field-level change
  requested. Never a rewritten deliverable.

This module writes and validates those records. A record is one JSON
file in the workspace's ``outbox/`` (leaving) or ``inbox/``
(arriving); the coordinator moves a record from one workspace's
outbox to the other's inbox — producers never enter the review
workspace and reviewers never write into the lab.
"""

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone

SUBMISSION_FIELDS = (
    "deliverable_path", "content_sha256", "task_id", "workstream",
    "producer_agent_id", "producer_team_id", "acceptance_criteria",
    "test_command", "expected_result",
)

REPORT_FIELDS = (
    "case_id", "deliverable_id", "snapshot_sha256", "reviewer_agent_id",
    "verdicts", "overall_verdict",
)

REWORK_FIELDS = (
    "case_id", "task_id", "requested_changes",
)

_KINDS = {
    "submission": SUBMISSION_FIELDS,
    "report": REPORT_FIELDS,
    "rework": REWORK_FIELDS,
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _validate(kind, record):
    fields = _KINDS[kind]
    missing = [f for f in fields if f not in record or record[f] in
               (None, "")]
    if missing:
        raise ValueError("handoff record kind %r is missing fields: %s"
                         % (kind, ", ".join(missing)))
    if kind == "submission":
        digest = record["content_sha256"]
        if (not isinstance(digest, str) or len(digest) != 64
                or any(c not in "0123456789abcdef" for c in digest)):
            raise ValueError("content_sha256 must be a 64-char lowercase "
                             "hex sha256 digest")
        if not isinstance(record["acceptance_criteria"], list):
            raise ValueError("acceptance_criteria must be a list")
        if not isinstance(record["test_command"], list):
            raise ValueError("test_command must be a list (argv)")
    if kind == "report":
        if record["overall_verdict"] not in ("pass", "fail",
                                             "unverifiable"):
            raise ValueError("overall_verdict must be pass/fail/"
                             "unverifiable")
        if record["overall_verdict"] == "pass":
            bad = [v for v in record["verdicts"]
                   if v.get("verdict") != "pass"]
            if bad:
                raise ValueError("overall pass with a non-pass criterion "
                                 "verdict is not allowed")
    if kind == "rework":
        if not isinstance(record["requested_changes"], list):
            raise ValueError("requested_changes must be a list")


def write_handoff(workspace_path, kind, record, direction="out",
                  now=None):
    """Write one validated handoff record to a workspace's inbox or
    outbox. Returns the stored record (with ``handoff_id`` and
    ``recorded_at`` added). Raises ValueError on missing/invalid
    fields. The record is never edited after writing — a correction
    is a new record referencing the old ``handoff_id``."""
    if kind not in _KINDS:
        raise ValueError("unknown handoff kind %r (known: %s)"
                         % (kind, ", ".join(sorted(_KINDS))))
    if direction not in ("in", "out"):
        raise ValueError("direction must be 'in' or 'out'")
    stored = dict(record)
    _validate(kind, stored)
    stored["kind"] = kind
    stored["handoff_id"] = uuid.uuid4().hex
    stored["recorded_at"] = now or _now()
    box = "inbox" if direction == "in" else "outbox"
    box_dir = os.path.join(str(workspace_path), box)
    os.makedirs(box_dir, exist_ok=True)
    path = os.path.join(box_dir, stored["handoff_id"] + ".json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(stored, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)
    return stored


def read_handoff(workspace_path, handoff_id, direction="out"):
    """One handoff record by id, or None."""
    box = "inbox" if direction == "in" else "outbox"
    path = os.path.join(str(workspace_path), box,
                        handoff_id + ".json")
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def list_handoffs(workspace_path, direction="out", kind=None):
    """All handoff records in a box, optionally filtered by kind,
    ordered by recorded_at."""
    box = "inbox" if direction == "in" else "outbox"
    box_dir = os.path.join(str(workspace_path), box)
    if not os.path.isdir(box_dir):
        return []
    out = []
    for name in sorted(os.listdir(box_dir)):
        if not name.endswith(".json"):
            continue
        with open(os.path.join(box_dir, name), "r",
                  encoding="utf-8") as fh:
            record = json.load(fh)
        if kind is None or record.get("kind") == kind:
            out.append(record)
    out.sort(key=lambda r: (r.get("recorded_at", ""), r["handoff_id"]))
    return out


def sha256_file(path):
    """sha256 hex digest of a file (for submission snapshots)."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()
