"""Review workspace layout + entry clearance (WF2-04, Batch 2).

Layout (Q5 design, worker-D §4.2, scoped to hardware review)::

    <review-root>/
      cases/<proposal-id>/     # one case dir per proposal under review
        snapshot/              # read-only copy of the submitted proposal
        report/                # reviewer verdicts + issued report
      hw/                      # HARDWARE sub-workspace (restricted)
        cases/<proposal-id>/   # hardware cases live here, not in cases/
      findings/                # issued review reports (producers: no access)
      sub/                     # restricted sub-workspace (review.restricted)
      registry/                # clearance DB (ClearanceRegistry file)
      sandboxes/               # T1 sandbox facility (runs/ + runs.jsonl)

Entry is clearance-checked, default-deny, through a
:class:`ClearanceRegistry`:

* entering the review workspace needs ``review.enter``;
* entering the hardware sub-workspace needs ``review.enter`` AND
  ``review.hw``;
* entering ``sub/`` needs ``review.enter`` AND ``review.restricted``.

Producers have no entry at all — they never enter Workspace B; a
proposal reaches review as a submitted record, never as a producer
walking in. The coordinator is the only party that moves a case
administratively (Q5 §4.5).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

AREAS = ("review", "hw", "sub")

_AREA_CLEARANCES = {
    "review": ("review.enter",),
    "hw": ("review.enter", "review.hw"),
    "sub": ("review.enter", "review.restricted"),
}


class WorkspaceError(Exception):
    """Base error for workspace operations."""


def create_layout(root) -> dict:
    """Create the review workspace directory layout under ``root``.

    Idempotent: existing directories are left alone. Returns the
    path map. Creates no files with content — only directories.
    """
    root = Path(root)
    paths = {
        "root": root,
        "cases": root / "cases",
        "hw": root / "hw",
        "hw_cases": root / "hw" / "cases",
        "findings": root / "findings",
        "sub": root / "sub",
        "registry": root / "registry",
        "sandboxes": root / "sandboxes",
    }
    for key in ("cases", "hw_cases", "findings", "sub", "registry",
                "sandboxes"):
        paths[key].mkdir(parents=True, exist_ok=True)
    return paths


class ReviewWorkspace:
    """A review workspace root with clearance-checked entry."""

    def __init__(self, root, clearance_registry=None):
        self.root = Path(root)
        self.paths = create_layout(self.root)
        self.clearance = clearance_registry

    # -- entry (clearance-checked, default deny) ----------------------

    def enter(self, agent_id, area="review") -> bool:
        """May ``agent_id`` enter ``area``?

        Returns True/False — entry is a check, not an exception.
        Default deny: no clearance registry attached, an unknown
        area, or a missing clearance row all deny.
        """
        if area not in _AREA_CLEARANCES:
            return False
        if self.clearance is None:
            return False
        needed = _AREA_CLEARANCES[area]
        return all(self.clearance.check(agent_id, c) for c in needed)

    def require_entry(self, agent_id, area="review") -> None:
        """Like :meth:`enter` but raises :class:`WorkspaceError` on
        denial, so callers that must have access fail loudly."""
        if not self.enter(agent_id, area):
            raise WorkspaceError(
                "entry denied: %r holds no clearance for area %r"
                " (needs %s)"
                % (agent_id, area,
                   ", ".join(_AREA_CLEARANCES.get(area, ())))) 

    # -- cases ------------------------------------------------------------

    def case_dir(self, proposal_id, hardware=True) -> Path:
        """The case directory for a proposal.

        Hardware cases live under ``hw/cases/``; non-hardware review
        cases under ``cases/``. The directory is created on demand.
        """
        base = self.paths["hw_cases"] if hardware else self.paths["cases"]
        case = base / proposal_id
        (case / "snapshot").mkdir(parents=True, exist_ok=True)
        (case / "report").mkdir(parents=True, exist_ok=True)
        return case

    def store_snapshot(self, proposal_id, proposal: dict,
                       hardware=True) -> Path:
        """Store a read-only snapshot of the submitted proposal in
        the case directory. Returns the snapshot path. The snapshot
        is the reviewer's input — the reviewer works from this copy,
        never from the producer's live record (Q6 §5.4, layer 2).
        """
        case = self.case_dir(proposal_id, hardware=hardware)
        snap = case / "snapshot" / "proposal.json"
        tmp = snap.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(proposal, sort_keys=True, indent=2,
                                ensure_ascii=False))
            fh.write("\n")
        os.replace(tmp, snap)
        os.chmod(snap, 0o444)
        return snap

    def findings_path(self, proposal_id) -> Path:
        """Where the issued review report for a case is written."""
        return self.paths["findings"] / ("%s.json" % proposal_id)
