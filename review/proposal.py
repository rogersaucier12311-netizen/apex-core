"""Hardware-change proposal records (WF2-04, Batch 2).

A hardware-change proposal is a PROPOSAL ONLY. It describes a change
a producer (e.g. the ``hardware/`` optimizer, WF2-03) wants made to a
host; it never makes the change. There is deliberately no ``apply()``
path anywhere in this package — see ``review/__init__.py`` and the
design note ``HARDWARE_CHANGE_REVIEW_DESIGN_2026-12-08.md``.

Record shape (exact — the optimizer submits into this shape)::

    {"proposal_id": "hwc-<16 hex>",
     "change": str,            # what would change, in plain words
     "target_host": str,       # host the change would touch
     "rationale": str,         # why the change is wanted
     "expected_benefit": str,  # what it is expected to gain
     "risk": str,              # what could go wrong
     "rollback": str,          # how the change would be undone
     "research_refs": [str],   # sources the proposal rests on
     "status": "proposed"|"under_review"|"approved"|"rejected"
               |"applied-never-in-this-batch",
     "submitted_by": str,      # producer worker id
     "submitted_at": ISO-8601}

Status transitions only; records are never deleted. The
``applied-never-in-this-batch`` status exists in the vocabulary so
the state machine can name it, but no transition into it is ever
allowed in this batch — attempting one is refused, exactly like any
other illegal transition.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

REVIEW_VERSION = "review/0.1"

STATUSES = (
    "proposed",
    "under_review",
    "approved",
    "rejected",
    "applied-never-in-this-batch",
)

# Allowed transitions. Terminal states have no outgoing transitions.
# "applied-never-in-this-batch" has NO incoming transition in this
# batch: it is a status the vocabulary names, not a state a proposal
# can reach. That is the design decision, not an omission — see the
# design note.
ALLOWED_TRANSITIONS = {
    "proposed": {"under_review", "rejected"},
    "under_review": {"approved", "rejected"},
    "approved": set(),
    "rejected": set(),
    "applied-never-in-this-batch": set(),
}

_REQUIRED_TEXT_FIELDS = (
    "change", "target_host", "rationale", "expected_benefit",
    "risk", "rollback",
)


class ProposalError(Exception):
    """Base error for proposal records."""


class IllegalTransitionError(ProposalError):
    """A status transition that the state machine does not allow."""


def now_iso() -> str:
    """UTC ISO-8601 timestamp with ``Z`` suffix."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def new_proposal_id() -> str:
    """A fresh proposal id: ``hwc-`` + 16 hex chars."""
    return "hwc-" + uuid.uuid4().hex[:16]


def validate_proposal_fields(data: dict) -> dict:
    """Validate a proposal payload (without id/status/timestamps).

    Returns a normalised copy. Raises :class:`ProposalError` on
    anything missing or malformed. ``research_refs`` must be a
    non-empty list of non-empty strings — a hardware change with no
    cited source is not reviewable.
    """
    if not isinstance(data, dict):
        raise ProposalError("proposal must be an object, got %r"
                            % type(data).__name__)
    out = {}
    for field in _REQUIRED_TEXT_FIELDS:
        value = data.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ProposalError(
                "proposal field %r must be a non-empty string, got %r"
                % (field, value))
        out[field] = value.strip()
    refs = data.get("research_refs")
    if not isinstance(refs, list) or not refs:
        raise ProposalError(
            "proposal field 'research_refs' must be a non-empty list")
    cleaned = []
    for ref in refs:
        if not isinstance(ref, str) or not ref.strip():
            raise ProposalError(
                "research_refs entries must be non-empty strings, got %r"
                % (ref,))
        cleaned.append(ref.strip())
    out["research_refs"] = cleaned
    submitted_by = data.get("submitted_by")
    if not isinstance(submitted_by, str) or not submitted_by.strip():
        raise ProposalError(
            "proposal field 'submitted_by' must be a non-empty string")
    out["submitted_by"] = submitted_by.strip()
    return out


def new_proposal(data: dict, proposal_id: str | None = None) -> dict:
    """Build a fresh proposal record in status ``proposed``."""
    fields = validate_proposal_fields(data)
    record = {
        "proposal_id": proposal_id or new_proposal_id(),
        "status": "proposed",
        "submitted_at": now_iso(),
        "history": [{
            "from": None, "to": "proposed",
            "at": now_iso(), "by": fields["submitted_by"],
            "note": "submitted",
        }],
    }
    record.update(fields)
    return record


def transition(record: dict, new_status: str, by: str,
               note: str = "") -> dict:
    """Move a proposal record to ``new_status``.

    Returns a new dict (the input is not mutated). Raises
    :class:`IllegalTransitionError` for any disallowed move,
    including any move into ``applied-never-in-this-batch`` — that
    status is unreachable in this batch by design.
    """
    if new_status not in STATUSES:
        raise IllegalTransitionError(
            "unknown status %r (known: %s)" % (new_status, ", ".join(STATUSES)))
    current = record.get("status")
    if new_status == "applied-never-in-this-batch":
        raise IllegalTransitionError(
            "transition %r -> %r is refused: nothing is applied in this"
            " batch — there is no apply path, by design"
            % (current, new_status))
    if new_status not in ALLOWED_TRANSITIONS.get(current, set()):
        raise IllegalTransitionError(
            "illegal transition %r -> %r (allowed from %r: %s)"
            % (current, new_status, current,
               sorted(ALLOWED_TRANSITIONS.get(current, set())) or "none"))
    if not isinstance(by, str) or not by.strip():
        raise ProposalError("a transition needs a named actor")
    updated = dict(record)
    updated["status"] = new_status
    history = list(record.get("history") or [])
    history.append({"from": current, "to": new_status,
                    "at": now_iso(), "by": by.strip(),
                    "note": note or ""})
    updated["history"] = history
    return updated


def _atomic_write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(data, sort_keys=True, indent=2,
                            ensure_ascii=False))
        fh.write("\n")
    os.replace(tmp, path)


class ProposalStore:
    """A JSON-file store of proposal records.

    One file, all proposals, atomic rewrite on every change.
    Status transitions only — there is no delete method, and none
    will be added in this batch: a rejected proposal stays rejected
    in the record.
    """

    def __init__(self, path):
        self.path = Path(path)
        self._proposals: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        with open(self.path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        for record in data.get("proposals", []):
            self._proposals[record["proposal_id"]] = record

    def _persist(self) -> None:
        _atomic_write_json(self.path, {
            "review_version": REVIEW_VERSION,
            "proposals": [self._proposals[k]
                          for k in sorted(self._proposals)],
        })

    def submit(self, data: dict, proposal_id: str | None = None) -> dict:
        """Store a new proposal in status ``proposed``."""
        record = new_proposal(data, proposal_id=proposal_id)
        if record["proposal_id"] in self._proposals:
            raise ProposalError(
                "proposal %r already exists — proposals are never"
                " overwritten" % record["proposal_id"])
        self._proposals[record["proposal_id"]] = record
        self._persist()
        return dict(record)

    def get(self, proposal_id: str) -> dict | None:
        """One proposal record, or None when unknown."""
        record = self._proposals.get(proposal_id)
        return dict(record) if record is not None else None

    def transition(self, proposal_id: str, new_status: str, by: str,
                   note: str = "") -> dict:
        """Apply a status transition (validated by :func:`transition`).

        Raises :class:`ProposalError` for an unknown id and
        :class:`IllegalTransitionError` for a disallowed move.
        """
        record = self._proposals.get(proposal_id)
        if record is None:
            raise ProposalError("unknown proposal %r" % (proposal_id,))
        updated = transition(record, new_status, by, note)
        self._proposals[proposal_id] = updated
        self._persist()
        return dict(updated)

    def list(self, status: str | None = None) -> list:
        """All proposals, optionally filtered by status, in id order."""
        if status is not None and status not in STATUSES:
            raise ProposalError("unknown status %r" % (status,))
        records = [dict(r) for r in self._proposals.values()]
        records.sort(key=lambda r: r["proposal_id"])
        if status is not None:
            records = [r for r in records if r["status"] == status]
        return records
