#!/usr/bin/env python3
"""Append-only hash-chained JSONL event log — the cascade's ledger.

Shape (deliberately the Handoff Core event shape, see
``handoff-core/agios/events.py``): every event carries ``event_id``,
``seq``, ``event_type``, ``subject_id``, ``actor_id``, ``payload``,
``created_at_ms``, ``idempotency_key``, ``previous_hash`` and
``event_hash`` where::

    event_hash = SHA256(canonical_json(envelope_without_hash))

and ``previous_hash`` is the previous event's hash (``"GENESIS"`` for
the first event). ``canonical_json`` is the same one-liner the core
uses: ``json.dumps(sort_keys=True, separators=(",", ":"))``.

Why a local JSONL log instead of writing into the Handoff Core ledger
directly: the core ledger lives in a SQLite DB owned by ``handoff-core``
(its ``connect()`` factory, its schema, its single-writer discipline).
Importing it here would couple the cascade to that DB file and to the
core package layout, and the cascade is also used standalone (tests,
demo, bucket routing) where no core DB exists. A JSONL log keeps the
cascade self-contained while staying replayable: each line is a complete
core-shaped event, so a later importer can feed the lines into
``agios.events.append_event`` with the same ``event_type`` /
``subject_id`` / ``payload`` / ``idempotency_key`` and reproduce the
chain. The log is append-only by construction (``verify()`` recomputes
every hash in seq order and fails on any gap or mismatch) — it is
tamper-*evident*, not tamper-*proof* (same honest limit as the core:
whoever holds the whole file can recompute a replacement chain).

Single-writer discipline: one process appends at a time. No locking is
implemented; the safe-run guard owns that concern for pipeline runs.
"""

import hashlib
import json
import os
import time
import uuid

GENESIS = "GENESIS"
ACTOR = "router-cascade/1.0"


def canonical_json(value):
    """Canonical JSON for hashing — same one-liner as handoff-core."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def _sha256_hex(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _now_ms():
    return int(time.time() * 1000)


def _new_id(prefix):
    return "%s_%s" % (prefix, uuid.uuid4().hex[:16])


class Ledger:
    """A hash-chained append-only JSONL log."""

    def __init__(self, path):
        self.path = path
        directory = os.path.dirname(os.path.abspath(path))
        if directory:
            os.makedirs(directory, exist_ok=True)

    def _read_all(self):
        """Return the list of event dicts (empty list when no file yet)."""
        if not os.path.exists(self.path):
            return []
        events = []
        with open(self.path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    events.append(json.loads(line))
        return events

    def append(self, event_type, subject_id, actor_id=ACTOR, payload=None,
               idempotency_key=None, created_at_ms=None):
        """Append one event. Returns the event dict.

        A repeat ``idempotency_key`` replays the existing event instead
        of writing a second row (same rule as the core ledger).
        """
        payload = dict(payload or {})
        events = self._read_all()
        if idempotency_key is not None:
            for old in events:
                if old.get("idempotency_key") == idempotency_key:
                    return dict(old, replayed=True)
        seq = len(events) + 1
        previous = events[-1]["event_hash"] if events else GENESIS
        envelope = {
            "event_id": _new_id("evt"),
            "seq": seq,
            "event_type": event_type,
            "subject_id": subject_id,
            "actor_id": actor_id,
            "payload": payload,
            "created_at_ms": (created_at_ms if created_at_ms is not None
                              else _now_ms()),
            "idempotency_key": idempotency_key,
            "previous_hash": previous,
        }
        envelope["event_hash"] = _sha256_hex(canonical_json(envelope))
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(canonical_json(envelope) + "\n")
        return dict(envelope, replayed=False)

    def verify(self):
        """Recompute the whole chain. Returns {"valid": bool, ...}."""
        events = self._read_all()
        previous = GENESIS
        for index, event in enumerate(events):
            if event.get("seq") != index + 1:
                return {"valid": False, "failed_seq": event.get("seq"),
                        "reason": "seq gap"}
            if event.get("previous_hash") != previous:
                return {"valid": False, "failed_seq": event.get("seq"),
                        "reason": "previous_hash mismatch"}
            check = {k: v for k, v in event.items() if k != "event_hash"}
            if _sha256_hex(canonical_json(check)) != event.get("event_hash"):
                return {"valid": False, "failed_seq": event.get("seq"),
                        "reason": "event_hash mismatch"}
            previous = event["event_hash"]
        return {"valid": True, "events": len(events), "head": previous}

    def events(self):
        """All events in seq order."""
        return self._read_all()
