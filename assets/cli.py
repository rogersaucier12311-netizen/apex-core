#!/usr/bin/env python3
"""CLI for the AGIOS asset registry / profiler / triggers.

Usage (run from the repo root, ``~/workspace/github-apex-core``)::

    python3 -m assets.cli --db assets/state/assets.db register \
        --id meta-muse --name "Meta Muse" --kind researcher \
        --capabilities '[{"capability": "research", "level": 0.9}]' \
        --status active
    python3 -m assets.cli list [--status active] [--kind researcher]
    python3 -m assets.cli profile <asset-id> --task task.json
    python3 -m assets.cli best-fit --task task.json
    python3 -m assets.cli triggers --events events.jsonl
    python3 -m assets.cli activate --proposal <id> --actor <name>
    python3 -m assets.cli heartbeat <asset-id> --ok | --fail

``task.json`` is ``{"task_id": "...", "requirements": [{"capability",
"min_level", "weight"}, ...]}``. ``events.jsonl`` is one event per
line: ``{"id": "...", "kind": "task_ready", "payload": {...}}``.

All commands print JSON to stdout. Errors print ``{"error": ...}``
to stderr and exit 1. Nothing here executes an asset or auto-activates
anything: ``triggers`` only writes proposals, and ``activate`` only
records an explicit, proposal-backed activation.
"""

import argparse
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_HERE))

from assets import profiler, registry, triggers  # noqa: E402

DEFAULT_DB = os.path.join(_HERE, "state", "assets.db")


def _load_json_file(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _load_jsonl_file(path):
    events = []
    with open(path, "r", encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError("events file %s line %d: invalid JSON: %s"
                                 % (path, lineno, exc))
    return events


def _fail(message):
    print(json.dumps({"error": message}), file=sys.stderr)
    raise SystemExit(1)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="assets.cli",
        description="AGIOS asset registry, profiler, and trigger proposals.")
    parser.add_argument("--db", default=DEFAULT_DB,
                        help="registry SQLite file (default: %(default)s)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("register", help="register a new asset")
    p.add_argument("--id", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--kind", required=True, choices=registry.KINDS)
    p.add_argument("--capabilities", default="[]",
                   help="JSON list of {capability, level}")
    p.add_argument("--cost-value", type=float, default=None)
    p.add_argument("--cost-unit", default=None)
    p.add_argument("--status", default="standby", choices=registry.STATUSES)

    p = sub.add_parser("list", help="list registered assets")
    p.add_argument("--status", default=None, choices=registry.STATUSES)
    p.add_argument("--kind", default=None, choices=registry.KINDS)

    p = sub.add_parser("profile", help="score one asset against a task")
    p.add_argument("asset_id")
    p.add_argument("--task", required=True, help="task JSON file")

    p = sub.add_parser("best-fit", help="rank assets for a task")
    p.add_argument("--task", required=True, help="task JSON file")

    p = sub.add_parser("triggers",
                       help="evaluate continuity events into proposals")
    p.add_argument("--events", required=True, help="events JSONL file")

    p = sub.add_parser("activate",
                       help="activate an asset from a stored proposal")
    p.add_argument("--proposal", required=True)
    p.add_argument("--actor", required=True)

    p = sub.add_parser("heartbeat", help="record a health outcome")
    p.add_argument("asset_id")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--ok", action="store_true")
    group.add_argument("--fail", action="store_true")

    args = parser.parse_args(argv)
    reg = registry.Registry(args.db)
    try:
        if args.command == "register":
            try:
                capabilities = json.loads(args.capabilities)
            except json.JSONDecodeError as exc:
                _fail("invalid --capabilities JSON: %s" % exc)
            result = reg.register(
                args.id, args.name, args.kind, capabilities,
                cost_value=args.cost_value, cost_unit=args.cost_unit,
                status=args.status)
        elif args.command == "list":
            result = reg.list_assets(status=args.status, kind=args.kind)
        elif args.command == "profile":
            asset = reg.get_asset(args.asset_id)
            if asset is None:
                _fail("unknown asset %r" % args.asset_id)
            task = _load_json_file(args.task)
            result = profiler.profile_fit(
                asset, task.get("requirements", []))
            result["task_id"] = task.get("task_id")
        elif args.command == "best-fit":
            task = _load_json_file(args.task)
            result = profiler.best_fit(reg, task)
        elif args.command == "triggers":
            events = _load_jsonl_file(args.events)
            result = triggers.evaluate(events, reg)
        elif args.command == "activate":
            result = triggers.activate(reg, args.proposal, args.actor)
        elif args.command == "heartbeat":
            result = reg.record_heartbeat(args.asset_id, ok=args.ok)
        else:  # pragma: no cover - argparse enforces the choice
            _fail("unknown command %r" % (args.command,))
    except ValueError as exc:
        _fail(str(exc))
    except OSError as exc:
        _fail(str(exc))
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
