#!/usr/bin/env python3
"""Append-only JSONL log for safe-run guard + detector events.

Closes the safe_run_check gap in calibration/registry.py: guard
refusals were NOT logged, so refusal counts in that evidence source
were under-counted. Every guard refusal, stale-lock removal and
detector report is now one JSON line in

    <RSOS_PROJECT>/outputs/manifests/safe_run_events.jsonl

(the same manifests directory as stage_run_history.jsonl, written by
bin/rsos_safe_run.sh). The guard writes the same record shape from
bash (see log_event() in rsos_safe_run.sh); this module is the writer
for the detector and the reader for the calibrator.

Record shape (one JSON object per line):

    {
      "event": "guard_refusal" | "stale_lock_removed" | "detector_report",
      "stage": "<stage name, e.g. stage_4; detector reports use
                'source_change_detector'>",
      "reason_code": "lock_held" | "active_process" | "stale_lock_removed"
                     | null,
      "reason": "<human-readable reason>",
      "created_at": "<ISO-8601 UTC>",
      "report_id": "<unique id, rep_<uuid hex>>",
      "detail": "<free text / detail for the event>",
      # detector_report only:
      "added_count": n, "changed_count": n, "deleted_count": n,
      "skipped_count": n, "unchanged_count": n,
      "recommendation": "FAST_REFRESH_ONLY" | "FULL_STAGE_1_REQUIRED",
      "dropbox_target": "<path>"
    }

How the calibrator reads it (no calibration/ change needed): each line
maps directly onto one evidence item via
``calibration.store.record_evidence`` —

    record_evidence(db, source_id="safe_run_check",
                    subject_type="stage_run" | "detector_report",
                    subject_id=<stage or report_id>,
                    kind=<event>, payload=<the line's dict>)

which satisfies the registry's disqualify_if: every record carries a
stage name and a report id, and every detector_report carries all of
its count fields. The items are monitoring-only (the registry says
this source informs gates via REVIEW, never an auto-applied change);
checker.judge_health has no safe_run_check branch, so they judge
"unknown" — counted, never silently dropped.

Stdlib only.
"""

import json
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

EVENTS_FILENAME = "safe_run_events.jsonl"

EVENT_KINDS = ("guard_refusal", "stale_lock_removed", "detector_report")

# reason_code values a guard_refusal may carry.
REFUSAL_REASON_CODES = ("lock_held", "active_process")

# Fields every record must carry (registry disqualify_if: "The run has
# no stage name / report id").
REQUIRED_FIELDS = ("event", "stage", "created_at", "report_id")

# Count fields every detector_report must carry (registry disqualify_if:
# "the detector report is missing its count fields").
DETECTOR_COUNT_FIELDS = ("added_count", "changed_count", "deleted_count",
                         "skipped_count", "unchanged_count")


def events_log_path(root):
    """Path of the event log under an RSOS project root."""
    return Path(root) / "outputs" / "manifests" / EVENTS_FILENAME


def new_record(event, stage, reason="", reason_code=None, detail="",
               **extra):
    """Build one log record. ``extra`` holds per-kind fields (e.g. the
    detector's count fields). Raises ValueError on an unknown kind."""
    if event not in EVENT_KINDS:
        raise ValueError("unknown safe-run event kind: %r" % (event,))
    record = {
        "event": event,
        "stage": stage,
        "reason_code": reason_code,
        "reason": reason,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "report_id": "rep_" + uuid.uuid4().hex,
        "detail": detail,
    }
    record.update(extra)
    return record


def append_event(root, record):
    """Append one record to the log under ``root``. Creates parent
    directories. Returns the record. Raises on I/O errors — callers
    that must never fail the guarded run catch and warn instead."""
    if not is_valid_record(record):
        raise ValueError("record fails validation: %r" % (record,))
    path = events_log_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")
    return record


def is_valid_record(record):
    """True when a record carries every required field, a known kind,
    and (for detector reports) all count fields."""
    if not isinstance(record, dict):
        return False
    if any(field not in record or record[field] in (None, "")
           for field in REQUIRED_FIELDS):
        return False
    if record["event"] not in EVENT_KINDS:
        return False
    if record["event"] == "detector_report":
        if any(field not in record
               for field in DETECTOR_COUNT_FIELDS):
            return False
    return True


def read_events(path):
    """Read the log at ``path``. Returns (records, malformed_count):
    blank lines are skipped, malformed JSON lines are counted, never
    silently treated as data. A missing file reads as empty."""
    path = Path(path)
    records = []
    malformed = 0
    if not path.exists():
        return records, malformed
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except ValueError:
            malformed += 1
    return records, malformed


def summarize_events(path):
    """Refusal counts the calibrator needs, from the log at ``path``.

    Returns counts by reason code and by stage, plus stale-lock
    removals and detector-report totals. Only valid records are
    counted; malformed lines are reported separately."""
    records, malformed = read_events(path)
    valid = [r for r in records if is_valid_record(r)]
    refusals = [r for r in valid if r["event"] == "guard_refusal"]
    return {
        "total_events": len(valid),
        "malformed_lines": malformed,
        "refusals": len(refusals),
        "refusals_by_reason": dict(
            Counter(r.get("reason_code") for r in refusals)),
        "refusals_by_stage": dict(
            Counter(r.get("stage") for r in refusals)),
        "stale_lock_removals": sum(
            1 for r in valid if r["event"] == "stale_lock_removed"),
        "detector_reports": sum(
            1 for r in valid if r["event"] == "detector_report"),
    }
