#!/usr/bin/env python3
"""CLI for router-cascade (piece A).

Run from the router-cascade/ directory::

    python3 -m router_cascade.cli route-atom --text "sqlite schema query"
    python3 -m router_cascade.cli health-show
    python3 -m router_cascade.cli verify-log
    python3 -m router_cascade.cli demo
    python3 -m router_cascade.cli record --ledger state/cascade_log.jsonl \
        --db ../handoff-core/state/continuity.db

Paths default under ``router-cascade/state/`` (created on demand).
Stdlib only. Nothing here pushes, executes, or authorizes anything:
``demo`` runs three toy in-process handlers; ``route-atom`` only
scores text.
"""

import argparse
import json
import sys
from pathlib import Path

CASCADE_DIR = Path(__file__).resolve().parent.parent
APEX_DIR = CASCADE_DIR.parent
if str(APEX_DIR) not in sys.path:
    sys.path.insert(0, str(APEX_DIR))
if str(CASCADE_DIR) not in sys.path:
    sys.path.insert(0, str(CASCADE_DIR))
if str(APEX_DIR / "xovei-router") not in sys.path:
    sys.path.insert(0, str(APEX_DIR / "xovei-router"))

from router_cascade import bucketing as bucketing_mod  # noqa: E402
from router_cascade import calibration_bridge as bridge_mod  # noqa: E402
from router_cascade import cascade as cascade_mod  # noqa: E402
from router_cascade import health as health_mod  # noqa: E402
from router_cascade import ledger as ledger_mod  # noqa: E402
from router_cascade import verifiers as verifiers_mod  # noqa: E402
import xovei_scoring as _xs  # noqa: E402

STATE_DIR = CASCADE_DIR / "state"
DEFAULT_BUCKET_DB = str(STATE_DIR / "buckets.db")
DEFAULT_HEALTH_DB = str(STATE_DIR / "health.db")
DEFAULT_LEDGER = str(STATE_DIR / "cascade_log.jsonl")
# The shared local continuity DB (calibration store lives in the same
# SQLite file as the Handoff Core ledger). Overridable with --db.
DEFAULT_CALIBRATION_DB = str(APEX_DIR / "handoff-core" / "state"
                             / "continuity.db")


def _print(record):
    print(json.dumps(record, indent=2, sort_keys=True, default=str))


def cmd_route_atom(args):
    inserted, skipped = bucketing_mod.seed_exemplars(args.db)
    record = bucketing_mod.route_atom(args.text, args.db, args.profile)
    if args.ledger:
        ledger = ledger_mod.Ledger(args.ledger)
        ledger.append("bucket.routed", record.get("bucket", "?"), payload={
            "text_preview": record["text_preview"],
            "bucket": record["bucket"], "decision": record["decision"],
            "score": record["score"],
            "bucketing_path": record["bucketing_path"],
            "bucketing": record["bucketing"],
        }, idempotency_key="bucket-routed:%s:%s" % (
            record["bucketing_path"], hash(record["text_preview"]) & 0xFFFFFFFF))
    print("seeded %d exemplars (%d already present)" % (inserted, skipped))
    _print(record)
    return 0


def cmd_health_show(args):
    rows = health_mod.all_health(args.db)
    if not rows:
        print("no health rows yet (no candidate has been called)")
        return 0
    for row in rows:
        print("%-24s state=%-9s last_ok=%s failures=%d calls=%d failed=%d"
              % (row["candidate"], row["circuit_state"],
                 row["last_ok_at_ms"], row["consecutive_failures"],
                 row["total_calls"], row["total_failures"]))
    return 0


def cmd_health_record(args):
    if args.outcome == "ok":
        health_mod.record_success(args.db, args.candidate)
    else:
        health_mod.record_failure(args.db, args.candidate)
    print("recorded %s for %s" % (args.outcome, args.candidate))
    return cmd_health_show(args)


def cmd_verify_log(args):
    ledger = ledger_mod.Ledger(args.ledger)
    result = ledger.verify()
    _print(result)
    return 0 if result["valid"] else 1


def cmd_record(args):
    """Replay a cascade ledger file into a calibration DB.

    Every completed run in the ledger is recorded via the bridge
    (idempotent — replaying twice changes nothing). Runs whose result
    carries a non-None authorization are refused, never recorded.
    The calibration DB is initialised first (schema + state seed) so
    a fresh file works; the cascade ledger itself is only read.
    """
    from calibration import store as store_mod
    store_mod.initialize(args.db)
    summary = bridge_mod.replay_ledger_file(args.db, args.ledger)
    _print(summary)
    if summary["refused"] or summary["errors"]:
        return 1
    return 0


def cmd_demo(args):
    """Three toy handlers: cheap+wrong, mid+wrong, strong+right."""
    ledger = ledger_mod.Ledger(args.ledger)
    bucketing_mod.seed_exemplars(args.db)

    def cheap(task):
        return {"answer": "rough guess", "confidence": 0.4}

    def mid(task):
        return {"answer": "better guess", "confidence": 0.6}

    def strong(task):
        return {"answer": "checked answer", "confidence": 0.95}

    def cand(name, cost, handler, match=0.9):
        return cascade_mod.CascadeCandidate(
            name=name,
            route_candidate=_xs.RouteCandidate(
                name=name, capability_match=match, performance=0.8,
                risk=0.1, health=0.9, availability=0.9, track_record=0.7,
                available=True, policy_allowed=True,
                dependencies_ready=True),
            handler=handler, cost=cost)

    candidates = [cand("cheap", 0.2, cheap),
                  cand("mid", 0.5, mid),
                  cand("strong", 1.0, strong)]
    result = cascade_mod.run_cascade(
        {"question": "demo task"}, candidates,
        [verifiers_mod.nonempty_verifier(),
         verifiers_mod.schema_verifier(["answer", "confidence"]),
         verifiers_mod.confidence_verifier(0.7)],
        health_db=args.health_db, ledger=ledger)
    _print(result)
    print("ledger chain: %s" % ledger.verify())
    return 0 if result["status"] == "accepted" else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog="router-cascade")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("route-atom", help="BM25+keyword bucket routing")
    p.add_argument("--text", required=True)
    p.add_argument("--db", default=DEFAULT_BUCKET_DB)
    p.add_argument("--profile", default="balanced")
    p.add_argument("--ledger", default=None)
    p.set_defaults(func=cmd_route_atom)

    p = sub.add_parser("health-show", help="show the health table")
    p.add_argument("--db", default=DEFAULT_HEALTH_DB)
    p.set_defaults(func=cmd_health_show)

    p = sub.add_parser("health-record", help="record an ok/fail outcome")
    p.add_argument("candidate")
    p.add_argument("outcome", choices=["ok", "fail"])
    p.add_argument("--db", default=DEFAULT_HEALTH_DB)
    p.set_defaults(func=cmd_health_record)

    p = sub.add_parser("verify-log", help="verify the ledger hash chain")
    p.add_argument("--ledger", default=DEFAULT_LEDGER)
    p.set_defaults(func=cmd_verify_log)

    p = sub.add_parser("record", help="replay a cascade ledger file "
                       "into a calibration DB (idempotent)")
    p.add_argument("--ledger", default=DEFAULT_LEDGER)
    p.add_argument("--db", default=DEFAULT_CALIBRATION_DB)
    p.set_defaults(func=cmd_record)

    p = sub.add_parser("demo", help="run a toy 3-stage cascade")
    p.add_argument("--db", default=DEFAULT_BUCKET_DB)
    p.add_argument("--health-db", default=DEFAULT_HEALTH_DB)
    p.add_argument("--ledger", default=DEFAULT_LEDGER)
    p.set_defaults(func=cmd_demo)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
