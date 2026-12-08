#!/usr/bin/env python3
"""Hardware optimizer — proposals only (WF2-03, Batch 2).

Takes a hardware profile (see ``audit.py``) + a task description and
produces structured change proposals. NOTHING is applied here: every
proposal has ``status: "proposed"`` and a ``rollback`` field, and a
separate review mechanism gates any change. Applying a proposal is
out of scope for this batch.

Each proposal is::

    {"proposal_id": str, "change": str, "rationale": str,
     "expected_benefit": str, "risk": str, "rollback": str,
     "status": "proposed", "research": {...} | None}

``research`` records which RRE research (if any) informed the
proposal: the record returned by ``research_hook.trigger_research``
(mode ``"staged"`` or ``"staged_request"``), or ``None`` with a
``reason`` when no research question was supplied. A proposal never
claims research support it does not have.

Proposal rules (deterministic, from the profile — no model, no
network):

* P-WORKERS-CEILING — always emitted: do not exceed the profile's
  ``workers_max``; the ceiling is a capacity gate, not a target.
* P-DISK-LOW — disk_free_gb < 10: free space before adding work.
* P-MEM-LOW — memory_gb < 8: reduce per-worker memory / run fewer
  workers than the ceiling.
* P-CPU-LOW — cpu_cores <= 2: serialize worker ticks; do not run
  workers concurrently.
* P-SCHEDULE — host-specific scheduling of the worker loop:
  Windows Task Scheduler on a Windows host, Termux job scheduler
  on Android/Termux, a stated fallback otherwise. This is a proposal
  to *stage* a schedule definition (per worker-A research §Q1.2),
  not to apply one.
* P-OLLAMA — only when the task mentions a local model (ollama /
  local model / LLM): a model worker is deferred until an eval
  harness exists (worker-A §Q1.2(e)); a 3B model fits, an 8B model
  is tight on a 16 GB host, larger is not realistic.

Proposal IDs are deterministic: ``OPT-<seq>-<8 hex sha256 of the
change text>``, so the same profile + task always yields the same
IDs and a checker can reproduce them.
"""

import hashlib
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
# The repo root (parent of hardware/) is what ``from hardware...``
# needs on sys.path. Guard on the PARENT, not on _HERE: when this
# file is run as a script (``python3 hardware/optimizer.py``),
# sys.path[0] is _HERE itself, so a guard on _HERE can never fire
# and the import below fails with ModuleNotFoundError. Inserting
# the parent unconditionally (when absent) works in script form
# and in ``-m`` form alike.
_PARENT = os.path.dirname(_HERE)
if _PARENT not in sys.path:
    sys.path.insert(0, _PARENT)

from hardware.audit import validate_profile  # noqa: E402
from hardware.research_hook import trigger_research  # noqa: E402

DISK_LOW_GB = 10.0
MEMORY_LOW_GB = 8.0
CPU_LOW_CORES = 2

PROPOSAL_KEYS = [
    "proposal_id", "change", "rationale", "expected_benefit", "risk",
    "rollback", "status", "research",
]


def _proposal_id(seq, change):
    digest = hashlib.sha256(change.encode("utf-8")).hexdigest()[:8]
    return "OPT-%03d-%s" % (seq, digest)


def _make_proposal(seq, change, rationale, expected_benefit, risk,
                   rollback, research):
    return {
        "proposal_id": _proposal_id(seq, change),
        "change": change,
        "rationale": rationale,
        "expected_benefit": expected_benefit,
        "risk": risk,
        "rollback": rollback,
        "status": "proposed",
        "research": research,
    }


def generate_proposals(profile, task_description, research=None):
    """Deterministic proposals from a profile + task description.

    ``research`` is the record from ``research_hook.trigger_research``
    (or None). It is attached verbatim to every proposal so the
    provenance of each proposal is explicit.
    """
    task = (task_description or "").strip()
    proposals = []
    seq = 1

    proposals.append(_make_proposal(
        seq,
        "Cap concurrent workers at workers_max=%d from the hardware "
        "profile (host %s); do not run more, even if more tasks are "
        "ready." % (profile["workers_max"], profile["host"]),
        "workers_max is derived from measured memory/disk with the "
        "stated rule in audit.py; exceeding it risks memory pressure "
        "on a host that is also the owner's daily driver.",
        "Worker count stays within measured capacity; the gateway's "
        "single-writer claim path is not overloaded by contention.",
        "Under-utilisation if the ceiling is conservative; the "
        "ceiling is a gate, not a target, so running fewer workers "
        "is always allowed.",
        "Lower the cap (a config value, not a code change); no state "
        "is created by capping, so there is nothing to undo.",
        research))
    seq += 1

    if profile["disk_free_gb"] < DISK_LOW_GB:
        proposals.append(_make_proposal(
            seq,
            "Free disk space on the primary volume before adding "
            "worker load: audit large files, move completed run "
            "outputs off the host, and confirm at least 10 GB free. "
            "Current free space: %.2f GB."
            % profile["disk_free_gb"],
            "Disk free (%.2f GB) is below the %.0f GB floor; worker "
            "run logs, mirrors and dumps all need headroom."
            % (profile["disk_free_gb"], DISK_LOW_GB),
            "Removes the risk of a worker failing mid-tick on a full "
            "disk, which would leave a claimed task un-completed.",
            "Deleting or moving the wrong files; the proposal is to "
            "audit first and move, never to delete in place.",
            "Moved files can be moved back; no file is deleted by "
            "this proposal.",
            research))
        seq += 1

    if profile["memory_gb"] < MEMORY_LOW_GB:
        proposals.append(_make_proposal(
            seq,
            "Run fewer workers than the ceiling and keep each "
            "worker's memory budget at %.2f GB; prefer short, "
            "single-task ticks over long-running loops. Host RAM: "
            "%.2f GB." % (profile["worker_cost_estimate"]["memory_gb"],
                          profile["memory_gb"]),
            "Total RAM (%.2f GB) is below the %.0f GB comfort floor; "
            "the 0.5 GB/worker estimate leaves little headroom for "
            "the OS and the gateway on this host."
            % (profile["memory_gb"], MEMORY_LOW_GB),
            "Avoids paging/swapping that would slow every worker and "
            "the owner's own use of the machine.",
            "Lower throughput; tasks queue longer.",
            "Raise the worker count back to the ceiling; the change "
            "is a schedule/config value only.",
            research))
        seq += 1

    if profile["cpu_cores"] <= CPU_LOW_CORES:
        proposals.append(_make_proposal(
            seq,
            "Serialize worker ticks on this host (one worker at a "
            "time); do not run workers concurrently. Host cores: %d."
            % profile["cpu_cores"],
            "%d core(s) cannot carry concurrent workers plus the OS "
            "and gateway without contention."
            % profile["cpu_cores"],
            "Predictable tick latency; no CPU starvation of the "
            "gateway or the owner's session.",
            "Lower throughput; a long task blocks the queue.",
            "Re-enable concurrency by changing the schedule; no "
            "state is created by serializing.",
            research))
        seq += 1

    host_os = profile["os"].lower()
    if "windows" in host_os:
        schedule = ("Stage a Windows Task Scheduler definition for "
                    "the worker loop (ONSTART + repeat every 5 "
                    "minutes, per worker-A research §Q1.2(a)/(f)); "
                    "stage only — do not apply it to the machine in "
                    "this batch.")
    elif "android" in host_os or "termux" in host_os:
        schedule = ("Stage a Termux job-scheduler definition for "
                    "light polling ticks on the phone; stage only — "
                    "do not apply it in this batch.")
    else:
        schedule = ("Stage a scheduler definition for this host's "
                    "native scheduler (Task Scheduler on Windows, "
                    "Termux job scheduler on Android); the audit "
                    "could not identify the host OS, so the exact "
                    "scheduler is left open — stage only, do not "
                    "apply in this batch.")
    proposals.append(_make_proposal(
        seq,
        schedule,
        "Persistent workers need a supervisor that survives beyond "
        "one chat turn; the repo's only stated prescription is Task "
        "Scheduler on the Lenovo (calibration README) and the Termux "
        "job scheduler on the phone.",
        "Worker ticks run unattended and missed ticks are detectable "
        "via heartbeat age.",
        "A mis-scheduled loop can double-run; the loop design "
        "requires a lock file and idempotent ticks (worker-A §Q1.4).",
        "Delete the staged definition; nothing was applied, so "
        "removal is deleting a staged file.",
        research))
    seq += 1

    lowered = task.lower()
    if any(word in lowered for word in ("ollama", "local model", "llm",
                                        "model worker")):
        proposals.append(_make_proposal(
            seq,
            "Defer any local-model (Ollama) worker until an eval "
            "harness has measured local-model quality on the real "
            "task; until then, workers are deterministic stdlib "
            "loops only. On this host (%.2f GB RAM) a 3B model fits, "
            "an 8B model is tight, larger is not realistic."
            % profile["memory_gb"],
            "Local-model quality is unmeasured (roadmap gap G-01); "
            "worker-A §Q1.2(e) defers the Ollama brain to Phase 5.",
            "No hallucinated output is presented as fact by a "
            "worker; verifiable deterministic work proceeds first.",
            "Some tasks stay unautomated until the eval exists.",
            "No model is installed and no worker is changed, so "
            "there is nothing to roll back.",
            research))
        seq += 1

    return proposals


def validate_proposal(proposal):
    """Check one proposal against the schema. Returns error strings."""
    errors = []
    if set(proposal.keys()) != set(PROPOSAL_KEYS):
        errors.append("keys must be exactly %s, got %s"
                      % (PROPOSAL_KEYS, sorted(proposal.keys())))
    for key in ("proposal_id", "change", "rationale",
                "expected_benefit", "risk", "rollback"):
        if not isinstance(proposal.get(key), str) \
                or not proposal[key].strip():
            errors.append("%s must be a non-empty string" % key)
    if proposal.get("status") != "proposed":
        errors.append("status must be 'proposed', got %r"
                      % (proposal.get("status"),))
    research = proposal.get("research")
    if research is not None and not isinstance(research, dict):
        errors.append("research must be a dict or None")
    elif isinstance(research, dict) and "mode" not in research:
        errors.append("research record must carry a 'mode'")
    return errors


def optimize(profile, task_description, research_question=None,
             state_dir=None, repo_root=None):
    """Produce the optimization result for a profile + task.

    If ``research_question`` is given, the RRE hook is triggered once
    (``state_dir`` defaults to the current directory) and its record
    is attached to every proposal. If no question is given, proposals
    carry ``research: None`` and the result records why.
    """
    errors = validate_profile(profile)
    if errors:
        raise ValueError("invalid hardware profile: %s"
                         % "; ".join(errors))
    if not task_description or not str(task_description).strip():
        raise ValueError("task_description must be a non-empty string")
    research = None
    if research_question:
        research = trigger_research(
            research_question, state_dir or ".", repo_root=repo_root)
    result = {
        "host": profile["host"],
        "task": str(task_description).strip(),
        "workers_max": profile["workers_max"],
        "research": research,
        "research_note": (
            "RRE research staged for the optimization question; see "
            "the 'research' record on each proposal."
            if research is not None else
            "No research question supplied; no RRE run was staged. "
            "Proposals are rule-based from the profile only."),
        "proposals": generate_proposals(
            profile, task_description, research=research),
    }
    return result


def main(argv=None):
    """CLI: ``python3 -m hardware.optimizer --profile P --task T
    [--research-question Q --state-dir DIR]`` — or the script form
    ``python3 hardware/optimizer.py ...`` from the repo root, which
    produces identical output. Prints the result as JSON. Nothing
    is applied."""
    import argparse
    parser = argparse.ArgumentParser(
        description="Hardware optimizer — proposals only, nothing applied")
    parser.add_argument("--profile", required=True,
                        help="hardware_profile.json to read")
    parser.add_argument("--task", required=True,
                        help="task description to optimize for")
    parser.add_argument("--research-question", default=None,
                        help="optimization question to stage an RRE run for")
    parser.add_argument("--state-dir", default=".",
                        help="directory for RRE state files")
    parser.add_argument("--repo-root", default=None)
    parser.add_argument("--out", default=None,
                        help="write the JSON result to this file too")
    args = parser.parse_args(argv)
    with open(args.profile, "r", encoding="utf-8") as fh:
        profile = json.load(fh)
    result = optimize(profile, args.task,
                      research_question=args.research_question,
                      state_dir=args.state_dir,
                      repo_root=args.repo_root)
    text = json.dumps(result, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print("proposals written: %s" % args.out)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
