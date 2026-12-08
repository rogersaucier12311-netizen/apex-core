#!/usr/bin/env python3
"""RRE research hook for the hardware optimizer (WF2-03, Batch 2).

Given an optimization question, this hook gives the optimizer access
to the RRE (Recursive Research Engine) in ``rre/`` — see
``rre/README.md``. RRE v2.0 is a plan generator + checklist runner +
report writer, not a research agent: a "run" is a plan + a state file
that a researcher (human or agent) then works through with
``rre check`` (findings, phase completion) and ``rre report``.

What this hook does, honestly, in order:

1. It tries to import the ``rre`` package from the apex-core tree
   (``APEX_CORE_ROOT`` env var, the parent of this file's directory,
   or the current working directory). If it cannot be imported, the
   hook does NOT fake a result: it records a *staged RRE request*
   (JSON file + the exact CLI command to run on the host) so the run
   can be created where RRE is available.
2. If ``rre`` imports, it generates a plan for the question
   (``rre.plan.generate_plan``) and creates the empty checklist state
   (``rre.checklist.Checklist``) — i.e. it STAGES the run. The
   returned record says ``mode: "staged"`` and lists the state file,
   the suggested report file, and the counts. No findings are
   recorded by this hook, because no research has been performed yet.
   A staged run with zero findings is not a result; it is a request
   for research.

Every record returned by this hook carries ``mode`` and enough detail
for a checker to reproduce it, and the optimizer attaches the record
to each proposal it informed (or records that no research was run).
"""

import json
import os
import sys
from datetime import datetime, timezone

RRE_VERSION = "2.0"


def find_repo_root(explicit=None):
    """Locate the apex-core repo root (the directory containing rre/).

    Search order: explicit argument, APEX_CORE_ROOT env var, the
    parent of this file's directory, the current working directory.
    Returns the first root that contains an ``rre/`` directory with a
    ``plan.py``, or None.
    """
    candidates = []
    if explicit:
        candidates.append(explicit)
    env_root = os.environ.get("APEX_CORE_ROOT")
    if env_root:
        candidates.append(env_root)
    here = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.dirname(here))
    candidates.append(os.getcwd())
    for root in candidates:
        if root and os.path.isfile(
                os.path.join(root, "rre", "plan.py")):
            return os.path.abspath(root)
    return None


def _import_rre(repo_root):
    """Import the rre package from repo_root. Returns the module or
    raises ImportError."""
    if repo_root and repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    import rre  # noqa: F401  (imported for its submodules)
    from rre.plan import generate_plan  # noqa: F401
    from rre.checklist import Checklist  # noqa: F401
    return rre


def _slugify(topic):
    import re
    slug = re.sub(r"[^a-z0-9]+", "-", topic.strip().lower()).strip("-")
    return slug or "rre-run"


def trigger_research(question, state_dir, repo_root=None, scope="full",
                     vectors=None, files=None, external=None):
    """Stage an RRE research run for ``question``.

    ``state_dir`` is where the RRE state file (and, when RRE is
    unavailable, the staged-request file) is written; it is created
    if needed. ``vectors``/``files``/``external`` narrow the plan
    explicitly (default: full coverage, per RRE's exhaustive default);
    any narrowing is recorded verbatim in the returned record.

    Returns a dict, always with ``mode``:

    * ``mode: "staged"`` — RRE was importable; a plan + empty
      checklist state were written. Fields: ``state_file``,
      ``report_file``, ``topic``, ``scope``, ``vectors`` (count),
      ``files`` (count), ``external`` (list or []), ``rre_version``,
      and ``note`` stating no findings exist yet.
    * ``mode: "staged_request"`` — RRE could not be imported here.
      Fields: ``request_file`` (JSON describing the run to create),
      ``cli_command`` (exact command to run on a host with RRE),
      ``reason``. Nothing was faked; the request can be replayed.
    """
    if not question or not str(question).strip():
        raise ValueError("question must be a non-empty string")
    question = str(question).strip()
    os.makedirs(state_dir, exist_ok=True)
    slug = _slugify(question)
    stamp = datetime.now(timezone.utc).isoformat()

    if repo_root is not None:
        # An explicit repo root is authoritative: if it holds no
        # rre/, the run is a staged request — do not fall through to
        # whatever tree happens to be importable elsewhere.
        root = (os.path.abspath(repo_root)
                if os.path.isfile(os.path.join(repo_root, "rre",
                                               "plan.py")) else None)
    else:
        root = find_repo_root(None)
    rre_available = False
    import_error = None
    if repo_root is not None and root is None:
        # An explicit repo root was given but it holds no rre/: the
        # caller named the tree to use, so do not fall back to
        # whatever happens to be importable elsewhere (that would
        # silently answer from the wrong tree).
        import_error = ImportError(
            "no rre/ package under explicit repo root %r" % repo_root)
    else:
        try:
            _import_rre(root)
            rre_available = True
        except ImportError as exc:
            import_error = exc
    if not rre_available:
        request_file = os.path.join(
            state_dir, "rre-request-%s.json" % slug)
        record = {
            "mode": "staged_request",
            "question": question,
            "scope": scope,
            "vectors": vectors,
            "files": files,
            "external": external,
            "rre_version": RRE_VERSION,
            "reason": ("rre package not importable from this host: %s; "
                       "repo root searched: %s" % (import_error, root)),
            "request_file": request_file,
            "cli_command": (
                "python3 -m rre plan --topic %r --scope %r --out %s"
                % (question, scope, os.path.join(
                    state_dir, "rre-state-%s.json" % slug))),
            "generated_at": stamp,
        }
        with open(request_file, "w", encoding="utf-8") as fh:
            json.dump(record, fh, indent=2)
            fh.write("\n")
        return record

    from rre.plan import generate_plan
    from rre.checklist import Checklist

    plan = generate_plan(topic=question, scope=scope, vectors=vectors,
                         files=files, external=external)
    state_file = os.path.join(state_dir, "rre-state-%s.json" % slug)
    checklist = Checklist(plan)
    checklist.save(state_file)
    return {
        "mode": "staged",
        "question": question,
        "topic": plan.topic,
        "scope": plan.scope,
        "rre_version": plan.rre_version,
        "state_file": state_file,
        "report_file": os.path.join(
            state_dir, "rre-report-%s.md" % slug),
        "vectors": len(plan.vectors),
        "files": len(plan.files),
        "external": list(plan.external),
        "findings_recorded": 0,
        "generated_at": stamp,
        "note": ("RRE run staged (plan + empty checklist). No findings "
                 "recorded — research has not been performed yet. A "
                 "researcher works the run with `rre check` and writes "
                 "the report with `rre report`."),
    }


def main(argv=None):
    """CLI: stage an RRE run for one question.

    ``python3 -m hardware.research_hook --question "..." --state-dir DIR``
    """
    import argparse
    parser = argparse.ArgumentParser(
        description="Stage an RRE research run for an optimization question")
    parser.add_argument("--question", required=True)
    parser.add_argument("--state-dir", default=".")
    parser.add_argument("--scope", default="full")
    parser.add_argument("--repo-root", default=None)
    args = parser.parse_args(argv)
    record = trigger_research(
        args.question, args.state_dir, repo_root=args.repo_root,
        scope=args.scope)
    print(json.dumps(record, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
