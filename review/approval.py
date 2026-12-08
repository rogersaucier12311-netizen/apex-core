"""Approval records for hardware-change proposals (WF2-04, Batch 2).

An approval is an EXACT-PLAN record, following the handoff-core
discipline (``handoff-core/agios/approvals.py``: an approval binds
an exact plan digest, actor, and TTL; scores never grant
permission). An approval record names:

* the proposal id,
* the reviewer set (exactly two independent reviewers),
* the checks run and their results,
* the plan digest (SHA-256 of canonical JSON over proposal id +
  reviewer set + check outcomes),
* the approving human actor + rationale + timestamp.

Enforced in code, not just in prose:

* a proposal with a failed check CANNOT be approved — approval
  refuses when any check result is not ``pass``;
* a proposal with fewer or more than two reviewers cannot be
  approved — the triple-check needs exactly two independent
  reviewers plus the human gate;
* the proposer cannot be one of the reviewers (separation of
  duties);
* the approving actor cannot be one of the reviewers — the human
  gate is a third party, not a reviewer re-approving its own
  verdict;
* the proposal must be ``under_review`` at approval time.

An approval is a record, not an execution. It does not change any
hardware, and there is no executor attached to it in this batch —
approval of a hardware change means "reviewed and cleared to be
considered for application by a later, owner-approved step", never
"applied". The proposal status moves to ``approved`` only through
the orchestrator (``triple_check.py``), which calls this module
first and only then transitions the record.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import checks as _checks

APPROVAL_VERSION = "review-approval/0.1"
REQUIRED_REVIEWERS = 2


class ApprovalError(Exception):
    """Base error for approval operations."""


def now_iso() -> str:
    """UTC ISO-8601 timestamp with ``Z`` suffix."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def canonical_json(value) -> str:
    """Canonical JSON: sorted keys, tight separators, UTF-8 text."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def plan_digest(proposal_id: str, reviewer_ids, check_results) -> str:
    """SHA-256 digest of the exact plan being approved.

    Covers the proposal id, the reviewer set (sorted), and the
    check outcomes (name + result per check). Any change to any of
    those changes the digest — the approval binds to this exact
    plan, not to "the proposal in general".
    """
    plan = {
        "proposal_id": proposal_id,
        "reviewers": sorted(reviewer_ids),
        "checks": sorted(
            ({"name": c.get("name"), "result": c.get("result")}
             for c in check_results),
            key=lambda c: c.get("name")),
    }
    return hashlib.sha256(canonical_json(plan).encode("utf-8")).hexdigest()


def _atomic_write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(data, sort_keys=True, indent=2,
                            ensure_ascii=False))
        fh.write("\n")
    os.replace(tmp, path)


class ApprovalStore:
    """A JSON-file store of approval records (append-only list).

    Records are never deleted and never edited: a new approval is a
    new record. (A proposal approved twice — e.g. after re-review —
    carries two approval records; the latest governs.)
    """

    def __init__(self, path):
        self.path = Path(path)
        self._approvals: list[dict] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        with open(self.path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        self._approvals = list(data.get("approvals", []))

    def _persist(self) -> None:
        _atomic_write_json(self.path, {
            "approval_version": APPROVAL_VERSION,
            "approvals": self._approvals,
        })

    def record(self, proposal: dict, reviewer_ids, check_results,
               actor: str, rationale: str) -> dict:
        """Record an approval — or refuse it.

        Refuses (:class:`ApprovalError`) when:

        * the proposal is not ``under_review``;
        * the reviewer set is not exactly two distinct reviewers;
        * the proposer is among the reviewers;
        * the approving actor is among the reviewers;
        * actor or rationale is empty;
        * ANY check result is not ``pass`` — a proposal with a
          failed check cannot be approved, in code, not just in
          prose.
        """
        proposal_id = proposal.get("proposal_id")
        if proposal.get("status") != "under_review":
            raise ApprovalError(
                "cannot approve proposal %r in status %r — only an"
                " under_review proposal can be approved"
                % (proposal_id, proposal.get("status")))
        reviewers = list(reviewer_ids or [])
        if len(reviewers) != REQUIRED_REVIEWERS:
            raise ApprovalError(
                "approval needs exactly %d reviewers, got %d"
                % (REQUIRED_REVIEWERS, len(reviewers)))
        if len(set(reviewers)) != len(reviewers):
            raise ApprovalError(
                "reviewers must be distinct: %r" % (reviewers,))
        if proposal.get("submitted_by") in reviewers:
            raise ApprovalError(
                "separation of duties: proposer %r cannot be a reviewer"
                % proposal.get("submitted_by"))
        if not isinstance(actor, str) or not actor.strip():
            raise ApprovalError("approval needs a named human actor")
        if actor.strip() in reviewers:
            raise ApprovalError(
                "the approving actor %r cannot be one of the reviewers"
                " — the human gate is a third party" % actor.strip())
        if not isinstance(rationale, str) or not rationale.strip():
            raise ApprovalError("approval needs a rationale")
        if not _checks.all_passed(check_results):
            failed = [c.get("name") for c in (check_results or [])
                      if c.get("result") != "pass"]
            raise ApprovalError(
                "cannot approve proposal %r: %d check(s) failed (%s) —"
                " a proposal with a failed check cannot be approved"
                % (proposal_id, len(failed), ", ".join(failed)))
        record = {
            "approval_id": "appr-" + uuid.uuid4().hex[:16],
            "approval_version": APPROVAL_VERSION,
            "proposal_id": proposal_id,
            "reviewers": sorted(reviewers),
            "checks": list(check_results),
            "plan_digest": plan_digest(proposal_id, reviewers,
                                       check_results),
            "actor": actor.strip(),
            "rationale": rationale.strip(),
            "approved_at": now_iso(),
            "decision": "approved",
            "note": ("Approval is a record, not an execution. Nothing"
                     " is applied by this approval; application is a"
                     " separate, owner-approved step that does not"
                     " exist in this batch."),
        }
        self._approvals.append(record)
        self._persist()
        return dict(record)

    def get(self, approval_id: str) -> dict | None:
        """One approval record, or None when unknown."""
        for record in self._approvals:
            if record["approval_id"] == approval_id:
                return dict(record)
        return None

    def list_for(self, proposal_id: str) -> list:
        """All approval records for one proposal, oldest first."""
        return [dict(r) for r in self._approvals
                if r["proposal_id"] == proposal_id]

    def list_all(self) -> list:
        """All approval records, oldest first."""
        return [dict(r) for r in self._approvals]
