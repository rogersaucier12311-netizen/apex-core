#!/usr/bin/env python3
"""CLI for the calibration loop.

Usage (from the apex-core repo root)::

    python3 -m calibration.cli init
    python3 -m calibration.cli route --candidates cands.json
    python3 -m calibration.cli route-atom --text "sqlite schema query"
    python3 -m calibration.cli record-outcome --decision-id dec_... \\
        --outcome success
    python3 -m calibration.cli check
    python3 -m calibration.cli calibrate
    python3 -m calibration.cli report
    python3 -m calibration.cli status

Scheduling (see README.md): daily on the Lenovo via Task Scheduler /
cron, or Termux job scheduler on the phone, or on demand. The run
itself is idempotent — re-running with no new outcomes changes
nothing. The ``check`` and ``calibrate`` commands write a heartbeat
row (job ``calibration-loop``, expected daily) so a missed run is
visible to ``heartbeat-check``.
"""

import argparse
import json
import random
import sys
from pathlib import Path

CAL_DIR = Path(__file__).resolve().parent
APEX_DIR = CAL_DIR.parent
if str(APEX_DIR) not in sys.path:
    sys.path.insert(0, str(APEX_DIR))
if str(CAL_DIR.parent / "xovei-router") not in sys.path:
    sys.path.insert(0, str(CAL_DIR.parent / "xovei-router"))

from calibration import calibrator as calibrator_mod  # noqa: E402
from calibration import checker as checker_mod  # noqa: E402
from calibration import component_calibrator as comp_cal  # noqa: E402
from calibration import components as components_mod  # noqa: E402
from calibration import counterfactual as cf_mod  # noqa: E402
from calibration import ledger as ledger_mod  # noqa: E402
from calibration import report as report_mod  # noqa: E402
from calibration import sentinel as sentinel_mod  # noqa: E402
from calibration import store as store_mod  # noqa: E402
from calibration.util import sha256_bytes  # noqa: E402

DEFAULT_DB = "state/continuity.db"
HEARTBEAT_JOB = "calibration-loop"
HEARTBEAT_INTERVAL_S = 86400  # daily
HEARTBEAT_GRACE_S = 21600  # 6 hours


def _add_db(parser):
    parser.add_argument("--db", default=DEFAULT_DB,
                        help="path to the shared SQLite database")


def _add_component(parser):
    """--component for the commands that accept it. Default
    "router" preserves existing behaviour exactly; any other value
    routes to the per-component engine."""
    parser.add_argument(
        "--component", default="router",
        choices=list(components_mod.COMPONENTS),
        help="which component this command acts on (default: router)")


def _load_scorer():
    import xovei_scoring
    return xovei_scoring


def _heartbeat(db_path, row_count=None, error=None, success=True):
    store_mod.record_heartbeat(
        db_path, HEARTBEAT_JOB, HEARTBEAT_INTERVAL_S, HEARTBEAT_GRACE_S,
        row_count=row_count, error=error, success=success)


def _component_heartbeat(db_path, component_id, row_count=None,
                         error=None, success=True):
    comp_cal.record_component_heartbeat(
        db_path, component_id, row_count=row_count, error=error,
        success=success)


def cmd_init(args):
    store_mod.initialize(args.db)
    print("initialized %s" % args.db)
    print("release: weights/1 (XOVEI Router Score v1.0, uncalibrated)")
    return 0


def cmd_route(args):
    xs = _load_scorer()
    with open(args.candidates, encoding="utf-8") as fh:
        raw = json.load(fh)
    candidates = [xs.RouteCandidate(**entry) for entry in raw]
    record = xs.route(candidates, args.profile)
    ranking = record.get("ranking") or []
    names = [r["candidate"] for r in ranking]
    # Full per-candidate records (factors included) for replay.
    scored = [xs.score(c, args.profile) for c in candidates]
    candidates_json = [{
        "candidate": rec["candidate"],
        "factors": rec.get("factors") or {},
        "score": rec.get("score"),
        "decision": rec.get("decision"),
    } for rec in scored]
    all_scores = [{
        "candidate": rec["candidate"], "score": rec.get("score"),
        "decision": rec.get("decision"),
    } for rec in scored]
    propensity = 1.0
    exploration = False
    if args.explore and names:
        rng = random.Random(args.seed) if args.seed is not None \
            else random.Random()
        if args.explore == "epsilon":
            action, propensity = cf_mod.choose_exploratory(
                names, epsilon=args.epsilon, rng=rng)
            exploration = action != names[0]
        elif args.explore == "thompson":
            dataset = calibrator_mod.build_checked_dataset(args.db)
            posteriors = cf_mod.posteriors_from_checked([
                {"candidate": r["candidate_or_bucket"],
                 "verdict": r["verdict"]}
                for r in dataset if r["kind"] == "candidate"])
            action, _samples = cf_mod.thompson_choice(
                names, posteriors, rng)
            exploration = action != names[0]
            # Monte Carlo estimate of the Thompson propensity:
            # the fraction of posterior draws in which this action
            # wins (200 draws; recorded as an estimate, not exact).
            wins = 0
            trials = 200
            for _ in range(trials):
                pick, _ = cf_mod.thompson_choice(names, posteriors, rng)
                if pick == action:
                    wins += 1
            propensity = wins / trials
        if exploration:
            # Record the explored candidate's own decision record,
            # not the top candidate's.
            for rec in scored:
                if rec["candidate"] == action:
                    record = dict(rec)
                    record["ranking"] = ranking
                    break
    state = store_mod.get_state(args.db)
    row = store_mod.record_decision(
        args.db, record, "candidate",
        subject_id=record.get("candidate") or "none",
        propensity=propensity, policy_version=xs.FORMULA_VERSION,
        all_candidate_scores=all_scores, candidates=candidates_json,
        exploration=exploration, stage=args.stage,
        release_id=state.get("release_id"))
    print(json.dumps(record, indent=2, sort_keys=True))
    print("recorded decision %s (propensity %.3f, exploration %s, "
          "stage %s)" % (row["decision_id"], propensity, exploration,
                         args.stage))
    return 0


def cmd_route_atom(args):
    xs = _load_scorer()
    record = xs.route_atom(args.text, args.profile)
    subject_id = "atom:" + sha256_bytes(
        args.text.encode())[:16]
    state = store_mod.get_state(args.db)
    row = store_mod.record_decision(
        args.db, record, "bucket", subject_id=subject_id,
        propensity=1.0, policy_version=xs.FORMULA_VERSION,
        all_candidate_scores=record.get("ranking"),
        stage=args.stage, release_id=state.get("release_id"))
    print(json.dumps(record, indent=2, sort_keys=True))
    print("recorded decision %s (stage %s)"
          % (row["decision_id"], args.stage))
    return 0


def cmd_record_outcome(args):
    detail = json.loads(args.detail) if args.detail else {}
    row = store_mod.record_outcome(
        args.db, args.decision_id, args.outcome, detail=detail,
        source=args.source, actor_id=args.actor_id,
        idempotency_key=args.idempotency_key,
        provenance=args.provenance,
        supersedes_outcome_id=args.supersedes)
    print("outcome %s recorded for %s: %s"
          % (row["outcome_id"], args.decision_id, args.outcome))
    return 0


def cmd_record_evidence(args):
    if args.file:
        ingested = 0
        dead = 0
        with open(args.file, encoding="utf-8") as fh:
            for line_no, line in enumerate(fh, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                    for key in ("source_id", "subject_type",
                                "subject_id", "kind", "payload"):
                        if key not in item:
                            raise ValueError(
                                "line %d missing key %s"
                                % (line_no, key))
                    store_mod.record_evidence(
                        args.db, item["source_id"],
                        item["subject_type"], item["subject_id"],
                        item["kind"], item["payload"],
                        actor_id=item.get("actor_id", "system"),
                        provenance=item.get("provenance", "human"))
                    ingested += 1
                except Exception as exc:  # noqa: BLE001 - quarantine it
                    store_mod.dead_letter_add(
                        args.db, None, {"line": line_no, "raw": line},
                        str(exc))
                    dead += 1
        print("ingested %d evidence items, %d to the dead-letter "
              "queue" % (ingested, dead))
        return 0
    payload = json.loads(args.payload) if args.payload else {}
    row = store_mod.record_evidence(
        args.db, args.source, args.subject_type, args.subject_id,
        args.kind, payload, actor_id=args.actor_id,
        provenance=args.provenance)
    print("evidence %s recorded (%s)" % (row["evidence_id"], args.source))
    return 0


def cmd_check(args):
    if args.component != "router":
        summary = checker_mod.check_new(
            args.db, component=args.component)
        total = summary["outcomes_checked"] + summary["evidence_checked"]
        _component_heartbeat(args.db, args.component, row_count=total)
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    summary = checker_mod.check_new(args.db)
    total = summary["outcomes_checked"] + summary["evidence_checked"]
    _heartbeat(args.db, row_count=total)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


def cmd_calibrate(args):
    if args.component != "router":
        result = comp_cal.calibrate_component(
            args.db, args.component, dry_run=args.dry_run)
        if not args.dry_run:
            _component_heartbeat(args.db, args.component)
        print(json.dumps(result, indent=2, sort_keys=True, default=str))
        return 0
    result = calibrator_mod.calibrate(args.db, dry_run=args.dry_run)
    if not args.dry_run:
        _heartbeat(args.db)
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0


def cmd_apply_review(args):
    # A component-scoped proposal goes to the component engine.
    conn = store_mod.connect(args.db)
    try:
        row = conn.execute(
            "SELECT scope FROM review_proposals WHERE proposal_id=?",
            (args.proposal_id,)).fetchone()
    finally:
        conn.close()
    if row is not None and row["scope"].startswith("calibration:") \
            and row["scope"] != "calibration":
        result = comp_cal.apply_component_review(
            args.db, args.proposal_id, args.approval_id,
            args.actor_id)
        if isinstance(result, dict) and result.get("status") \
                == "acknowledged":
            print("acknowledged monitoring proposal %s for %s"
                  % (args.proposal_id, result["component_id"]))
        else:
            print("applied proposal %s as component calibration %s "
                  "(release %s)"
                  % (args.proposal_id, result["calibration_id"],
                     result["release_id"]))
        return 0
    row = calibrator_mod.apply_review(
        args.db, args.proposal_id, args.approval_id, args.actor_id)
    print("applied proposal %s as calibration %s (release %s)"
          % (args.proposal_id, row["calibration_id"],
             row["release_id"]))
    return 0


def cmd_issue_approval(args):
    core_dir = APEX_DIR / "handoff-core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from agios.approvals import issue_approval
    parameters = json.loads(args.parameters)
    result = issue_approval(args.db, args.actor_id, args.action_type,
                            args.scope, parameters,
                            ttl_seconds=args.ttl)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def cmd_rollback(args):
    if args.component != "router":
        result = comp_cal.rollback_component(
            args.db, args.component,
            calibration_id=args.calibration_id,
            approval_id=args.approval_id, actor_id=args.actor_id,
            dry_run=args.dry_run)
        if args.dry_run:
            print("rollback plan (approve exactly this):")
            print(json.dumps(result["plan"], indent=2, sort_keys=True))
            print("issue the approval with:")
            print("  python3 -m calibration.cli issue-approval "
                  "--actor-id %s --action-type calibration.rollback "
                  "--scope calibration:%s --parameters '<plan JSON>'"
                  % (args.actor_id, args.component))
        else:
            print("rolled back %s to calibration %s; new component "
                  "calibration %s (release %s)"
                  % (args.component,
                     result["reverts_calibration_id"],
                     result["calibration_id"], result["release_id"]))
        return 0
    result = calibrator_mod.rollback(
        args.db, calibration_id=args.calibration_id,
        approval_id=args.approval_id, actor_id=args.actor_id,
        dry_run=args.dry_run)
    if args.dry_run:
        print("rollback plan (approve exactly this):")
        print(json.dumps(result["plan"], indent=2, sort_keys=True))
        print("issue the approval with:")
        print("  python3 -m calibration.cli issue-approval "
              "--actor-id %s --action-type calibration.rollback "
              "--scope calibration --parameters '<plan JSON>'"
              % args.actor_id)
    else:
        print("rolled back to calibration %s; new calibration %s "
              "(release %s)"
              % (result["reverts_calibration_id"],
                 result["calibration_id"], result["release_id"]))
    return 0


def cmd_report(args):
    if args.json:
        rep = report_mod.collect_report(
            args.db, component=args.component,
            all_components=args.all_components)
        print(json.dumps(rep, indent=2, sort_keys=True, default=str))
    else:
        print(report_mod.print_report(
            args.db, component=args.component,
            all_components=args.all_components))
    return 0


def cmd_status(args):
    if args.component != "router":
        status = comp_cal.component_status(args.db, args.component)
        print(json.dumps(status, indent=2, sort_keys=True, default=str))
        return 0
    state = store_mod.get_state(args.db)
    chain = ledger_mod.verify_chain(args.db)
    store_check = store_mod.verify_store(args.db)
    print("release: %s" % state.get("release_id"))
    print("weights: %s" % json.dumps(state["balanced_weights"],
                                     sort_keys=True))
    print("thresholds: %s" % json.dumps(state["thresholds"],
                                        sort_keys=True))
    print("cumulative drift: %.3f / budget %.2f"
          % (state.get("cumulative_drift", 0.0),
             state.get("drift_budget", 0.0)))
    print("killed: %s (%s)" % (state.get("killed"),
                               state.get("kill_reason")))
    print("frozen: %s (%s)" % (state.get("frozen"),
                               state.get("freeze_reason")))
    print("ledger chain valid: %s (%d events, head %s)"
          % (chain.get("valid"), chain.get("events"),
             str(chain.get("head"))[:16]))
    print("store hashes ok: %s; quick_check: %s; mismatches: %d"
          % (store_check["hashes_ok"], store_check["quick_check"],
             len(store_check["mismatches"])))
    print("open proposals: %d"
          % len(store_mod.list_proposals(args.db, status="open")))
    print("dead-letter open: %d"
          % len(store_mod.list_dead_letter(args.db, status="open")))
    for heartbeat in store_mod.heartbeat_status(args.db):
        print("heartbeat %-18s overdue=%s age=%ss"
              % (heartbeat["job"], heartbeat["overdue"],
                 ("%.0f" % heartbeat["age_s"])
                 if heartbeat["age_s"] is not None else "never"))
    runs = store_mod.list_sentinel_runs(args.db, limit=1)
    if runs:
        print("last sentinel run: %d/%d passed (golden v%s)"
              % (runs[0]["passed"], runs[0]["cases_n"],
                 runs[0]["golden_version"]))
    return 0


def cmd_components(args):
    """Cross-component status view: one line per component."""
    statuses = comp_cal.all_components_status(args.db)
    print("%-14s %-15s %-16s %-10s %-8s %-9s %-9s %s" % (
        "component", "kind", "release", "drift", "checked",
        "killed", "frozen", "open proposals / last calibration"))
    for status in statuses:
        print("%-14s %-15s %-16s %-10s %-8d %-9s %-9s %d / %s" % (
            status["component_id"], status["kind"],
            status["release_id"],
            "%.3f/%.2f" % (status["cumulative_drift"] or 0.0,
                           status["drift_budget"] or 0.0),
            status["n_checked_since_last_calibration"],
            str(status["killed"]), str(status["frozen"]),
            status["open_proposals"],
            (status["last_calibration_id"] or "none")[:16]))
    return 0


def cmd_golden(args):
    if args.component != "router":
        if args.golden_cmd == "eval":
            state = store_mod.get_component_state(
                args.db, args.component)
            result = comp_cal.check_component_golden(
                args.db, args.component, dict(state["params"]))
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0
        if args.golden_cmd == "add":
            with open(args.file, encoding="utf-8") as fh:
                case = json.load(fh)
            result = comp_cal.add_component_golden_case(
                args.db, args.component, case, actor_id=args.actor_id)
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0
        if args.golden_cmd == "list":
            data, sha = comp_cal.load_component_golden(args.component)
            print("golden %s v%s sha256 %s (%d cases)"
                  % (args.component, data.get("version"), sha[:16],
                     len(data["cases"])))
            for case in data["cases"]:
                print("  %-28s %-12s expected=%-10s safety=%s" % (
                    case["case_id"], case["kind"],
                    case.get("expected"),
                    case.get("safety", False)))
            return 0
        return 1
    if args.golden_cmd == "eval":
        state = store_mod.get_state(args.db)
        weights = json.loads(args.weights) if args.weights \
            else state["balanced_weights"]
        thresholds = json.loads(args.thresholds) if args.thresholds \
            else state["thresholds"]
        result = sentinel_mod.check_sentinel(
            args.db, weights, thresholds)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    if args.golden_cmd == "add":
        with open(args.file, encoding="utf-8") as fh:
            case = json.load(fh)
        result = sentinel_mod.add_golden_case(
            args.db, case, actor_id=args.actor_id)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    if args.golden_cmd == "list":
        data, sha = sentinel_mod.load_golden()
        print("golden v%s sha256 %s (%d cases)"
              % (data.get("version"), sha[:16], len(data["cases"])))
        for case in data["cases"]:
            print("  %-28s %-9s %-14s safety=%s" % (
                case["case_id"], case["kind"],
                case["expected_decision"],
                case.get("safety_critical", False)))
        return 0
    return 1


def cmd_heartbeat_check(args):
    overdue = [h for h in store_mod.heartbeat_status(args.db)
               if h["overdue"]]
    if not overdue:
        print("no overdue heartbeats")
        return 0
    for heartbeat in overdue:
        print("OVERDUE: %s (last success %s)"
              % (heartbeat["job"], heartbeat["last_success_ms"]))
    return 1


def cmd_kill(args):
    if args.component != "router":
        comp_cal.kill_component(args.db, args.component, args.reason)
        print("kill switch set for %s: %s"
              % (args.component, args.reason))
        return 0
    calibrator_mod.kill(args.db, args.reason)
    print("kill switch set: %s" % args.reason)
    return 0


def cmd_unkill(args):
    if args.component != "router":
        comp_cal.unkill_component(args.db, args.component, args.reason,
                                  actor_id=args.actor_id)
        print("kill switch cleared for %s" % args.component)
        return 0
    calibrator_mod.unkill(args.db, args.reason, actor_id=args.actor_id)
    print("kill switch cleared")
    return 0


def cmd_freeze(args):
    if args.component != "router":
        comp_cal.freeze_component(args.db, args.component, args.reason)
        print("component %s frozen: %s" % (args.component, args.reason))
        return 0
    calibrator_mod.freeze(args.db, args.reason)
    print("loop frozen: %s" % args.reason)
    return 0


def cmd_unfreeze(args):
    if args.component != "router":
        comp_cal.unfreeze_component(args.db, args.component, args.reason,
                                    actor_id=args.actor_id)
        print("component %s unfrozen" % args.component)
        return 0
    calibrator_mod.unfreeze(args.db, args.reason,
                            actor_id=args.actor_id)
    print("loop unfrozen")
    return 0


def cmd_backup(args):
    result = store_mod.backup(args.db, args.dest)
    chain = ledger_mod.verify_chain(args.db)
    ledger_mod.append_linked_event(
        args.db, "backup", Path(args.dest).name, "calibration.backup",
        {"dest": str(args.dest), "bytes": result["bytes"],
         "quick_check": result["quick_check"],
         "head_hash": chain.get("head")})
    print(json.dumps(result, indent=2, sort_keys=True))
    print("head hash: %s" % chain.get("head"))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="calibration.cli",
        description="XOVEI calibration loop")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="create the schema and seed state")
    _add_db(p)
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("route", help="score candidates, record decision")
    _add_db(p)
    p.add_argument("--candidates", required=True,
                   help="JSON file: list of RouteCandidate dicts")
    p.add_argument("--profile", default="balanced")
    p.add_argument("--explore", choices=["epsilon", "thompson"])
    p.add_argument("--epsilon", type=float, default=0.05)
    p.add_argument("--seed", type=int)
    p.add_argument("--stage", default="live",
                   choices=["live", "shadow", "canary"])
    p.set_defaults(func=cmd_route)

    p = sub.add_parser("route-atom", help="route one atom text")
    _add_db(p)
    p.add_argument("--text", required=True)
    p.add_argument("--profile", default="balanced")
    p.add_argument("--stage", default="live",
                   choices=["live", "shadow", "canary"])
    p.set_defaults(func=cmd_route_atom)

    p = sub.add_parser("record-outcome", help="record an outcome")
    _add_db(p)
    p.add_argument("--decision-id", required=True)
    p.add_argument("--outcome", required=True)
    p.add_argument("--detail", default="{}")
    p.add_argument("--source", default="routing_outcome")
    p.add_argument("--actor-id", default="system")
    p.add_argument("--provenance", default="human",
                   choices=["human", "checker", "system", "router"])
    p.add_argument("--idempotency-key")
    p.add_argument("--supersedes")
    p.set_defaults(func=cmd_record_outcome)

    p = sub.add_parser("record-evidence", help="record evidence")
    _add_db(p)
    p.add_argument("--source")
    p.add_argument("--subject-type")
    p.add_argument("--subject-id")
    p.add_argument("--kind")
    p.add_argument("--payload", default="{}")
    p.add_argument("--actor-id", default="system")
    p.add_argument("--provenance", default="human",
                   choices=["human", "checker", "system", "router"])
    p.add_argument("--file", help="JSONL file to ingest")
    p.set_defaults(func=cmd_record_evidence)

    p = sub.add_parser("check", help="judge new outcomes/evidence")
    _add_db(p)
    _add_component(p)
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("calibrate", help="run one calibration pass")
    _add_db(p)
    _add_component(p)
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_calibrate)

    p = sub.add_parser("apply-review", help="apply an approved proposal")
    _add_db(p)
    p.add_argument("--proposal-id", required=True)
    p.add_argument("--approval-id", required=True)
    p.add_argument("--actor-id", required=True)
    p.set_defaults(func=cmd_apply_review)

    p = sub.add_parser("issue-approval",
                       help="issue a Handoff Core approval")
    _add_db(p)
    p.add_argument("--actor-id", required=True)
    p.add_argument("--action-type", required=True)
    p.add_argument("--scope", required=True)
    p.add_argument("--parameters", required=True)
    p.add_argument("--ttl", type=int, default=900)
    p.set_defaults(func=cmd_issue_approval)

    p = sub.add_parser("rollback", help="restore previous weights")
    _add_db(p)
    _add_component(p)
    p.add_argument("--calibration-id")
    p.add_argument("--approval-id")
    p.add_argument("--actor-id", default="human")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_rollback)

    p = sub.add_parser("report", help="print the research report")
    _add_db(p)
    _add_component(p)
    p.add_argument("--json", action="store_true")
    p.add_argument("--all-components", action="store_true",
                   help="render the cross-component overview")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("status", help="loop health at a glance")
    _add_db(p)
    _add_component(p)
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("components",
                       help="cross-component status view")
    _add_db(p)
    p.set_defaults(func=cmd_components)

    p = sub.add_parser("golden", help="golden-set commands")
    _add_db(p)
    _add_component(p)
    p.add_argument("golden_cmd", choices=["eval", "add", "list"])
    p.add_argument("--weights", help="JSON weights to evaluate")
    p.add_argument("--thresholds", help="JSON thresholds to evaluate")
    p.add_argument("--file", help="JSON file with one golden case")
    p.add_argument("--actor-id", default="human")
    p.set_defaults(func=cmd_golden)

    p = sub.add_parser("heartbeat-check",
                       help="list overdue scheduled jobs")
    _add_db(p)
    p.set_defaults(func=cmd_heartbeat_check)

    p = sub.add_parser("kill", help="set the kill switch")
    _add_db(p)
    _add_component(p)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_kill)

    p = sub.add_parser("unkill", help="clear the kill switch")
    _add_db(p)
    _add_component(p)
    p.add_argument("--reason", required=True)
    p.add_argument("--actor-id", default="human")
    p.set_defaults(func=cmd_unkill)

    p = sub.add_parser("freeze", help="freeze auto-updates")
    _add_db(p)
    _add_component(p)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_freeze)

    p = sub.add_parser("unfreeze", help="unfreeze auto-updates")
    _add_db(p)
    _add_component(p)
    p.add_argument("--reason", required=True)
    p.add_argument("--actor-id", default="human")
    p.set_defaults(func=cmd_unfreeze)

    p = sub.add_parser("backup", help="online backup + quick_check")
    _add_db(p)
    p.add_argument("--dest", required=True)
    p.set_defaults(func=cmd_backup)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
