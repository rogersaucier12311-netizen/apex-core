"""Triple-check orchestration for hardware-change proposals
(WF2-04, Batch 2).

Mirrors the workforce standing spec §4 triple-check protocol
(``WORKFORCE_2026-12-08.md``): every deliverable is checked by TWO
independent workers who did not produce it, and only then reported
to Pax for the final check. For hardware changes the shape is:

1. SUBMIT — the producer submits a proposal record (status
   ``proposed``). Producers never enter the review workspace.
2. START REVIEW — the coordinator assigns exactly two reviewers.
   Each must hold ``review.enter`` + ``review.hw`` clearance, must
   not be the proposer, and must be distinct from each other
   (separation of duties, enforced here). The proposal moves to
   ``under_review`` and a case directory + read-only snapshot are
   created in the hardware sub-workspace.
3. REVIEW — each reviewer independently runs the checks
   (:mod:`review.checks`) and a sandboxed verification command in
   the case T1 sandbox. Each verdict (checks + sandbox run id) is
   recorded in the case review record. A reviewer that finds a
   failure records it — it never fixes the proposal (no-silent-fix:
   reviewers hold no producer write permission, work from a
   read-only snapshot, and the report schema has no field for
   corrected content).
4. HUMAN GATE — the owner/human actor approves, naming the exact
   plan (proposal id + reviewer set + check results) via
   :mod:`review.approval`. A failed check blocks approval in code.
   The proposal moves to ``approved`` only after the approval
   record exists.
5. REJECT — any reviewer may reject with a written reason, or the
   coordinator may reject on a failed check; the proposal moves to
   ``rejected`` with the failure written down, never silently fixed.

NOTHING IS APPLIED. There is deliberately no ``apply()`` function,
method, or executor in this package. An ``approved`` proposal is a
reviewed proposal awaiting a later, owner-approved application step
that does not exist in this batch. The third check (Pax) happens
outside this module, per spec §4 — this module records the two
independent reviewer checks and the human gate; it does not claim
Pax's final verification.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from . import checks as _checks
from .approval import ApprovalError, ApprovalStore
from .clearance import ClearanceRegistry
from .proposal import ProposalError, ProposalStore
from .sandbox import T1Sandbox
from .workspace import ReviewWorkspace, WorkspaceError

REVIEW_FLOW_VERSION = "review-triple-check/0.1"


class TripleCheckError(Exception):
    """Base error for triple-check orchestration."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _atomic_write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(data, sort_keys=True, indent=2,
                            ensure_ascii=False))
        fh.write("\n")
    os.replace(tmp, path)


class TripleCheck:
    """The hardware-change review flow for one review workspace.

    ``root`` is the review workspace root (see
    :mod:`review.workspace`). All state lives under it: proposal
    records, clearance DB, case directories, sandbox runs, approval
    records. Nothing here touches live Supabase, the repo working
    tree outside this package, or any host.
    """

    def __init__(self, root):
        self.root = Path(root)
        self.workspace = ReviewWorkspace(self.root)
        self.clearance = ClearanceRegistry(
            self.root / "registry" / "clearances.db")
        # The workspace checks entry against this registry.
        self.workspace.clearance = self.clearance
        self.proposals = ProposalStore(
            self.root / "registry" / "proposals.json")
        self.approvals = ApprovalStore(
            self.root / "registry" / "approvals.json")
        self.sandbox = T1Sandbox(self.root / "sandboxes")

    # -- 1. submit ------------------------------------------------------

    def submit(self, data: dict, proposal_id: str | None = None) -> dict:
        """Submit a hardware-change proposal (status ``proposed``)."""
        return self.proposals.submit(data, proposal_id=proposal_id)

    # -- 2. start review --------------------------------------------------

    def start_review(self, proposal_id: str, reviewer_ids,
                     coordinator: str) -> dict:
        """Assign two independent reviewers and open the case.

        Enforces: exactly two distinct reviewers; neither is the
        proposer; each holds ``review.enter`` + ``review.hw``
        clearance; each can enter the hardware sub-workspace. The
        proposal moves to ``under_review`` and a case directory +
        read-only snapshot are created. Raises
        :class:`TripleCheckError` on any violation.
        """
        proposal = self.proposals.get(proposal_id)
        if proposal is None:
            raise TripleCheckError("unknown proposal %r" % (proposal_id,))
        if proposal["status"] != "proposed":
            raise TripleCheckError(
                "cannot start review of proposal %r in status %r"
                % (proposal_id, proposal["status"]))
        reviewers = list(reviewer_ids or [])
        if len(reviewers) != 2:
            raise TripleCheckError(
                "triple-check needs exactly 2 reviewers, got %d"
                % len(reviewers))
        if len(set(reviewers)) != 2:
            raise TripleCheckError(
                "reviewers must be distinct: %r" % (reviewers,))
        if proposal["submitted_by"] in reviewers:
            raise TripleCheckError(
                "separation of duties: proposer %r cannot review its own"
                " proposal" % proposal["submitted_by"])
        for reviewer in reviewers:
            if not self.workspace.enter(reviewer, "hw"):
                raise TripleCheckError(
                    "reviewer %r lacks clearance for the hardware"
                    " sub-workspace (needs review.enter + review.hw)"
                    % (reviewer,))
        case = self.workspace.case_dir(proposal_id, hardware=True)
        self.workspace.store_snapshot(proposal_id, proposal, hardware=True)
        record = {
            "review_version": REVIEW_FLOW_VERSION,
            "proposal_id": proposal_id,
            "reviewers": sorted(reviewers),
            "coordinator": coordinator,
            "started_at": _now_iso(),
            "status": "under_review",
            "verdicts": {},
            "approval_id": None,
        }
        _atomic_write_json(case / "report" / "review.json", record)
        self.proposals.transition(
            proposal_id, "under_review", by=coordinator,
            note="review started: reviewers %s" % ", ".join(reviewers))
        return record

    def _review_record_path(self, proposal_id):
        return (self.workspace.case_dir(proposal_id, hardware=True)
                / "report" / "review.json")

    def _load_review_record(self, proposal_id):
        path = self._review_record_path(proposal_id)
        if not path.exists():
            raise TripleCheckError(
                "no review record for proposal %r — start review first"
                % (proposal_id,))
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)

    # -- 3. review ---------------------------------------------------------

    def record_verdict(self, proposal_id: str, reviewer_id: str,
                       check_results=None, sandbox_command=None,
                       inputs=None) -> dict:
        """Record one reviewer's independent verdict.

        Runs the checks (:mod:`review.checks`) unless the reviewer
        supplies its own ``check_results`` (each a
        ``{name, result, evidence}`` record), and runs the reviewer's
        verification command in the case T1 sandbox when
        ``sandbox_command`` is given (argv list). The verdict —
        checks + sandbox run id + result — is appended to the case
        review record. A reviewer that is not assigned to this case
        is refused. The proposal itself is never modified here.
        """
        record = self._load_review_record(proposal_id)
        if reviewer_id not in record["reviewers"]:
            raise TripleCheckError(
                "reviewer %r is not assigned to proposal %r"
                % (reviewer_id, proposal_id))
        if record["status"] != "under_review":
            raise TripleCheckError(
                "review of proposal %r is already %s"
                % (proposal_id, record["status"]))
        proposal = self.proposals.get(proposal_id)
        if check_results is None:
            check_results = _checks.run_all_checks(proposal)
        sandbox_run = None
        if sandbox_command is not None:
            sandbox_run = self.sandbox.run(
                kind="review_verify", command=list(sandbox_command),
                inputs=inputs or {}, agent_id=reviewer_id,
                case_id=proposal_id)
        verdict = {
            "reviewer": reviewer_id,
            "recorded_at": _now_iso(),
            "checks": list(check_results),
            "all_passed": _checks.all_passed(check_results),
            "sandbox_run_id": (sandbox_run or {}).get("run_id"),
            "sandbox_result": (sandbox_run or {}).get("result"),
        }
        record["verdicts"][reviewer_id] = verdict
        _atomic_write_json(self._review_record_path(proposal_id), record)
        return verdict

    # -- 4. human gate / 5. reject ------------------------------------------

    def finalize(self, proposal_id: str, actor: str, rationale: str) -> dict:
        """The human gate: approve after both independent verdicts.

        Requires both reviewers' verdicts recorded, every check in
        both verdicts passed, and the sandbox runs (where run) not
        failed. Records the exact-plan approval, then moves the
        proposal to ``approved``. Raises :class:`TripleCheckError`
        (or :class:`ApprovalError`) on any unmet condition — a
        proposal with a failed check cannot be approved.
        """
        record = self._load_review_record(proposal_id)
        proposal = self.proposals.get(proposal_id)
        missing = [r for r in record["reviewers"]
                   if r not in record["verdicts"]]
        if missing:
            raise TripleCheckError(
                "cannot finalize proposal %r: no verdict from %s"
                % (proposal_id, ", ".join(missing)))
        failed = []
        for reviewer, verdict in record["verdicts"].items():
            if not verdict["all_passed"]:
                failed.extend(
                    "%s:%s" % (reviewer, c.get("name"))
                    for c in verdict["checks"]
                    if c.get("result") != "pass")
            if verdict.get("sandbox_run_id") is not None \
                    and verdict.get("sandbox_result") != "pass":
                failed.append("%s:sandbox(%s)"
                              % (reviewer, verdict["sandbox_result"]))
        if failed:
            raise TripleCheckError(
                "cannot approve proposal %r: failed check(s): %s"
                % (proposal_id, ", ".join(failed)))
        all_checks = []
        for reviewer in record["reviewers"]:
            all_checks.extend(record["verdicts"][reviewer]["checks"])
        try:
            approval = self.approvals.record(
                proposal, record["reviewers"], all_checks, actor, rationale)
        except ApprovalError as exc:
            raise TripleCheckError(str(exc)) from None
        record["approval_id"] = approval["approval_id"]
        record["status"] = "approved"
        _atomic_write_json(self._review_record_path(proposal_id), record)
        self.proposals.transition(
            proposal_id, "approved", by=actor,
            note="approved under %s" % approval["approval_id"])
        issued = self.workspace.findings_path(proposal_id)
        _atomic_write_json(issued, {
            "proposal_id": proposal_id,
            "verdict": "approved",
            "approval": approval,
            "verdicts": record["verdicts"],
            "issued_at": _now_iso(),
        })
        return approval

    def reject(self, proposal_id: str, by: str, reason: str) -> dict:
        """Reject a proposal, with the reason written down.

        The failure goes back to the producer as a written record —
        never silently fixed. The proposal moves to ``rejected`` and
        the review record is closed.
        """
        if not reason or not str(reason).strip():
            raise TripleCheckError("a rejection needs a written reason")
        record = self._load_review_record(proposal_id)
        if record["status"] != "under_review":
            raise TripleCheckError(
                "cannot reject proposal %r: review is %s"
                % (proposal_id, record["status"]))
        record["status"] = "rejected"
        record["rejection"] = {"by": by, "reason": reason.strip(),
                               "at": _now_iso()}
        _atomic_write_json(self._review_record_path(proposal_id), record)
        updated = self.proposals.transition(
            proposal_id, "rejected", by=by,
            note="rejected: %s" % reason.strip())
        issued = self.workspace.findings_path(proposal_id)
        _atomic_write_json(issued, {
            "proposal_id": proposal_id,
            "verdict": "rejected",
            "reason": reason.strip(),
            "by": by,
            "verdicts": record["verdicts"],
            "issued_at": _now_iso(),
        })
        return updated

    # -- status --------------------------------------------------------------

    def status(self, proposal_id: str) -> dict:
        """Proposal + review record + approvals for one case."""
        proposal = self.proposals.get(proposal_id)
        if proposal is None:
            raise TripleCheckError("unknown proposal %r" % (proposal_id,))
        try:
            review_record = self._load_review_record(proposal_id)
        except TripleCheckError:
            review_record = None
        return {
            "proposal": proposal,
            "review": review_record,
            "approvals": self.approvals.list_for(proposal_id),
        }
