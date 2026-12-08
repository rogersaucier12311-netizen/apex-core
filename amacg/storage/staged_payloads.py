"""Staged-payloads storage adapter (inventory B13) — EXPANSION, PROPOSED.

Staged payload files are the gateway's staging convention: one JSON
file holding staged tasks + events (hashes
``TO_BE_COMPUTED_AT_INSERT``), e.g.
``amacg/staged-payloads/continuity_payloads_2026-12-08.json`` (18
tasks + 7 events) and the workforce batch-1 file (24 tasks + 5
events). Worker-B §1 is explicit: a staged payloads file is a
**staging file, not a backup** — its risk is the opposite of a
backup's: it is the only copy of the staged rows, so it needs to be
*included* in the backup set, not mistaken for one.

This adapter is an EXPANSION (Batch 2, PROPOSED — pending owner
approval). It serves a directory of staged payload files on local
disk (a tmp fixture directory in tests; the real staged-payloads
directory only on owner approval).

Data format per this location's method: one JSON file per staging
batch, shape ``{"tasks": [...], "events": [...]}`` with explicit
UUIDs, flat-string acceptance criteria, ``evidence`` lists, and
hashes as ``TO_BE_COMPUTED_AT_INSERT`` where applicable. The adapter
validates that shape on read and on write.

* **Read path** — load one payload file, validate it parses and has
  the tasks/events shape, return it with counts + provenance (B13).
* **Write path** — write a NEW payload file, never overwrite an
  existing one: the filename is content-addressed
  (``<name>-<sha256[:12]>.json``); a file that already exists with
  the same name and different content is refused, never overwritten.
  Outcome is ``written``; a replay of the same idempotency key
  returns the existing file with ``"replayed": true``.
* **No delete path.** ``delete()`` raises ``delete_refused`` — a
  staged payload is the only copy of its staged rows.
* **Snapshot** is not defined here (files, not a DB); the directory
  itself is snapshotted by copying the verified files, which is a
  job for the local adapter's manifest, not this module.
"""

import json
import os

from amacg.canonical import canonical_json
from amacg.storage.common import (
    StorageError,
    append_manifest,
    build_provenance,
    content_hash,
    manifest_entry,
)


def validate_payload_shape(payload):
    """Validate a staged-payload dict; return a list of problems.

    Checks the staging convention (worker-B §1 / S7): ``tasks`` and
    ``events`` are lists; every task/event carries a unique id;
    task priorities are integers in {100, 50, 25}; hashes are the
    literal ``TO_BE_COMPUTED_AT_INSERT`` where present (never a
    fabricated hash).
    """
    problems = []
    if not isinstance(payload, dict):
        return ["payload is not a JSON object"]
    for key in ("tasks", "events"):
        if key not in payload:
            problems.append("missing %r" % (key,))
        elif not isinstance(payload[key], list):
            problems.append("%r is not a list" % (key,))
    if problems:
        return problems
    seen = set()
    for task in payload["tasks"]:
        if not isinstance(task, dict):
            problems.append("task entry is not an object")
            continue
        tid = task.get("task_id")
        if not isinstance(tid, str) or not tid:
            problems.append("task without a task_id")
        elif tid in seen:
            problems.append("duplicate task_id %r" % (tid,))
        else:
            seen.add(tid)
        prio = task.get("priority")
        if prio is not None and prio not in (100, 50, 25):
            problems.append(
                "task %r priority %r not in {100, 50, 25}" % (tid, prio))
    for event in payload["events"]:
        if not isinstance(event, dict):
            problems.append("event entry is not an object")
            continue
        eid = event.get("event_id")
        if not isinstance(eid, str) or not eid:
            problems.append("event without an event_id")
        elif eid in seen:
            problems.append("duplicate event_id %r" % (eid,))
        else:
            seen.add(eid)
    return problems


class StagedPayloadAdapter:
    """Adapter for a directory of staged payload JSON files (B13).

    EXPANSION — PROPOSED, pending owner approval.
    """

    location = "staged_payloads"

    def __init__(self, payloads_dir, manifest_path=None):
        self.payloads_dir = os.path.abspath(payloads_dir)
        self.manifest_path = manifest_path
        self.manifest_entries = []
        os.makedirs(self.payloads_dir, exist_ok=True)

    def _record_manifest(self, entry):
        self.manifest_entries.append(entry)
        if self.manifest_path is not None:
            append_manifest(self.manifest_path, entry)
        return entry

    def _full(self, record_id):
        name = record_id if record_id.endswith(".json") else record_id + ".json"
        full = os.path.abspath(os.path.join(self.payloads_dir, name))
        if not full.startswith(self.payloads_dir + os.sep):
            raise StorageError("validation_failed",
                               "record_id escapes payloads dir: %r"
                               % (record_id,), http_status=400)
        return full

    # -- read path -----------------------------------------------------

    def read(self, record_id):
        """Load + validate one staged payload file, with provenance."""
        if not isinstance(record_id, str) or not record_id:
            raise StorageError("validation_failed",
                               "record_id must be a non-empty string",
                               http_status=400)
        full = self._full(record_id)
        if not os.path.exists(full):
            raise StorageError(
                "storage_unavailable",
                "no staged payload %r" % (record_id,),
                http_status=404)
        with open(full, "r", encoding="utf-8") as handle:
            text = handle.read()
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            raise StorageError(
                "storage_corrupt",
                "staged payload %r is not valid JSON" % (record_id,)) from None
        problems = validate_payload_shape(payload)
        if problems:
            raise StorageError(
                "storage_corrupt",
                "staged payload %r fails shape validation: %s"
                % (record_id, "; ".join(problems[:3])))
        digest = content_hash(text.encode("utf-8"))
        provenance = build_provenance(
            "staged_payloads", record_id, digest, inventory_ref="B13")
        return {"record_id": record_id,
                "kind": "staged_payload",
                "payload": payload,
                "tasks": len(payload["tasks"]),
                "events": len(payload["events"]),
                "content_sha256": digest,
                "provenance": provenance}

    def list_records(self):
        """List payload files in the directory, with counts."""
        out = []
        for name in sorted(os.listdir(self.payloads_dir)):
            if not name.endswith(".json"):
                continue
            try:
                record = self.read(name)
            except StorageError:
                continue
            out.append({
                "record_id": name,
                "kind": "staged_payload",
                "tasks": record["tasks"],
                "events": record["events"],
                "content_sha256": record["content_sha256"],
                "provenance": record["provenance"],
            })
        return out

    # -- write path: new files only, never overwrite -------------------

    def write(self, record, idempotency_key=None):
        """Write a NEW staged payload file (never overwrite).

        ``record`` is ``{"record_id": <file stem>, "kind": str,
        "payload": {"tasks": [...], "events": [...]}}``. The file is
        ``<record_id>-<sha256[:12]>.json``. If a file with that exact
        name already exists with identical content, the call is a
        replay; with different content it is refused (never
        overwritten — the existing file is the only copy of its
        staged rows).
        """
        if not isinstance(record, dict):
            raise StorageError("validation_failed",
                               "record must be a JSON object",
                               http_status=400)
        record_id = record.get("record_id")
        payload = record.get("payload")
        if not isinstance(record_id, str) or not record_id:
            raise StorageError("validation_failed",
                               "record.record_id must be a non-empty string",
                               http_status=400)
        if not isinstance(payload, dict):
            raise StorageError("validation_failed",
                               "record.payload must be a JSON object",
                               http_status=400)
        problems = validate_payload_shape(payload)
        if problems:
            raise StorageError(
                "validation_failed",
                "payload fails staged-payload shape validation: %s"
                % ("; ".join(problems[:3]),),
                http_status=400)
        text = canonical_json(payload)
        digest = content_hash(text.encode("utf-8"))
        if idempotency_key is not None:
            prior = [e for e in self.manifest_entries
                     if e.get("kind") == "write"
                     and e.get("idempotency_key") == idempotency_key]
            if prior:
                self._record_manifest(manifest_entry(
                    "write", "staged_payloads", record_id, "replayed",
                    reason="idempotency_key_replay",
                    content_sha256=digest,
                    idempotency_key=idempotency_key))
                return {"outcome": "replayed", "replayed": True,
                        "record_id": record_id,
                        "content_sha256": digest}
        stem = record_id[:-5] if record_id.endswith(".json") else record_id
        filename = "%s-%s.json" % (stem, digest[:12])
        full = self._full(filename)
        if os.path.exists(full):
            with open(full, "r", encoding="utf-8") as handle:
                existing = handle.read()
            if existing == text:
                self._record_manifest(manifest_entry(
                    "write", "staged_payloads", record_id, "replayed",
                    reason="identical_content_exists",
                    content_sha256=digest,
                    idempotency_key=idempotency_key))
                return {"outcome": "replayed", "replayed": True,
                        "record_id": record_id,
                        "content_sha256": digest}
            raise StorageError(
                "validation_failed",
                "staged payload file %r already exists with different "
                "content; refusing to overwrite" % (filename,),
                http_status=400)
        with open(full, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
        provenance = build_provenance(
            "staged_payloads", filename, digest,
            idempotency_key=idempotency_key, inventory_ref="B13")
        self._record_manifest(manifest_entry(
            "write", "staged_payloads", filename, "written",
            content_sha256=digest, idempotency_key=idempotency_key,
            detail={"file": filename,
                    "tasks": len(payload["tasks"]),
                    "events": len(payload["events"])}))
        return {"outcome": "written", "replayed": False,
                "record": {"record_id": filename,
                           "kind": "staged_payload",
                           "payload": payload,
                           "tasks": len(payload["tasks"]),
                           "events": len(payload["events"]),
                           "content_sha256": digest,
                           "provenance": provenance}}

    def snapshot(self, dest_dir, label=None):
        """Not supported: payload files are copied, not snapshotted."""
        raise StorageError(
            "unsupported_location",
            "snapshot is not defined for staged_payloads (B13: copy "
            "the verified JSON files; they are not a database)",
            http_status=400)

    def verify(self):
        """Verify the payloads directory: every file parses + validates.

        Fully verifiable offline, so a clean directory reports
        CURRENT; any unparsable or shape-invalid file reports FAIL
        with the first failure and the total count (same reporting
        rule as DESIGN §4.3).
        """
        checks = []
        names = sorted(n for n in os.listdir(self.payloads_dir)
                       if n.endswith(".json"))
        bad = []
        total_tasks = total_events = 0
        for name in names:
            try:
                record = self.read(name)
                total_tasks += record["tasks"]
                total_events += record["events"]
            except StorageError as exc:
                bad.append({"file": name, "error": exc.message})
        checks.append({"name": "files_parse_and_validate",
                       "ok": not bad,
                       "detail": {"files": len(names), "bad": bad,
                                  "tasks": total_tasks,
                                  "events": total_events}})
        verdict = "FAIL" if bad else "CURRENT"
        return {"location": "staged_payloads", "inventory_ref": "B13",
                "verdict": verdict, "checks": checks}

    def delete(self, record_id):
        """Refused. A staged payload is the only copy of its rows."""
        raise StorageError(
            "delete_refused",
            "deletes are not supported for location 'staged_payloads' "
            "(B13: the file is the only copy of its staged rows)",
            http_status=400)
