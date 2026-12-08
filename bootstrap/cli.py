#!/usr/bin/env python3
"""CLI for the AGIOS self-orienting continuity bootstrap.

    python3 bootstrap/cli.py orient --store <path> [--tasks <json>] \
        [--checkpoints <json>] [--calibration-db <path>] [--out <path>]
    python3 bootstrap/cli.py review --store <path> [same options]
    python3 bootstrap/cli.py approve --store <path> --proposal <id> \
        --actor <name> --rationale <text>
    python3 bootstrap/cli.py run --store <path> --proposal <id>
    python3 bootstrap/cli.py status --store <path>

``run`` refuses without a prior human approval (exit code 2, and the
refusal is printed, not executed). Loop state lives in
``bootstrap_state.json`` beside the store; execution outcomes are
appended to ``bootstrap_runs.jsonl`` beside the store. Neither file
is the store's hash-chained ledger — see bootstrap.py's module
docstring for the seam.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def _load_core():
    spec = importlib.util.spec_from_file_location(
        "_bootstrap_core_cli", _HERE / "bootstrap.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_bootstrap_core_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


core = _load_core()
BootstrapError = core.BootstrapError
ApprovalRequiredError = core.ApprovalRequiredError


def _print_json(data) -> None:
    print(json.dumps(data, indent=2, sort_keys=False))


def _orient_args(parser) -> None:
    parser.add_argument("--store", required=True,
                        help="one-store .db file, or a directory holding"
                             " a dual-db pair / agios_store.db")
    parser.add_argument("--tasks", default=None,
                        help="optional tasks input: JSON file or list"
                             " (default: read from the store if present)")
    parser.add_argument("--checkpoints", default=None,
                        help="optional checkpoints input: JSON file"
                             " (default: read from the store / ledger)")
    parser.add_argument("--calibration-db", default=None,
                        help="optional path to a calibration DB")
    parser.add_argument("--out", default=None,
                        help="optional path to write the brief JSON to")


def _brief_from_args(args):
    return core.orient(args.store, tasks=args.tasks,
                       checkpoints=args.checkpoints,
                       calibration_db=args.calibration_db)


def cmd_orient(args) -> int:
    brief = _brief_from_args(args)
    if args.out:
        core._atomic_write_json(args.out, brief)
        print(f"brief written to {args.out}")
    _print_json(brief)
    return 0


def cmd_review(args) -> int:
    brief = _brief_from_args(args)
    loop = core.Loop(args.store)
    proposals = loop.review(brief)
    if args.out:
        core._atomic_write_json(
            args.out, {"brief": brief, "proposals": proposals})
        print(f"review written to {args.out}")
    _print_json({"brief_head": brief["ledger"].get("head"),
                 "ledger_valid": brief["ledger"]["valid"],
                 "proposals": proposals})
    return 0


def cmd_approve(args) -> int:
    loop = core.Loop(args.store)
    try:
        record = loop.approve(args.proposal, args.actor, args.rationale)
    except core.UnknownProposalError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    _print_json({"approved": record})
    return 0


def cmd_run(args) -> int:
    loop = core.Loop(args.store)
    try:
        brief = core.orient(args.store)
    except BootstrapError as exc:
        print(f"error: cannot orient store: {exc}", file=sys.stderr)
        return 2
    try:
        outcome = loop.execute(args.proposal, brief=brief)
    except ApprovalRequiredError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    except (core.UnknownProposalError, BootstrapError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    _print_json({"executed": outcome})
    return 0


def cmd_status(args) -> int:
    loop = core.Loop(args.store)
    _print_json(loop.status())
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="bootstrap",
        description="Self-orienting continuity bootstrap:"
                    " orient, review, approve (human), run (gated).")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("orient", help="print the orientation brief")
    _orient_args(p)
    p.set_defaults(func=cmd_orient)

    p = sub.add_parser("review", help="propose ranked next actions")
    _orient_args(p)
    p.set_defaults(func=cmd_review)

    p = sub.add_parser("approve", help="record a human approval")
    p.add_argument("--store", required=True)
    p.add_argument("--proposal", required=True)
    p.add_argument("--actor", required=True,
                   help="name of the human approving")
    p.add_argument("--rationale", required=True,
                   help="why this proposal is approved")
    p.set_defaults(func=cmd_approve)

    p = sub.add_parser("run", help="execute an approved proposal"
                                   " (refuses without approval)")
    p.add_argument("--store", required=True)
    p.add_argument("--proposal", required=True)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("status", help="loop state: open/approved/executed")
    p.add_argument("--store", required=True)
    p.set_defaults(func=cmd_status)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except BootstrapError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
