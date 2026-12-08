#!/usr/bin/env python3
"""Outcome-collection harness: feed real routing decisions and their
checked outcomes into the calibration loop (W3).

The bridge (``router_cascade/calibration_bridge.py``) already wires
completed cascade runs into the calibration store as decisions +
outcomes — but nothing ever *collected* real runs, *checked* those
outcomes, or *reported* how close the loop is to its first
calibration. This module is that harness. It is the collection side
of the loop; it calibrates nothing.

What it does:

* ``collect_run`` — record one completed cascade run via the bridge,
  then run the real checker (``calibration.checker.check_new``) so
  the run's outcomes become *checked* evidence (correct / wrong /
  unknown / disqualified). Only checked outcomes count toward the
  gate; a recorded-but-unchecked outcome counts for nothing.
* ``collect_from_ledger`` — replay every completed run in a stored
  cascade ledger file the same way (idempotent: replaying twice
  changes nothing).
* ``gate_status`` — how many checked outcomes exist vs the 30-outcome
  gate (``calibrator.MIN_NEW_CHECKED`` — imported, never restated, so
  the harness can never drift from the calibrator's own gate). The
  count is the calibrator's own definition: checked evidence from a
  weight source with verdict correct/wrong, joined to a decision with
  factors, router provenance excluded (D5), counted since the last
  calibration (``last_evidence_seq``). ``no_outcome`` rows judge
  ``unknown`` and never count; router-provenance outcomes are judged
  but excluded; nothing here invents an outcome.
* ``verify_runs`` — replay a stored ledger and verify, run by run,
  that every recorded candidate has its decision and outcome rows in
  the store with matching values, plus ``verify_store`` (record hashes
  + ``quick_check``) and the ledger chain itself.
* ``report`` — a human-readable status report.

Safety: this module never changes a weight, a threshold, or the
scoring formula, never calls the calibrator, never enables
auto-apply, and never applies an update. It only records real runs
(via the bridge, which refuses authorization-carrying results) and
judges them with the real checker. The router is UNCALIBRATED until
30 checked outcomes exist AND a calibration actually applies; this
module reports the gate, it never claims the router is calibrated —
``gate_status`` reports ``calibrated: False`` unless a calibration
row exists in the store, and even a met gate only means "the
calibrator may now run", not "calibrated".

Stdlib only. Run from the router-cascade/ directory::

    python3 -m outcome_collection status --db state/calibration.db
    python3 -m outcome_collection collect --ledger state/cascade_log.jsonl
    python3 -m outcome_collection verify --db state/calibration.db \\
        --ledger state/cascade_log.jsonl
"""

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

CASCADE_DIR = Path(__file__).resolve().parent
APEX_DIR = CASCADE_DIR.parent
if str(APEX_DIR) not in sys.path:
    sys.path.insert(0, str(APEX_DIR))
if str(APEX_DIR / "xovei-router") not in sys.path:
    sys.path.insert(0, str(APEX_DIR / "xovei-router"))

from calibration import checker as checker_mod  # noqa: E402
from calibration import calibrator as calibrator_mod  # noqa: E402
from calibration import store as store_mod  # noqa: E402
from router_cascade import calibration_bridge as bridge_mod  # noqa: E402
from router_cascade import ledger as ledger_mod  # noqa: E402

MODULE_VERSION = "router-cascade-outcome-collection/1.0"
ACTOR_ID = bridge_mod.ACTOR_ID
DEFAULT_DB = str(CASCADE_DIR / "state" / "calibration.db")

# The gate, imported from the calibrator — never restated here, so
# the harness and the calibrator cannot disagree about it.
MIN_CHECKED_OUTCOMES = calibrator_mod.MIN_NEW_CHECKED


def ensure_db(db_path):
    """Create the calibration DB (schema + state seed) if absent.

    Idempotent. The parent directory is created; the store itself is
    the shared Handoff Core ledger + calibration schema, so a fresh
    file works and an existing one is left alone.
    """
    parent = os.path.dirname(os.path.abspath(str(db_path)))
    if parent:
        os.makedirs(parent, exist_ok=True)
    store_mod.initialize(str(db_path))
    return str(db_path)


def _connect(db_path):
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def gate_status(db_path):
    """Checked-outcome counts vs the 30-outcome gate. Read-only
    apart from creating the (empty) store when none exists yet.

    Returns a dict with the raw counts, the gate count under the
    calibrator's own definition (``build_checked_dataset``), the
    verdict/source breakdowns, and the calibration state. The router
    is reported ``calibrated`` only when a calibration row exists in
    the store; a met gate alone never flips that flag.
    """
    ensure_db(db_path)
    dataset = calibrator_mod.build_checked_dataset(db_path)
    state = store_mod.get_state(db_path)
    last_seq = state.get("last_evidence_seq", 0)
    n_new = sum(1 for row in dataset
                if row["evidence_rowid"] > last_seq)
    calibrations = store_mod.list_calibrations(db_path)
    conn = _connect(db_path)
    try:
        n_decisions = conn.execute(
            "SELECT COUNT(*) AS n FROM decisions").fetchone()["n"]
        n_decisions_candidate = conn.execute(
            "SELECT COUNT(*) AS n FROM decisions WHERE kind='candidate'"
            ).fetchone()["n"]
        n_decisions_bucket = conn.execute(
            "SELECT COUNT(*) AS n FROM decisions WHERE kind='bucket'"
            ).fetchone()["n"]
        n_outcomes = conn.execute(
            "SELECT COUNT(*) AS n FROM outcomes").fetchone()["n"]
        by_outcome = {r["outcome"]: r["n"] for r in conn.execute(
            "SELECT outcome, COUNT(*) AS n FROM outcomes "
            "GROUP BY outcome").fetchall()}
        # Outcomes the checker has judged (an evd_out_ evidence row
        # exists) vs outcomes still waiting to be checked.
        n_outcomes_checked = conn.execute(
            "SELECT COUNT(*) AS n FROM outcomes o WHERE EXISTS "
            "(SELECT 1 FROM evidence e WHERE e.evidence_id = "
            "'evd_out_' || o.outcome_id)").fetchone()["n"]
        n_outcomes_unchecked = n_outcomes - n_outcomes_checked
        by_verdict = {r["verdict"]: r["n"] for r in conn.execute(
            "SELECT verdict, COUNT(*) AS n FROM evidence "
            "WHERE kind='outcome' AND status='checked' "
            "GROUP BY verdict").fetchall()}
        by_source = {r["source_id"]: r["n"] for r in conn.execute(
            "SELECT source_id, COUNT(*) AS n FROM evidence "
            "WHERE kind='outcome' AND status='checked' "
            "GROUP BY source_id").fetchall()}
        n_router_provenance_excluded = conn.execute(
            "SELECT COUNT(*) AS n FROM evidence WHERE kind='outcome' "
            "AND provenance='router'").fetchone()["n"]
    finally:
        conn.close()
    gate_met = n_new >= MIN_CHECKED_OUTCOMES
    ever_calibrated = len(calibrations) > 0
    return {
        "module": MODULE_VERSION,
        "db": str(db_path),
        "calibration_status": ("CALIBRATED" if ever_calibrated
                               else "UNCALIBRATED"),
        "calibrated": bool(ever_calibrated),
        "last_calibration_id": state.get("last_calibration_id"),
        "formula_version": state.get("formula_version"),
        "live_weights": state.get("balanced_weights"),
        "live_thresholds": state.get("thresholds"),
        "decisions": n_decisions,
        "decisions_candidate": n_decisions_candidate,
        "decisions_bucket": n_decisions_bucket,
        "outcomes_recorded": n_outcomes,
        "outcomes_by_value": by_outcome,
        "outcomes_checked": n_outcomes_checked,
        "outcomes_unchecked": n_outcomes_unchecked,
        "checked_calibratable": len(dataset),
        "checked_since_last_calibration": n_new,
        "checked_by_verdict": by_verdict,
        "checked_by_source": by_source,
        "router_provenance_excluded": n_router_provenance_excluded,
        "gate_minimum": MIN_CHECKED_OUTCOMES,
        "gate_met": gate_met,
        "remaining_to_gate": max(0, MIN_CHECKED_OUTCOMES - n_new),
    }


def collect_run(db_path, cascade_result, ranked, *,
                profile="balanced", actor_id=ACTOR_ID):
    """Record one completed cascade run and check its outcomes.

    ``cascade_result`` is the dict returned by
    ``cascade.run_cascade``; ``ranked`` is the ranked list from
    ``cascade._rank_candidates``. Recording goes through the bridge
    (real re-score, checker provenance, authorization refused);
    checking goes through the real checker. Returns
    ``{"recorded": <bridge summary>, "check": <checker summary>,
    "gate": <gate_status>}``. Applies nothing.
    """
    ensure_db(db_path)
    recorded = bridge_mod.record_cascade_result(
        db_path, cascade_result, ranked, profile=profile,
        actor_id=actor_id)
    check = checker_mod.check_new(db_path)
    return {"recorded": recorded, "check": check,
            "gate": gate_status(db_path)}


def collect_from_ledger(db_path, ledger_path, *, actor_id=ACTOR_ID):
    """Replay every completed run in a stored cascade ledger file
    into the calibration store, then check all newly recorded
    outcomes. Idempotent: replaying the same file twice changes
    nothing. Returns ``{"replay": <bridge summary>,
    "check": <checker summary>, "gate": <gate_status>}``.
    """
    ensure_db(db_path)
    replay = bridge_mod.replay_ledger_file(
        db_path, ledger_path, actor_id=actor_id)
    check = checker_mod.check_new(db_path)
    return {"replay": replay, "check": check,
            "gate": gate_status(db_path)}


def verify_store(db_path):
    """Recompute every record hash and run PRAGMA quick_check.
    Thin wrapper over ``store.verify_store``."""
    ensure_db(db_path)
    return store_mod.verify_store(db_path)


def verify_runs(db_path, ledger_path, *, actor_id=ACTOR_ID):
    """Replay a stored ledger and verify its runs in the store.

    For every completed run the replay records, each candidate's
    decision row and outcome row must exist in the store with the
    recorded outcome value; refused runs must have recorded nothing.
    Also verifies the ledger hash chain and the store hashes. A
    replay is idempotent, so verifying an already-collected ledger
    changes nothing. Returns a summary dict with ``verified`` True
    only when the chain, every run, and the store all check out.
    """
    ensure_db(db_path)
    led = ledger_mod.Ledger(str(ledger_path))
    chain = led.verify()
    replay = bridge_mod.replay_ledger_file(
        db_path, ledger_path, actor_id=actor_id)
    store_check = store_mod.verify_store(db_path)
    conn = _connect(db_path)
    try:
        runs = []
        for result in replay["recorded"]:
            cascade_id = result["decision_id"]
            prefix = "cascade:%s:" % cascade_id
            decisions = {r["decision_id"]: dict(r) for r in conn.execute(
                "SELECT * FROM decisions WHERE decision_id LIKE ?",
                (prefix + "%",)).fetchall()}
            outcomes = {}
            for row in conn.execute(
                    "SELECT * FROM outcomes WHERE decision_id IN "
                    "(SELECT decision_id FROM decisions WHERE "
                    "decision_id LIKE ?)", (prefix + "%",)).fetchall():
                outcomes.setdefault(row["decision_id"], []).append(
                    dict(row))
            checks = []
            for rec in result["recorded"]:
                dec = decisions.get(rec["decision_id"])
                outs = outcomes.get(rec["decision_id"], [])
                checks.append({
                    "candidate": rec["candidate"],
                    "decision_id": rec["decision_id"],
                    "decision_found": dec is not None,
                    "outcome_found": len(outs) == 1,
                    "outcome_matches": bool(
                        outs and outs[0]["outcome"] == rec["outcome"]),
                    "outcome": outs[0]["outcome"] if outs else None,
                })
            runs.append({
                "decision_id": cascade_id,
                "status": result["status"],
                "winning_candidate": result.get("winning_candidate"),
                "checks": checks,
                "verified": bool(checks) and all(
                    c["decision_found"] and c["outcome_found"]
                    and c["outcome_matches"] for c in checks),
            })
        refused_clean = True
        for refused in replay["refused"]:
            cascade_id = refused["decision_id"]
            leftover = conn.execute(
                "SELECT COUNT(*) AS n FROM decisions WHERE "
                "decision_id LIKE ?", ("cascade:%s:%%" % cascade_id,)
                ).fetchone()["n"]
            if leftover:
                refused_clean = False
            runs.append({"decision_id": cascade_id,
                         "status": "refused",
                         "reason": refused["reason"],
                         "recorded_nothing": leftover == 0,
                         "verified": leftover == 0})
    finally:
        conn.close()
    verified = (chain.get("valid") is True
                and store_check.get("hashes_ok") is True
                and store_check.get("quick_check") == "ok"
                and all(r["verified"] for r in runs))
    return {
        "ledger": str(ledger_path),
        "ledger_chain": chain,
        "replay": replay,
        "runs": runs,
        "store": store_check,
        "gate": gate_status(db_path),
        "verified": verified,
    }


def report(db_path):
    """Human-readable status report lines for the calibration loop's
    outcome collection. Never claims the router is calibrated."""
    status = gate_status(db_path)
    lines = [
        "Outcome collection — router calibration loop",
        "DB: %s" % status["db"],
        "Router status: %s" % status["calibration_status"],
        "Formula: %s" % status["formula_version"],
        "Decisions recorded: %d (%d candidate, %d bucket)"
        % (status["decisions"], status["decisions_candidate"],
           status["decisions_bucket"]),
        "Outcomes recorded: %d (checked %d, unchecked %d)"
        % (status["outcomes_recorded"], status["outcomes_checked"],
           status["outcomes_unchecked"]),
        "Outcomes by value: %s"
        % json.dumps(status["outcomes_by_value"], sort_keys=True),
        "Checked outcomes (calibratable): %d"
        % status["checked_calibratable"],
        "Checked since last calibration: %d"
        % status["checked_since_last_calibration"],
        "Checked by verdict: %s"
        % json.dumps(status["checked_by_verdict"], sort_keys=True),
        "Checked by source: %s"
        % json.dumps(status["checked_by_source"], sort_keys=True),
        "Router-provenance outcomes excluded from calibration: %d"
        % status["router_provenance_excluded"],
        "Gate: %d / %d checked outcomes"
        % (status["checked_since_last_calibration"],
           status["gate_minimum"]),
    ]
    if status["gate_met"]:
        lines.append(
            "Gate MET: %d newly checked outcomes — the calibrator may "
            "now run (this harness applies nothing; calibration still "
            "needs the calibrator's other gates and a human-visible "
            "review or auto-apply result)."
            % status["checked_since_last_calibration"])
    else:
        lines.append(
            "Gate NOT met: %d more checked outcome(s) needed before "
            "the first calibration can run."
            % status["remaining_to_gate"])
    if not status["calibrated"]:
        lines.append(
            "Weights unchanged (v1.0): this harness never moves a "
            "weight or a threshold.")
    return lines


def _print(record):
    print(json.dumps(record, indent=2, sort_keys=True, default=str))


def main(argv=None):
    """CLI: collect / check / status / verify / report."""
    parser = argparse.ArgumentParser(
        prog="outcome_collection",
        description="Collect real routing outcomes into the "
                    "calibration loop and report the 30-outcome gate. "
                    "Records and checks only; never calibrates.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("collect", help="replay a cascade ledger file "
                       "into the calibration store and check outcomes")
    p.add_argument("--ledger", required=True)
    p.add_argument("--db", default=DEFAULT_DB)

    p = sub.add_parser("check", help="judge newly recorded outcomes "
                       "with the real checker (no new recording)")
    p.add_argument("--db", default=DEFAULT_DB)

    p = sub.add_parser("status", help="checked-outcome counts vs the "
                       "30-outcome gate")
    p.add_argument("--db", default=DEFAULT_DB)

    p = sub.add_parser("verify", help="verify stored runs in a ledger "
                       "against the calibration store")
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--ledger", required=True)

    p = sub.add_parser("report", help="human-readable status report")
    p.add_argument("--db", default=DEFAULT_DB)

    args = parser.parse_args(argv)
    if args.command == "collect":
        result = collect_from_ledger(args.db, args.ledger)
        _print(result)
        replay = result["replay"]
        return 1 if (replay["refused"] or replay["errors"]) else 0
    if args.command == "check":
        _print(checker_mod.check_new(args.db))
        return 0
    if args.command == "status":
        _print(gate_status(args.db))
        return 0
    if args.command == "verify":
        result = verify_runs(args.db, args.ledger)
        _print(result)
        return 0 if result["verified"] else 1
    if args.command == "report":
        for line in report(args.db):
            print(line)
        return 0
    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    sys.exit(main())
