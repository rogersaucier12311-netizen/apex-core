#!/usr/bin/env python3
"""AGIOS V1 — needs_review queue management: ageing, escalation, bulk review.

Builds on the canonical dual-database (``dual_db.py``, read-only library
here — this module never edits it) and adds the three things the
``review`` command does not do:

* **Ageing** — group the ``needs_review`` atoms into age bands
  (0-7d, 8-30d, 31-90d, 90d+) and list atoms older than N days,
  oldest first.
* **Escalation** — flag atoms older than a threshold for human
  attention by appending a ``needs_review_escalated`` ledger event
  in ``continuity.db``. Escalation never changes the atom's status
  and never decides anything: it is a flag + provenance, not an
  automatic decision. Re-escalation is idempotent — an atom with an
  open escalation (its latest queue-lifecycle event is an escalation
  with no resolution since) is not escalated twice. No schema
  change: the open/closed state is derived from the ledger events
  themselves, not from a new table or column.
* **Bulk review** — resolve a list of atom ids in one command, each
  through the EXISTING review paths (``dual_db.mark_superseded`` /
  ``dual_db.mark_contradicted``) or a keep-active path that appends
  a ``needs_review_resolved`` event and returns the atom to
  ``active``. Every resolution keeps its own ledger event and
  provenance — never a silent bulk status flip. The operator still
  names the decision per atom (or per explicit list with one stated
  decision); nothing here auto-merges or auto-deletes.

Age derivation
--------------
Primary source: the atom's stored ``extracted_at`` timestamp (the
atom timestamp; it is NOT NULL and ISO-8601-validated at ingest).
Fallback, when ``extracted_at`` is missing or unparseable: the
earliest queue-entry ledger event for the atom — the
``near_duplicate_flagged`` event if present, else the ``atom_stored``
event. If neither exists, the atom's age is unknown and it is
counted under ``"unknown"`` instead of a band.

Caveat: ``extracted_at`` is when the extractor minted the atom, not
when it was ingested. For atoms extracted long before ingest it
overstates queue age by that gap; in the real runs extraction and
ingest happen in the same pass, so the two agree within hours.

Event kinds introduced by this module (all in ``continuity.db``):

* ``needs_review_escalated`` — payload ``{atom_id, age_days,
  threshold_days, reason, flagged_at}``.
* ``needs_review_resolved`` — payload ``{atom_id, decision:
  "keep_active", reason, by: "human_review"}`` (keep-active path
  only; supersede/contradict resolutions reuse dual_db's existing
  ``atom_superseded`` / ``atom_contradicted`` events).

Stdlib only. Run from ~/workspace/github-apex-core/dual-db:
    python3 review_queue.py report --dir <run-dir>
    python3 -m review_queue report --dir <run-dir>
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import dual_db
from dual_db import (
    DualDbError,
    NotFoundError,
    list_needs_review,
    mark_contradicted,
    mark_superseded,
    paths_for,
    stats,
    verify_chain,
)

# Age bands: (label, upper bound in days, inclusive). Anything older
# than the last bound falls in "90d+".
AGE_BANDS = (
    ("0-7d", 7.0),
    ("8-30d", 30.0),
    ("31-90d", 90.0),
    ("90d+", None),
)

# Ledger event kinds that close (or supersede) an open escalation.
# An atom has an OPEN escalation iff the latest of these events for it
# is ``needs_review_escalated``.
_ESCALATION_KIND = "needs_review_escalated"
_RESOLVED_KIND = "needs_review_resolved"
_LIFECYCLE_KINDS = (
    _ESCALATION_KIND,
    _RESOLVED_KIND,
    "atom_superseded",
    "atom_contradicted",
    "atom_merged",
)

# Queue-entry event kinds, in preference order for the age fallback.
_FLAG_KIND = "near_duplicate_flagged"
_STORED_KIND = "atom_stored"


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------

def _parse_ts(value) -> datetime | None:
    """Parse an ISO-8601 timestamp (``Z`` suffix tolerated) or None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _as_of_datetime(as_of) -> datetime:
    """Normalise an ``as_of`` argument (None / datetime / ISO string)."""
    if as_of is None:
        return datetime.now(timezone.utc)
    if isinstance(as_of, datetime):
        return as_of if as_of.tzinfo else as_of.replace(tzinfo=timezone.utc)
    parsed = _parse_ts(as_of)
    if parsed is None:
        raise DualDbError(f"as_of is not a valid ISO-8601 timestamp: {as_of!r}")
    return parsed


def _band_for(age_days: float) -> str:
    for label, upper in AGE_BANDS:
        if upper is None or age_days <= upper:
            return label
    return AGE_BANDS[-1][0]  # unreachable; the last band is unbounded


# ---------------------------------------------------------------------------
# Age derivation
# ---------------------------------------------------------------------------

def _queue_entry_times(cont_path) -> dict:
    """Earliest queue-entry event time per atom id.

    Prefers ``near_duplicate_flagged`` (the moment the atom entered
    the review queue) over ``atom_stored``. Returns
    ``{atom_id: (datetime, kind)}``.
    """
    conn = dual_db.connect(cont_path)
    try:
        rows = conn.execute(
            "SELECT ts, kind, json_extract(payload, '$.atom_id') AS atom_id"
            " FROM events WHERE kind IN (?, ?) AND atom_id IS NOT NULL"
            " ORDER BY seq",
            (_FLAG_KIND, _STORED_KIND)).fetchall()
    finally:
        conn.close()
    out: dict[str, tuple[datetime, str]] = {}
    for row in rows:
        ts = _parse_ts(row["ts"])
        if ts is None or row["atom_id"] is None:
            continue
        current = out.get(row["atom_id"])
        if current is None:
            out[row["atom_id"]] = (ts, row["kind"])
        elif row["kind"] == _FLAG_KIND and current[1] != _FLAG_KIND:
            # A flag event beats an earlier stored event: queue entry
            # is when the atom was flagged, not when it was stored.
            out[row["atom_id"]] = (ts, row["kind"])
        elif row["kind"] == current[1] and ts < current[0]:
            out[row["atom_id"]] = (ts, row["kind"])
    return out


def _atom_age(atom: dict, entry_times: dict, as_of: datetime) -> dict:
    """Age of one needs_review atom row.

    Returns ``{"age_days": float|None, "flagged_at": str|None,
    "age_source": "extracted_at"|"near_duplicate_flagged"|
    "atom_stored"|"unknown"}``. ``age_days`` is clamped at 0 (an
    ``extracted_at`` in the future is a clock-skew artefact, not a
    negative age).
    """
    extracted = _parse_ts(atom.get("extracted_at"))
    if extracted is not None:
        age = (as_of - extracted).total_seconds() / 86400.0
        return {"age_days": round(max(0.0, age), 2),
                "flagged_at": atom["extracted_at"],
                "age_source": "extracted_at"}
    entry = entry_times.get(atom["id"])
    if entry is not None:
        ts, kind = entry
        age = (as_of - ts).total_seconds() / 86400.0
        return {"age_days": round(max(0.0, age), 2),
                "flagged_at": ts.isoformat().replace("+00:00", "Z"),
                "age_source": kind}
    return {"age_days": None, "flagged_at": None, "age_source": "unknown"}


def queue_with_ages(lib_path, cont_path, as_of=None) -> list:
    """Every ``needs_review`` atom with its derived age, oldest first.

    Each item is the atom row dict plus ``age_days`` (float, or None
    when no timestamp is derivable), ``flagged_at`` (the timestamp the
    age was measured from, ISO-8601, or None) and ``age_source``.
    Atoms with unknown age sort last.
    """
    when = _as_of_datetime(as_of)
    atoms = list_needs_review(lib_path)
    entry_times = _queue_entry_times(cont_path)
    out = []
    for atom in atoms:
        item = dict(atom)
        item.update(_atom_age(atom, entry_times, when))
        out.append(item)
    out.sort(key=lambda a: (
        a["age_days"] is None,
        -(a["age_days"] if a["age_days"] is not None else 0.0)))
    return out


# ---------------------------------------------------------------------------
# Ageing
# ---------------------------------------------------------------------------

def age_bands(lib_path, cont_path, as_of=None) -> dict:
    """``needs_review`` atoms grouped by age band, with counts.

    Returns ``{"0-7d": {"count": n, "atom_ids": [...]}, "8-30d": ...,
    "31-90d": ..., "90d+": ..., "unknown": {"count": n, "atom_ids":
    [...]}}``. ``"unknown"`` holds atoms whose age could not be
    derived from any timestamp (see :func:`_atom_age`).
    """
    bands = {label: {"count": 0, "atom_ids": []} for label, _ in AGE_BANDS}
    bands["unknown"] = {"count": 0, "atom_ids": []}
    for item in queue_with_ages(lib_path, cont_path, as_of):
        band = "unknown" if item["age_days"] is None else _band_for(item["age_days"])
        bands[band]["atom_ids"].append(item["id"])
        bands[band]["count"] += 1
    return bands


def list_aged(lib_path, cont_path, min_age_days: float, as_of=None) -> list:
    """``needs_review`` atoms older than ``min_age_days``, oldest first.

    Same item shape as :func:`queue_with_ages`. Atoms with unknown
    age are never listed (their age cannot be shown to exceed the
    threshold).
    """
    if min_age_days < 0:
        raise DualDbError("min_age_days must be >= 0")
    return [item for item in queue_with_ages(lib_path, cont_path, as_of)
            if item["age_days"] is not None and item["age_days"] > min_age_days]


# ---------------------------------------------------------------------------
# Escalation (flag + ledger event; never changes status)
# ---------------------------------------------------------------------------

def _open_escalations(cont_path) -> set:
    """Atom ids with an open escalation.

    Derived purely from the ledger: for each atom, the latest
    queue-lifecycle event (escalated / resolved / superseded /
    contradicted / merged) decides. Open iff that latest event is
    ``needs_review_escalated`` — a resolution since the escalation
    closes it, so a re-escalation after a resolution is legitimate.
    """
    conn = dual_db.connect(cont_path)
    try:
        placeholders = ",".join("?" * len(_LIFECYCLE_KINDS))
        rows = conn.execute(
            "SELECT kind, json_extract(payload, '$.atom_id') AS atom_id"
            " FROM events WHERE kind IN (%s) AND atom_id IS NOT NULL"
            " ORDER BY seq" % placeholders,
            _LIFECYCLE_KINDS).fetchall()
    finally:
        conn.close()
    latest: dict[str, str] = {}
    for row in rows:
        if row["atom_id"] is not None:
            latest[row["atom_id"]] = row["kind"]
    return {aid for aid, kind in latest.items() if kind == _ESCALATION_KIND}


def escalate(lib_path, cont_path, threshold_days: float, reason: str,
             as_of=None) -> dict:
    """Escalate ``needs_review`` atoms older than ``threshold_days``.

    Appends one ``needs_review_escalated`` ledger event per newly
    escalated atom (atom id, age days, reason) in a single attached
    transaction. Atoms already carrying an open escalation are
    skipped (idempotent: escalate twice -> one escalation event per
    atom). Escalation never changes an atom's status — the atom stays
    ``needs_review`` until a human resolves it.

    Returns ``{"escalated": [...], "already_escalated": [...],
    "below_threshold": n, "threshold_days": ..., "reason": ...}``
    with per-atom ``{"atom_id", "age_days", "event_seq"}`` entries.
    """
    if threshold_days < 0:
        raise DualDbError("threshold_days must be >= 0")
    if not reason or not isinstance(reason, str):
        raise DualDbError("reason must be a non-empty string")
    when = _as_of_datetime(as_of)
    aged = list_aged(lib_path, cont_path, threshold_days, as_of=when)
    already_open = _open_escalations(cont_path)
    conn = dual_db._attached(lib_path, cont_path)
    escalated = []
    already = []
    try:
        conn.execute("BEGIN IMMEDIATE")
        for item in aged:
            if item["id"] in already_open:
                already.append({"atom_id": item["id"],
                                "age_days": item["age_days"]})
                continue
            event = dual_db._append_event(conn, _ESCALATION_KIND, {
                "atom_id": item["id"],
                "age_days": item["age_days"],
                "threshold_days": threshold_days,
                "reason": reason,
                "flagged_at": item["flagged_at"],
                "age_source": item["age_source"],
            }, ts=when.isoformat().replace("+00:00", "Z"))
            escalated.append({"atom_id": item["id"],
                              "age_days": item["age_days"],
                              "event_seq": event["seq"]})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    total = len(queue_with_ages(lib_path, cont_path, as_of=when))
    return {"escalated": escalated, "already_escalated": already,
            "below_threshold": total - len(aged),
            "threshold_days": threshold_days, "reason": reason}


# ---------------------------------------------------------------------------
# Bulk resolution (one decision per atom, each with its own ledger event)
# ---------------------------------------------------------------------------

def _resolve_keep_active(lib_path, cont_path, atom_id: str,
                         reason: str | None) -> dict:
    """Keep-active path: return a ``needs_review`` atom to ``active``.

    One attached transaction: status flip (only from ``needs_review``)
    + one ``needs_review_resolved`` ledger event. The row, its
    content and its history are untouched otherwise.
    """
    conn = dual_db._attached(lib_path, cont_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT status FROM atoms WHERE id = ?", (atom_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"unknown atom: {atom_id}")
        if row["status"] != "needs_review":
            raise DualDbError(
                f"cannot resolve atom {atom_id}: status is {row['status']},"
                " not needs_review")
        conn.execute(
            "UPDATE atoms SET status = 'active' WHERE id = ?", (atom_id,))
        event = dual_db._append_event(conn, _RESOLVED_KIND, {
            "atom_id": atom_id, "decision": "keep_active",
            "reason": reason, "by": "human_review"})
        conn.commit()
        return {"atom_id": atom_id, "decision": "keep_active",
                "status": "active", "event_kind": _RESOLVED_KIND,
                "event_seq": event["seq"]}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def bulk_resolve(lib_path, cont_path, resolutions: list) -> dict:
    """Resolve a list of ``needs_review`` atoms, one decision each.

    ``resolutions`` is a list of ``{"atom_id": ..., "decision":
    "superseded"|"contradicted"|"keep", "by_atom": ...|None,
    "reason": ...|None}``. ``"superseded"`` / ``"contradicted"``
    delegate to ``dual_db.mark_superseded`` / ``mark_contradicted``
    (each writes its own ``atom_superseded`` / ``atom_contradicted``
    ledger event); ``"keep"`` returns the atom to ``active`` with a
    ``needs_review_resolved`` event. A failure on one atom (unknown
    id, wrong status, bad decision) is recorded in ``"failed"`` and
    does not stop the rest of the batch.

    Returns ``{"resolved": [...], "failed": [{"atom_id", "error"}]}``.
    """
    resolved = []
    failed = []
    for entry in resolutions:
        if not isinstance(entry, dict):
            failed.append({"atom_id": None,
                           "error": f"resolution is not an object: {entry!r:.80}"})
            continue
        atom_id = entry.get("atom_id")
        decision = entry.get("decision")
        by_atom = entry.get("by_atom")
        reason = entry.get("reason")
        try:
            if decision == "superseded":
                result = mark_superseded(lib_path, cont_path, atom_id, by_atom)
                resolved.append({"atom_id": atom_id, "decision": decision,
                                 "status": result["status"],
                                 "event_kind": "atom_superseded",
                                 "event_seq": result["event_seq"]})
            elif decision == "contradicted":
                result = mark_contradicted(lib_path, cont_path, atom_id, by_atom)
                resolved.append({"atom_id": atom_id, "decision": decision,
                                 "status": result["status"],
                                 "event_kind": "atom_contradicted",
                                 "event_seq": result["event_seq"]})
            elif decision == "keep":
                resolved.append(_resolve_keep_active(
                    lib_path, cont_path, atom_id, reason))
            else:
                raise DualDbError(
                    f"unknown decision {decision!r} for atom {atom_id}:"
                    " use superseded, contradicted, or keep")
        except (DualDbError, NotFoundError, sqlite3.Error) as exc:
            failed.append({"atom_id": atom_id, "error": str(exc)})
    return {"resolved": resolved, "failed": failed}


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def report(lib_path, cont_path, as_of=None) -> dict:
    """One JSON summary of the review queue.

    ``{"generated_at", "needs_review_total", "by_status",
    "by_age_band", "escalated_open", "escalated_atom_ids", "oldest",
    "ledger_valid", "ledger_events"}``. ``"oldest"`` is the oldest
    queued item (same shape as :func:`queue_with_ages` items, trimmed
    to id/age/flagged_at/source) or None when the queue is empty.
    """
    when = _as_of_datetime(as_of)
    queued = queue_with_ages(lib_path, cont_path, as_of=when)
    bands = age_bands(lib_path, cont_path, as_of=when)
    open_esc = _open_escalations(cont_path)
    open_in_queue = sorted(aid for aid in open_esc
                           if any(a["id"] == aid for a in queued))
    chain = verify_chain(cont_path)
    lib_stats = stats(lib_path, cont_path)
    oldest = None
    if queued and queued[0]["age_days"] is not None:
        first = queued[0]
        oldest = {"atom_id": first["id"], "age_days": first["age_days"],
                  "flagged_at": first["flagged_at"],
                  "age_source": first["age_source"]}
    return {
        "generated_at": when.isoformat().replace("+00:00", "Z"),
        "needs_review_total": len(queued),
        "by_status": lib_stats["atomic_library"]["by_status"],
        "by_age_band": {label: bands[label]["count"]
                        for label in list(bands)},
        "escalated_open": len(open_in_queue),
        "escalated_atom_ids": open_in_queue,
        "oldest": oldest,
        "ledger_valid": chain["valid"],
        "ledger_events": chain["events"],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _dir_args(parser) -> None:
    parser.add_argument("--dir", required=True,
                        help="directory holding atomic_library.db + continuity.db")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="review_queue",
        description="AGIOS V1 needs_review queue: ageing, escalation, bulk review")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("list", help="list needs_review atoms with ages, oldest first")
    _dir_args(p)
    p.add_argument("--as-of", default=None,
                   help="reference time, ISO-8601 (default: now)")

    p = sub.add_parser("age", help="age-band counts for the needs_review queue")
    _dir_args(p)
    p.add_argument("--as-of", default=None,
                   help="reference time, ISO-8601 (default: now)")

    p = sub.add_parser("aged", help="list needs_review atoms older than N days")
    p.add_argument("days", type=float, help="minimum age in days")
    _dir_args(p)
    p.add_argument("--as-of", default=None,
                   help="reference time, ISO-8601 (default: now)")

    p = sub.add_parser(
        "escalate",
        help="flag needs_review atoms older than N days (ledger event only;"
             " never changes status)")
    p.add_argument("days", type=float, help="age threshold in days")
    _dir_args(p)
    p.add_argument("--reason", required=True,
                   help="why these atoms are being escalated (stored in the event)")
    p.add_argument("--as-of", default=None,
                   help="reference time, ISO-8601 (default: now)")

    p = sub.add_parser(
        "resolve",
        help="resolve needs_review atoms: one stated decision per atom,"
             " each with its own ledger event")
    p.add_argument("decision", choices=("superseded", "contradicted", "keep"),
                   help="decision applied to every listed atom id")
    p.add_argument("atom_ids", nargs="+", help="atom ids to resolve")
    _dir_args(p)
    p.add_argument("--by", dest="by_atom", default=None,
                   help="id of the superseding/contradicting atom")
    p.add_argument("--reason", default=None,
                   help="reason recorded in the ledger event (keep path)")

    p = sub.add_parser("report", help="one JSON summary of the review queue")
    _dir_args(p)
    p.add_argument("--as-of", default=None,
                   help="reference time, ISO-8601 (default: now)")

    args = parser.parse_args(argv)
    lib_path, cont_path = paths_for(args.dir)
    try:
        if args.cmd == "list":
            rows = queue_with_ages(lib_path, cont_path, args.as_of)
            print(json.dumps(rows, indent=2, sort_keys=True, default=str))
            print(f"{len(rows)} atom(s) awaiting review", file=sys.stderr)
        elif args.cmd == "age":
            print(json.dumps(age_bands(lib_path, cont_path, args.as_of),
                             indent=2, sort_keys=True))
        elif args.cmd == "aged":
            rows = list_aged(lib_path, cont_path, args.days, args.as_of)
            print(json.dumps(rows, indent=2, sort_keys=True, default=str))
            print(f"{len(rows)} atom(s) older than {args.days} day(s)",
                  file=sys.stderr)
        elif args.cmd == "escalate":
            result = escalate(lib_path, cont_path, args.days, args.reason,
                              args.as_of)
            print(json.dumps(result, indent=2, sort_keys=True))
            print(f"escalated {len(result['escalated'])} atom(s);"
                  f" {len(result['already_escalated'])} already escalated;"
                  f" {result['below_threshold']} below threshold",
                  file=sys.stderr)
        elif args.cmd == "resolve":
            resolutions = [{"atom_id": aid, "decision": args.decision,
                            "by_atom": args.by_atom, "reason": args.reason}
                           for aid in args.atom_ids]
            result = bulk_resolve(lib_path, cont_path, resolutions)
            print(json.dumps(result, indent=2, sort_keys=True))
            print(f"resolved {len(result['resolved'])};"
                  f" failed {len(result['failed'])}", file=sys.stderr)
            if result["failed"]:
                return 2
        elif args.cmd == "report":
            print(json.dumps(report(lib_path, cont_path, args.as_of),
                             indent=2, sort_keys=True))
    except DualDbError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
