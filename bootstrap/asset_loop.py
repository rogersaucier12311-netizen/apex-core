#!/usr/bin/env python3
"""AGIOS V1 — asset loop: wire the continuity bootstrap to the asset
registry (W5 + W6, Dec 8 P0).

The chain, in order:

    orient (bootstrap) -> research (assets profiler) -> propose
    (assets triggers) -> human approval (bootstrap Loop) ->
    execute (bootstrap Loop, ``activate_asset`` executor)

1. ORIENT — :func:`AssetLoop.orient` delegates to
   ``bootstrap.orient`` and returns the orientation brief.
2. RESEARCH — :meth:`AssetLoop.research` runs capability-based
   best-fit research (:func:`assets.profiler.best_fit`) for every
   open task in the brief that has caller-supplied capability
   requirements. Requirements are CALLER INPUT (a ``task_id`` ->
   requirements mapping); they are never inferred from a task title
   or invented. A task with no supplied requirements is listed as
   unresearched, not researched on a guess. A task no asset can do
   is an ABSTAIN result — a research outcome, not an error — and
   produces no proposal.
3. PROPOSE — :meth:`AssetLoop.propose` turns each BEST_FIT result
   into a continuity-style ``task_ready`` event (id
   ``bootstrap:<ledger-head>:<task_id>`` — a bootstrap-derived
   signal, NOT a ledger event) and feeds it to
   ``assets.triggers.evaluate``, which stores the activation
   proposal in the registry DB. For each stored asset proposal a
   bootstrap proposal (executor ``activate_asset``) is staged in
   the loop, so the human gate below can approve it.
4. APPROVE — :meth:`AssetLoop.approve` delegates to
   ``bootstrap.Loop.approve``: a named human actor + rationale are
   required. Nothing here approves on its own — not a fit score,
   not a rank, not an advisory XOVEI score, not a prior approval
   of a different proposal.
5. EXECUTE — :meth:`AssetLoop.execute` delegates to
   ``bootstrap.Loop.execute``. The ``activate_asset`` executor
   reads the approving actor from the recorded approval in
   ``bootstrap_state.json`` and calls ``assets.triggers.activate``,
   which re-checks the asset at activation time (refuses retired
   or circuit-open assets) and records the activation row in the
   registry DB. The outcome is appended to ``bootstrap_runs.jsonl``
   beside the store by the bootstrap loop.

What this is NOT:

* It is not autonomous execution. Review, research, and proposal
  are autonomous; activation is human-gated by design.
* It does not write into the store's hash-chained ledger. The
  bootstrap seam carries forward unchanged: one-store exposes no
  public generic ledger-append API, so outcomes live in
  ``bootstrap_runs.jsonl`` beside the store (and activation rows
  live in the registry DB). No hash is forged, no fake event is
  written, and no bootstrap event kind is added to the ledger.
* Best-fit ranking is implemented directly in the assets profiler
  (fit desc -> health -> cost asc -> id), NOT via the XOVEI scorer,
  because the scorer weights ``capability_match`` at only 0.35 and
  could rank an asset missing a required capability outright. The
  scorer is reused only as the advisory cross-check
  (``xovei_advisory`` on each ranked entry, assumptions listed,
  never used for ordering). This module does not change that.
* It does not invent capabilities, requirements, or human-review
  assets. An asset declares only what is in its capability list;
  a task needs only what the caller supplied.

Stdlib only. Read-only against existing modules: bootstrap and
assets are imported as libraries and never edited.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_REPO_ROOT = _HERE.parent

if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from assets import profiler as _profiler  # noqa: E402
from assets import registry as _registry_mod  # noqa: E402
from assets import triggers as _triggers  # noqa: E402


def _load_bootstrap_core():
    spec = importlib.util.spec_from_file_location(
        "_bootstrap_core_asset_loop", _HERE / "bootstrap.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_bootstrap_core_asset_loop"] = mod
    spec.loader.exec_module(mod)
    return mod


core = _load_bootstrap_core()
BootstrapError = core.BootstrapError
ApprovalRequiredError = core.ApprovalRequiredError
UnknownProposalError = core.UnknownProposalError

ASSET_LOOP_VERSION = "asset_loop/0.1"


# ---------------------------------------------------------------------------
# The ``activate_asset`` executor
# ---------------------------------------------------------------------------

def activate_asset_executor(proposal: dict, context: dict) -> dict:
    """Execute an approved bootstrap proposal by activating its asset.

    The executor is registered in the bootstrap loop's executor
    registry (see :func:`register_asset_executor`). It runs only
    through :meth:`bootstrap.Loop.execute`, i.e. only after a human
    approval record exists for the proposal — the loop refuses
    execution without one before this function is ever called.

    The activating actor is read from the recorded approval in
    ``bootstrap_state.json`` beside the store (the approval the loop
    persisted at approve time), never invented and never taken from
    the proposal itself. ``assets.triggers.activate`` re-checks the
    asset at activation time and refuses retired / circuit-open
    assets; that refusal surfaces as a failed run, recorded in
    ``bootstrap_runs.jsonl`` by the loop.
    """
    args = proposal.get("executor_args") or {}
    registry_db = args.get("registry_db")
    asset_proposal_id = args.get("asset_proposal_id")
    if not registry_db:
        raise BootstrapError(
            "activate_asset proposal %r carries no registry_db"
            % (proposal.get("id"),))
    if not asset_proposal_id:
        raise BootstrapError(
            "activate_asset proposal %r carries no asset_proposal_id"
            % (proposal.get("id"),))
    store_dir = Path(context.get("store_dir") or ".")
    state_path = store_dir / core.STATE_FILENAME
    try:
        with open(state_path, "r", encoding="utf-8") as fh:
            state = json.load(fh)
    except (ValueError, OSError) as exc:
        raise BootstrapError(
            "activate_asset cannot read loop state %s (%s) — cannot"
            " establish the approving actor, so activation is refused"
            % (state_path, exc)) from None
    approval = (state.get("approvals") or {}).get(proposal["id"])
    if not approval or not approval.get("actor"):
        raise BootstrapError(
            "activate_asset proposal %r has no recorded approval actor"
            " — activation refused" % (proposal.get("id"),))
    registry = _registry_mod.Registry(registry_db)
    activation = _triggers.activate(
        registry, asset_proposal_id, actor=approval["actor"])
    return {"status": "activated",
            "activation": activation,
            "asset_proposal_id": asset_proposal_id,
            "actor": approval["actor"],
            "proposal_id": proposal["id"]}


def register_asset_executor() -> None:
    """Register the ``activate_asset`` executor in the bootstrap loop.

    Idempotent; safe to call on every :class:`AssetLoop` creation.
    """
    core.register_executor("activate_asset", activate_asset_executor)


# ---------------------------------------------------------------------------
# The loop
# ---------------------------------------------------------------------------

class AssetLoop:
    """Orientation brief -> capability-based asset selection -> human-
    gated activation, for one store and one asset registry.

    ``store_path`` is a one-store ``.db`` file or a directory holding
    a dual-db pair / ``agios_store.db`` (same as ``bootstrap.Loop``).
    ``registry_db`` is the path of the assets SQLite file (created on
    demand by the registry). ``task_requirements`` is the optional
    caller-supplied mapping ``task_id -> requirements`` (each a list
    of ``{"capability", "min_level", "weight"}``); it may also be
    supplied per call to :meth:`research` / :meth:`propose`.
    """

    def __init__(self, store_path, registry_db, task_requirements=None,
                 state_path=None, runs_path=None):
        register_asset_executor()
        self.store_path = str(store_path)
        self.registry_db = str(registry_db)
        self.registry = _registry_mod.Registry(registry_db)
        self.loop = core.Loop(store_path, state_path=state_path,
                              runs_path=runs_path)
        self.task_requirements = dict(task_requirements or {})

    # -- orient ------------------------------------------------------
    def orient(self, tasks=None, checkpoints=None,
               calibration_db=None) -> dict:
        """Orientation brief for the store (delegates to
        ``bootstrap.orient``)."""
        return core.orient(self.store_path, tasks=tasks,
                           checkpoints=checkpoints,
                           calibration_db=calibration_db)

    # -- research ----------------------------------------------------
    def research(self, brief: dict, task_requirements=None) -> dict:
        """Best-fit research for the brief's open tasks.

        For each open task with caller-supplied requirements, runs
        ``assets.profiler.best_fit`` and records the result
        (``BEST_FIT`` with ranking, or ``ABSTAIN`` with the reason).
        Open tasks with no supplied requirements are listed under
        ``unresearched`` — requirements are never inferred from a
        title. Tasks already executed in this loop are skipped (the
        bootstrap loop's execution record is the source).

        Returns::

            {"brief_head": ..., "researched": [<best_fit result>, ...],
             "abstained": [<best_fit result>, ...],
             "unresearched": [{"task_id", "title", "status", "reason"}]}
        """
        requirements = dict(self.task_requirements)
        if task_requirements:
            requirements.update(task_requirements)
        head = (brief.get("ledger") or {}).get("head")
        task_info = brief.get("tasks") or {}
        open_tasks = task_info.get("open", []) if task_info.get(
            "determined") else []
        researched, abstained, unresearched = [], [], []
        executed = set(self.loop.executions)
        for task in open_tasks:
            task_id = task.get("id")
            reqs = requirements.get(task_id)
            if reqs is None:
                unresearched.append({
                    "task_id": task_id, "title": task.get("title"),
                    "status": task.get("status"),
                    "reason": "no capability requirements supplied for"
                              " this task — requirements are caller"
                              " input, never inferred from a title",
                })
                continue
            result = _profiler.best_fit(
                self.registry,
                {"task_id": task_id, "requirements": reqs})
            result["task_title"] = task.get("title")
            result["task_status"] = task.get("status")
            # A task whose activation proposal was already executed
            # in this loop is not re-researched as new work.
            if result["decision"] == "BEST_FIT":
                staged_id = core._proposal_id(
                    "activate_asset",
                    "%s:%s" % (task_id, result["best"]["asset_id"]), head)
                if staged_id in executed:
                    continue
                researched.append(result)
            else:
                abstained.append(result)
        return {"brief_head": head, "researched": researched,
                "abstained": abstained, "unresearched": unresearched}

    # -- propose -----------------------------------------------------
    def propose(self, brief: dict, research=None,
                task_requirements=None) -> dict:
        """Turn best-fit results into stored asset proposals and
        staged, human-gated bootstrap proposals.

        Each BEST_FIT result becomes a ``task_ready`` event
        (``bootstrap:<ledger-head>:<task_id>``) evaluated by
        ``assets.triggers.evaluate`` — the asset proposal is stored
        in the registry DB and carries that event id. ABSTAIN results
        produce no proposal and are reported as unmatched with the
        profiler's reason. A BEST_FIT whose task+asset already has a
        live (``proposed``) asset proposal reuses it instead of
        storing a duplicate.

        For every stored asset proposal, a bootstrap proposal
        (executor ``activate_asset``, deterministic id from brief
        head + task + asset) is staged in the loop's proposal store
        so :meth:`approve` / :meth:`execute` can gate it. The
        bootstrap proposal is executable; nothing here approves it.

        Returns::

            {"events_seen": n, "asset_proposals": [...],
             "bootstrap_proposals": [...],
             "unmatched": [{"task_id", "reason"}]}
        """
        if research is None:
            research = self.research(brief, task_requirements)
        head = research.get("brief_head")
        head_token = head if head else "no-head"
        unmatched = [{"task_id": r.get("task_id"),
                      "reason": r.get("reason")}
                     for r in research.get("abstained", [])]
        asset_proposals: list[dict] = []
        bootstrap_proposals: list[dict] = []
        events = []
        for result in research.get("researched", []):
            task_id = result["task_id"]
            best = result["best"]
            existing = self._live_asset_proposal(task_id, best["asset_id"])
            if existing is not None:
                asset_proposals.append(existing)
            else:
                events.append({
                    "id": "bootstrap:%s:%s" % (head_token, task_id),
                    "kind": "task_ready",
                    "payload": {
                        "task_id": task_id,
                        "requirements": [
                            {"capability": p["capability"],
                             "min_level": p["min_level"],
                             "weight": p["weight"]}
                            for p in result["best"]["profile"][
                                "per_capability"]],
                    },
                })
        evaluated = _triggers.evaluate(events, self.registry) \
            if events else {"events_seen": 0, "proposals": [],
                            "unmatched": []}
        for entry in evaluated["unmatched"]:
            unmatched.append({"task_id": entry.get("event_id"),
                              "reason": entry["reason"]})
        stored_by_task = {p["task_id"]: p
                          for p in evaluated["proposals"]}
        for existing in asset_proposals:
            stored_by_task.setdefault(existing["task_id"], existing)
        # Stage a bootstrap proposal per stored asset proposal, in
        # best-fit order (rank 1 = first researched result).
        for rank, result in enumerate(research.get("researched", []), 1):
            stored = stored_by_task.get(result["task_id"])
            if stored is None:
                continue
            best = result["best"]
            pid = core._proposal_id(
                "activate_asset",
                "%s:%s" % (result["task_id"], best["asset_id"]), head)
            proposal = {
                "id": pid,
                "kind": "activate_asset",
                "title": ("Activate asset %s (%s) for task %s"
                          % (best["asset_id"], best["asset_name"],
                             result["task_id"])),
                "reason": ("Best-fit asset for task %s (fit %.3f, %s)"
                           % (result["task_id"], best["fit"],
                              best["health_reason"])),
                "evidence": {
                    "task_id": result["task_id"],
                    "task_title": result.get("task_title"),
                    "asset_id": best["asset_id"],
                    "asset_name": best["asset_name"],
                    "kind": best["kind"],
                    "fit": best["fit"],
                    "cost_value": best["cost_value"],
                    "cost_unit": best["cost_unit"],
                    "health_reason": best["health_reason"],
                    "asset_proposal_id": stored["id"],
                    "asset_proposal_reason": stored.get("reason"),
                    "ledger_head": head,
                    "xovei_advisory": best.get("xovei_advisory"),
                },
                "executor": "activate_asset",
                "executor_args": {
                    "registry_db": self.registry_db,
                    "asset_proposal_id": stored["id"],
                },
                "executable": True,
                "rank": rank,
                "created_at": core.now_iso(),
            }
            self.loop.proposals.setdefault(pid, proposal)
            bootstrap_proposals.append(proposal)
        self.loop._persist_state()
        return {"events_seen": len(research.get("researched", [])),
                "asset_proposals": [stored_by_task[r["task_id"]]
                                    for r in research.get("researched", [])
                                    if r["task_id"] in stored_by_task],
                "bootstrap_proposals": bootstrap_proposals,
                "unmatched": unmatched}

    def _live_asset_proposal(self, task_id, asset_id):
        """A live (``proposed``, not yet activated) asset proposal for
        this task+asset, or None — so a re-propose reuses instead of
        duplicating."""
        for proposal in self.registry.list_proposals(status="proposed"):
            if proposal.get("task_id") == task_id \
                    and proposal.get("asset_id") == asset_id:
                return proposal
        return None

    # -- approve / execute / status (the human gate) -----------------
    def approve(self, proposal_id: str, actor: str, rationale: str) -> dict:
        """Record an explicit HUMAN approval (delegates to
        ``bootstrap.Loop.approve``). ``actor`` + ``rationale`` are
        required; approval is never auto-granted."""
        return self.loop.approve(proposal_id, actor, rationale)

    def execute(self, proposal_id: str, brief=None) -> dict:
        """Execute an APPROVED proposal (delegates to
        ``bootstrap.Loop.execute``). Refuses without a prior approval
        record (:class:`ApprovalRequiredError`); the outcome is
        appended to ``bootstrap_runs.jsonl`` beside the store."""
        return self.loop.execute(proposal_id, brief=brief)

    def status(self) -> dict:
        """Loop state plus asset-registry counts."""
        base = self.loop.status()
        base["asset_loop_version"] = ASSET_LOOP_VERSION
        base["registry_db"] = self.registry_db
        base["registry"] = {
            "assets": len(self.registry.list_assets()),
            "proposals": len(self.registry.list_proposals()),
            "activations": len(self.registry.list_activations()),
        }
        return base
