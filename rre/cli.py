"""CLI for RRE v2.0.

Subcommands (run from the github-apex-core directory)::

    python3 -m rre plan --topic "Graph of Thoughts" --scope full
    python3 -m rre check --state rre-state-<slug>.json add-finding \\
        --phase 1 --vector V3 --text "..." [--confidence high] [--source ...]
    python3 -m rre check --state rre-state-<slug>.json complete --phase 1
    python3 -m rre check --state rre-state-<slug>.json add-question --text "..."
    python3 -m rre check --state rre-state-<slug>.json add-source --text "..."
    python3 -m rre report --state rre-state-<slug>.json [--out report.md]
    python3 -m rre status --state rre-state-<slug>.json

Exit codes: 0 ok; 1 domain error (e.g. empty-phase completion rejected);
2 usage error (argparse). State is one JSON file: `plan` creates it,
`check` mutates it, `report`/`status` read it. Nothing is pushed or
sent anywhere; all files are local.
"""

import argparse
import sys

from rre.checklist import Checklist, PhaseIncompleteError
from rre.phases import PHASES
from rre.plan import generate_plan
from rre.report import write_report


def _phase_names():
    return ", ".join("%d=%s" % (p["id"], p["name"]) for p in PHASES)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="rre", description="RRE v2.0 — Recursive Research Engine (executable tool)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_plan = sub.add_parser("plan", help="Generate a research plan + empty checklist state.")
    p_plan.add_argument("--topic", required=True, help="Research topic.")
    p_plan.add_argument("--scope", default="full", help="Scope, recorded verbatim (default: full).")
    p_plan.add_argument("--vectors", default=None,
                        help="Vector coverage, e.g. 'all' (default), 'V1-V5', 'V3,Bayesian'.")
    p_plan.add_argument("--files", default=None,
                        help="File coverage, e.g. 'all' (default), 'core', '01-07,29-38'.")
    p_plan.add_argument("--source", dest="sources", action="append", default=None,
                        help="Extra source to consult (repeatable). Default: all source classes.")
    p_plan.add_argument("--external", default=None,
                        help="External prior art to consult: 'all' (default), 'none', or a "
                             "comma-separated list of ids (storm, deep-research-loop, "
                             "tree-of-thoughts, graph-of-thoughts, prisma-2020, grade, "
                             "gawande-checklist, prov-o, semver).")
    p_plan.add_argument("--out", default=None,
                        help="State file to write (default: rre-state-<topic-slug>.json).")

    p_check = sub.add_parser("check", help="Run the checklist: record findings, complete phases.")
    p_check.add_argument("--state", required=True, help="State JSON file (created by `plan`).")
    check_sub = p_check.add_subparsers(dest="action", required=True)

    p_add = check_sub.add_parser("add-finding", help="Record one finding for one vector in one phase.")
    p_add.add_argument("--phase", required=True, type=int, help="Phase 1-8.")
    p_add.add_argument("--vector", required=True, help="Vector: V1-V45 or a named family.")
    p_add.add_argument("--text", required=True, help="Finding text.")
    p_add.add_argument("--confidence", default="unassessed",
                       choices=["high", "medium", "low", "unassessed"])
    p_add.add_argument("--source", default=None, help="Where the finding came from.")

    p_done = check_sub.add_parser("complete", help="Mark a phase complete (rejected if it has no findings).")
    p_done.add_argument("--phase", required=True, type=int, help="Phase 1-8.")

    p_q = check_sub.add_parser("add-question", help="Record an open question.")
    p_q.add_argument("--text", required=True, help="Question text.")
    p_q.add_argument("--phase", type=int, default=None, help="Phase the question belongs to (optional).")

    p_s = check_sub.add_parser("add-source", help="Record a source as consulted.")
    p_s.add_argument("--text", required=True, help="Source description.")

    p_report = sub.add_parser("report", help="Write a Markdown research report from the checklist state.")
    p_report.add_argument("--state", required=True, help="State JSON file.")
    p_report.add_argument("--out", default=None, help="Report file (default: rre-report-<topic-slug>.md).")

    p_status = sub.add_parser("status", help="Print a one-screen summary of the run.")
    p_status.add_argument("--state", required=True, help="State JSON file.")
    return parser


def _load_state(path):
    try:
        return Checklist.load(path)
    except FileNotFoundError:
        print("error: state file not found: %s (run `rre plan` first)" % path, file=sys.stderr)
        raise SystemExit(1)
    except (ValueError, KeyError) as exc:
        print("error: state file %s is not a valid RRE state: %s" % (path, exc), file=sys.stderr)
        raise SystemExit(1)


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command == "plan":
            return _cmd_plan(args)
        if args.command == "check":
            return _cmd_check(args)
        if args.command == "report":
            return _cmd_report(args)
        if args.command == "status":
            return _cmd_status(args)
    except PhaseIncompleteError as exc:
        print("rejected: %s" % exc, file=sys.stderr)
        return 1
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    return 0


def _cmd_plan(args):
    from rre.plan import slugify

    plan = generate_plan(
        topic=args.topic, scope=args.scope,
        vectors=args.vectors, files=args.files, sources=args.sources,
        external=args.external,
    )
    out = args.out or plan.outputs["state"]
    chk = Checklist(plan)
    chk.save(out)
    print("plan written: %s" % out)
    print("topic: %s | scope: %s | RRE v%s" % (plan.topic, plan.scope, plan.rre_version))
    print("phases: %s" % _phase_names())
    print("vectors: %d (%s)" % (len(plan.vectors), ", ".join(plan.vectors[:5]) + (", ..." if len(plan.vectors) > 5 else "")))
    print("files: %d of 46" % len(plan.files))
    if plan.external:
        print("external prior art: %d entries (%s)" % (len(plan.external), ", ".join(plan.external)))
    else:
        print("external prior art: none (corpus only — recorded choice)")
    print("suggested report file: %s" % plan.outputs["report"])
    return 0


def _cmd_check(args):
    chk = _load_state(args.state)
    if args.action == "add-finding":
        f = chk.add_finding(
            phase=args.phase, vector=args.vector, text=args.text,
            confidence=args.confidence, source=args.source,
        )
        chk.save(args.state)
        print("finding recorded: phase %d, %s, confidence %s" % (args.phase, f["vector"], f["confidence"]))
        return 0
    if args.action == "complete":
        chk.complete_phase(args.phase)
        chk.save(args.state)
        name = next(p["name"] for p in PHASES if p["id"] == args.phase)
        print("phase %d (%s) complete" % (args.phase, name))
        return 0
    if args.action == "add-question":
        chk.add_question(text=args.text, phase=args.phase)
        chk.save(args.state)
        print("open question recorded")
        return 0
    if args.action == "add-source":
        chk.add_source_consulted(args.text)
        chk.save(args.state)
        print("source recorded as consulted")
        return 0
    return 2


def _cmd_report(args):
    from rre.plan import slugify

    chk = _load_state(args.state)
    out = args.out or ("rre-report-%s.md" % slugify(chk.plan.topic))
    write_report(chk, out)
    print("report written: %s" % out)
    return 0


def _cmd_status(args):
    chk = _load_state(args.state)
    s = chk.status_summary()
    print("RRE v%s — %s (scope: %s)" % (s["rre_version"], s["topic"], s["scope"]))
    for pid in sorted(s["phases"]):
        ph = s["phases"][pid]
        print("  phase %d %-24s %-11s %d finding(s)" % (pid, ph["name"], ph["status"], ph["findings"]))
    print(
        "phases: %d/%d complete | findings: %d | vectors: %d/%d with findings | "
        "open questions: %d | sources consulted: %d"
        % (
            s["phases_complete"], s["phases_total"], s["findings_total"],
            s["vectors_with_findings"], s["vectors_total"],
            s["open_questions"], s["sources_consulted"],
        )
    )
    uncovered = chk.uncovered_vectors()
    if uncovered:
        shown = ", ".join(uncovered[:10])
        more = " (+%d more)" % (len(uncovered) - 10) if len(uncovered) > 10 else ""
        print("vectors with no findings: %s%s" % (shown, more))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
