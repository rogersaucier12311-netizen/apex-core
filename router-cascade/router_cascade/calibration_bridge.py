#!/usr/bin/env python3
"""Bridge: wire cascade outcomes into the calibration store (W2).

The cascade (``cascade.py``) runs a ranked cascade with a verifier and
logs every stage to its own JSONL ledger — but nothing ever wrote those
outcomes into the calibration store, so the calibration loop never saw
them. This module closes that gap. It is the ONLY place that writes
cascade results into calibration; it imports ``calibration/store.py``
as a read-only library (never modified) and never writes to the
cascade ledger itself.

What it does, per completed cascade run:

* Re-scores every ranked candidate deterministically with
  ``xovei_scoring.score`` on the candidate's ``route_candidate`` and
  records that real scorer output as a ``kind='candidate'`` decision
  (``store.record_decision``, idempotent on ``decision_id``).
* Records one outcome per candidate that was actually attempted, via
  ``store.record_outcome`` with ``source="routing_outcome"`` and
  ``provenance="checker"`` — the verifier is the checker, and the
  outcome is verifier-measured, not router self-assessment. Router
  provenance is deliberately never used here: router-provenance
  outcomes are recorded and judged but EXCLUDED from weight
  calibration (D5), and cascade outcomes must stay calibratable
  evidence.

Status -> outcome mapping (see ``_outcome_for_candidate``):

* ``accepted`` — winning candidate: ``"success"``; every attempted
  non-winner: ``"failure"`` (verifier rejection or handler failure).
* ``failed_explicit`` / ``deadline_exceeded`` — every attempted
  candidate: ``"failure"``.
* No candidate ever attempted — the first-ranked candidate (the one
  the cascade would have tried first): ``"no_outcome"``. A failure is
  never invented for a candidate that never ran. A run with no
  eligible candidates at all has no candidate to record, so nothing
  is recorded for it.

Idempotency: decision ids are ``cascade:<cascade_id>:<candidate>``
and outcome idempotency keys are
``cascade-outcome:<cascade_id>:<candidate>``, both derived from the
cascade ``decision_id``. Recording the same run twice (or replaying
a ledger twice) changes nothing — ``record_decision`` replays on
``decision_id`` and ``record_outcome`` replays on the idempotency
key.

Safety: a run whose result carries a non-``None`` authorization is
refused outright (``ValueError``) — a score never grants permission,
and neither does a cascade result. This module calibrates nothing:
it only wires outcomes in. Calibration still needs >= 30 checked
outcomes before the first auto-apply, and no weight or threshold is
changed here.

Replay: ``replay_ledger_file`` re-reads a cascade ledger file and
records its completed runs without re-running them. Ledger events
carry score/decision but not scorer factors, so replayed decisions
are recorded from the ledger's own score/decision (marked
``replayed_from_ledger`` in the outcome detail) instead of a
re-score — the factors simply are not in the log.
"""

import sys
from pathlib import Path

CASCADE_DIR = Path(__file__).resolve().parent.parent
APEX_DIR = CASCADE_DIR.parent
if str(APEX_DIR) not in sys.path:
    sys.path.insert(0, str(APEX_DIR))
if str(APEX_DIR / "xovei-router") not in sys.path:
    sys.path.insert(0, str(APEX_DIR / "xovei-router"))

import xovei_scoring as _xs  # noqa: E402
from calibration import store as store_mod  # noqa: E402

MODULE_VERSION = "router-cascade-calibration-bridge/1.0"
SOURCE = "routing_outcome"
PROVENANCE = "checker"
ACTOR_ID = "router-cascade/1.0"


def decision_id_for(cascade_decision_id, candidate_name):
    """Deterministic calibration decision id for one cascade candidate."""
    return "cascade:%s:%s" % (cascade_decision_id, candidate_name)


def outcome_idempotency_key(cascade_decision_id, candidate_name):
    """Deterministic outcome idempotency key for one cascade candidate."""
    return "cascade-outcome:%s:%s" % (cascade_decision_id, candidate_name)


def _base_detail(cascade_result, replayed_from_ledger=False):
    return {
        "cascade_decision_id": cascade_result.get("decision_id"),
        "cascade_status": cascade_result.get("status"),
        "cascade_reason": cascade_result.get("reason"),
        "winning_candidate": cascade_result.get("winning_candidate"),
        "winning_stage": cascade_result.get("winning_stage"),
        "attempts": len(cascade_result.get("attempts") or []),
        "elapsed_ms": cascade_result.get("elapsed_ms"),
        "replayed_from_ledger": bool(replayed_from_ledger),
    }


def _outcome_for_candidate(cascade_result, candidate_name, attempt):
    """Map one candidate's part in the run to an outcome value.

    ``attempt`` is the run's attempt dict for this candidate, or None
    when the candidate was never attempted. Returns
    ``(outcome, detail_extra)`` or ``(None, None)`` when nothing
    should be recorded for this candidate.
    """
    status = cascade_result.get("status")
    winner = cascade_result.get("winning_candidate")
    if attempt is None:
        return None, None
    attempt_outcome = attempt.get("outcome")
    extra = {
        "attempt_outcome": attempt_outcome,
        "attempt_reason": attempt.get("reason"),
    }
    if attempt_outcome == "accepted":
        if status == "accepted" and candidate_name == winner:
            return "success", extra
        # An accepted attempt that did not win cannot happen (the
        # cascade returns on the first acceptance); treat it as a
        # failure rather than inventing a success.
        return "failure", extra
    if attempt_outcome == "rejected":
        extra["verifier_rejection"] = attempt.get("reason")
        return "failure", extra
    if attempt_outcome == "call_failed":
        extra["handler_failure"] = attempt.get("reason")
        return "failure", extra
    # Unknown attempt outcome: do not invent a label for it.
    return None, None


def _record_run(calibration_db, cascade_result, decision_records,
                *, profile="balanced", actor_id=ACTOR_ID,
                replayed_from_ledger=False):
    """Record decisions + outcomes for one run.

    ``decision_records`` maps candidate name -> scorer decision record
    (already carrying its deterministic ``decision_id``). Returns the
    summary dict.
    """
    if cascade_result.get("authorization") is not None:
        raise ValueError(
            "refusing to record cascade run %r: result carries an "
            "authorization — a cascade result never grants permission"
            % cascade_result.get("decision_id"))
    cascade_id = cascade_result.get("decision_id")
    if not cascade_id:
        raise ValueError("cascade result has no decision_id")
    attempts = cascade_result.get("attempts") or []
    attempted = {}
    for attempt in attempts:
        # First attempt per candidate wins; a candidate is attempted
        # at most once per run, but never let a duplicate overwrite.
        attempted.setdefault(attempt.get("candidate"), attempt)
    status = cascade_result.get("status")
    winner = cascade_result.get("winning_candidate")

    # Full ranked list for counterfactual replay (every candidate's
    # factors/scores, not just the winner's).
    all_scores = []
    candidates_blob = []
    for name, record in decision_records.items():
        all_scores.append({"candidate": name, "score": record.get("score"),
                           "decision": record.get("decision")})
        candidates_blob.append({"candidate": name,
                                "factors": record.get("factors") or {},
                                "score": record.get("score"),
                                "decision": record.get("decision")})

    recorded = []
    skipped = []
    for name, record in decision_records.items():
        if record.get("authorization") is not None:
            raise ValueError(
                "refusing to record decision for %r: decision record "
                "carries an authorization" % name)
        row = store_mod.record_decision(
            calibration_db, record, "candidate", subject_id=name,
            all_candidate_scores=all_scores, candidates=candidates_blob)
        decision_id = row["decision_id"]

        outcome, extra = _outcome_for_candidate(
            cascade_result, name, attempted.get(name))
        if outcome is None and attempted.get(name) is None:
            # Never attempted. Only the first-ranked candidate of a
            # run with NO attempts at all gets a no_outcome; the rest
            # were never the routing decision in play.
            if not attempts and name == next(iter(decision_records)):
                outcome = "no_outcome"
                extra = {"attempt_outcome": None,
                         "no_attempt_reason":
                             cascade_result.get("reason")}
            else:
                skipped.append({"candidate": name,
                                "reason": "never attempted"})
                continue
        elif outcome is None:
            skipped.append({"candidate": name,
                            "reason": "unknown attempt outcome %r"
                            % attempted.get(name, {}).get("outcome")})
            continue
        detail = _base_detail(cascade_result,
                              replayed_from_ledger=replayed_from_ledger)
        detail.update(extra or {})
        out_row = store_mod.record_outcome(
            calibration_db, decision_id, outcome, detail=detail,
            source=SOURCE, actor_id=actor_id,
            idempotency_key=outcome_idempotency_key(cascade_id, name),
            provenance=PROVENANCE)
        recorded.append({"candidate": name, "decision_id": decision_id,
                         "outcome": outcome,
                         "outcome_id": out_row["outcome_id"]})
    summary = {
        "decision_id": cascade_id,
        "status": status,
        "winning_candidate": winner,
        "recorded": recorded,
        "skipped": skipped,
    }
    if not recorded and not decision_records:
        summary["note"] = ("no eligible candidates: no candidate "
                           "decision exists to record")
    elif not recorded:
        summary["note"] = ("no candidate was attempted and no "
                           "no_outcome was recorded")
    return summary


def record_cascade_result(calibration_db, cascade_result, ranked, *,
                          profile="balanced", actor_id=ACTOR_ID):
    """Record one completed cascade run into the calibration store.

    ``cascade_result`` is the dict returned by
    ``cascade.run_cascade``. ``ranked`` is the ranked list from
    ``cascade._rank_candidates`` — entries ``{"candidate":
    CascadeCandidate, "score": float, "decision": str}``. Each
    candidate is re-scored deterministically with
    ``xovei_scoring.score`` on its ``route_candidate`` so the recorded
    decision is the real scorer output, not a reconstruction.
    Returns a summary dict (see ``_record_run``).
    """
    decision_records = {}
    for entry in ranked or []:
        candidate = entry["candidate"]
        record = dict(_xs.score(candidate.route_candidate, profile))
        record["decision_id"] = decision_id_for(
            cascade_result.get("decision_id"), candidate.name)
        decision_records[candidate.name] = record
    return _record_run(calibration_db, cascade_result, decision_records,
                       profile=profile, actor_id=actor_id,
                       replayed_from_ledger=False)


def record_cascade_result_from_ledger(calibration_db, cascade_result,
                                      ranked_entries, *,
                                      profile="balanced",
                                      actor_id=ACTOR_ID):
    """Record one ledger-replayed cascade run.

    ``ranked_entries`` are the ``ranked`` dicts from a
    ``cascade.started`` ledger payload — ``{"candidate": name,
    "score": float, "decision": str}``. Ledger events carry
    score/decision but not scorer factors, so the decision record is
    built from the ledger's own values and marked as a replay (see
    the module docstring); the outcome detail carries
    ``replayed_from_ledger: true``.
    """
    decision_records = {}
    for entry in ranked_entries or []:
        name = entry["candidate"]
        record = {
            "decision_id": decision_id_for(
                cascade_result.get("decision_id"), name),
            "formula": store_mod.FORMULA_VERSION,
            "profile": profile,
            "candidate": name,
            "score": entry.get("score"),
            "decision": entry.get("decision"),
            "authorization": None,
            "factors": {},
            "contributions": {},
            "gates": {},
            "reasons": ["replayed from cascade ledger; scorer factors "
                        "are not stored in the ledger"],
            "defaults_applied": [],
        }
        decision_records[name] = record
    return _record_run(calibration_db, cascade_result, decision_records,
                       profile=profile, actor_id=actor_id,
                       replayed_from_ledger=True)


def _reconstruct_run(events):
    """Rebuild one run's (cascade_result, ranked, profile) from its
    ledger events. Returns None when the run has no terminal event
    (incomplete — not a completed run) or no started event."""
    started = None
    terminal = None
    attempts = []
    for event in events:
        payload = event.get("payload") or {}
        if event.get("event_type") == "cascade.started":
            started = payload
        elif event.get("event_type") in ("cascade.completed",
                                         "cascade.failed"):
            terminal = payload
        elif event.get("event_type") in (
                "cascade.stage_accepted", "cascade.stage_rejected",
                "cascade.stage_call_failed"):
            attempts.append(dict(payload))
    if started is None or terminal is None:
        return None
    cascade_result = {
        "decision_id": terminal.get("decision_id")
            or started.get("decision_id"),
        "status": terminal.get("status"),
        "reason": terminal.get("reason"),
        "winning_stage": terminal.get("winning_stage"),
        "winning_candidate": terminal.get("winning_candidate"),
        "result": None,
        "attempts": attempts,
        "elapsed_ms": terminal.get("elapsed_ms"),
        "max_depth": started.get("max_depth"),
        "total_deadline_s": started.get("total_deadline_s"),
        "authorization": terminal.get("authorization"),
    }
    return cascade_result, started.get("ranked") or [], \
        started.get("profile", "balanced")


def replay_ledger_file(calibration_db, ledger_path, *,
                       actor_id=ACTOR_ID):
    """Replay every completed run in a cascade ledger file into the
    calibration store. Idempotent: replaying the same file twice
    changes nothing. Runs whose terminal payload carries a non-None
    authorization are refused, not recorded. Returns a summary dict
    with per-run results plus ``refused`` / ``errors`` lists.
    """
    from router_cascade import ledger as ledger_mod
    ledger = ledger_mod.Ledger(str(ledger_path))
    events = ledger.events()
    runs = {}
    for event in events:
        runs.setdefault(event.get("subject_id"), []).append(event)
    summary = {"ledger": str(ledger_path), "runs": 0, "recorded": [],
               "refused": [], "errors": [], "skipped_incomplete": []}
    for decision_id in sorted(runs):
        reconstructed = _reconstruct_run(runs[decision_id])
        if reconstructed is None:
            summary["skipped_incomplete"].append(decision_id)
            continue
        cascade_result, ranked, profile = reconstructed
        summary["runs"] += 1
        try:
            result = record_cascade_result_from_ledger(
                calibration_db, cascade_result, ranked, profile=profile,
                actor_id=actor_id)
        except ValueError as exc:
            summary["refused"].append({"decision_id": decision_id,
                                       "reason": str(exc)})
            continue
        summary["recorded"].append(result)
    return summary
