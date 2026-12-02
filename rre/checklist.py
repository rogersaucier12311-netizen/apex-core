"""Checklist runner for RRE v2.0.

Tracks phase completion, records findings per vector, and enforces the
one hard gate this module implements:

    A phase cannot be marked complete with empty findings — i.e. with
    zero findings recorded in that phase.

Plus one implied gate (decided, not corpus-stated — see README.md):
phase 6 is a re-run of phases 1-2, so it cannot be completed before
phases 1 and 2 are complete.

What is deliberately NOT a gate: per-vector coverage. The corpus never
states a rule like "every vector needs a finding before a phase
completes", so this module does not invent one. Instead, vector coverage
is computed and surfaced (status summary + report) so gaps are visible
and must be explained in the report's open-questions section. A phase
with findings on only 2 of its 45 vectors can complete — and the report
will say so in plain text.

Findings are atomic: one finding cites exactly one vector (a V-slot
V1-V45 or one of the 14 named families). Confidence is optional and
defaults to "unassessed" — the corpus specifies no confidence scale,
so the scale (high / medium / low / unassessed) is this module's
decision, and the report aggregates per vector conservatively (lowest
confidence among that vector's findings).
"""

import json
from datetime import datetime

from rre.phases import (
    CONFIDENCE_RANK,
    CONFIDENCES,
    PHASE_IDS,
    PHASES,
    is_vector,
)
from rre.plan import Plan

STATUS_NOT_STARTED = "not_started"
STATUS_IN_PROGRESS = "in_progress"
STATUS_COMPLETE = "complete"
STATUSES = (STATUS_NOT_STARTED, STATUS_IN_PROGRESS, STATUS_COMPLETE)


class PhaseIncompleteError(ValueError):
    """Raised when a phase cannot be marked complete."""


class Checklist(object):
    """Mutable run state: a Plan plus per-phase findings and status.

    Serialised as one JSON document (the "state file") so a run can be
    stopped and resumed: plan -> check -> report -> status all operate
    on the same file.
    """

    def __init__(self, plan):
        if not isinstance(plan, Plan):
            raise TypeError("plan must be a rre.plan.Plan")
        self.plan = plan
        self.phases = {
            pid: {"status": STATUS_NOT_STARTED, "findings": [], "completed_at": None}
            for pid in PHASE_IDS
        }
        self.open_questions = []  # [{text, phase, recorded_at}]
        self.sources_consulted = []  # [str]

    # -- findings ---------------------------------------------------------
    def add_finding(self, phase, vector, text, confidence="unassessed", source=None):
        """Record one finding for one vector in one phase."""
        phase = self._check_phase(phase)
        if not is_vector(vector):
            raise ValueError(
                "Unknown vector: %r (use V1-V45 or a named family)" % vector
            )
        if not text or not str(text).strip():
            raise ValueError("finding text must be non-empty")
        confidence = (confidence or "unassessed").strip().lower()
        if confidence not in CONFIDENCES:
            raise ValueError(
                "Bad confidence %r (use one of %s)" % (confidence, ", ".join(CONFIDENCES))
            )
        state = self.phases[phase]
        if state["status"] == STATUS_COMPLETE:
            raise ValueError(
                "Phase %d is already complete; findings cannot be added to it" % phase
            )
        finding = {
            "vector": vector.strip(),
            "text": str(text).strip(),
            "confidence": confidence,
            "source": (str(source).strip() if source else None),
            "recorded_at": datetime.now().isoformat(timespec="seconds"),
        }
        state["findings"].append(finding)
        if state["status"] == STATUS_NOT_STARTED:
            state["status"] = STATUS_IN_PROGRESS
        return finding

    # -- completion gate ---------------------------------------------------
    def complete_phase(self, phase):
        """Mark a phase complete. Enforces the empty-findings gate."""
        phase = self._check_phase(phase)
        state = self.phases[phase]
        if state["status"] == STATUS_COMPLETE:
            raise ValueError("Phase %d is already complete" % phase)
        if not state["findings"]:
            raise PhaseIncompleteError(
                "Phase %d (%s) cannot be completed: no findings recorded. "
                "Record at least one finding for a vector in this phase first."
                % (phase, self._phase_name(phase))
            )
        if phase == 6:
            for dep in (1, 2):
                if self.phases[dep]["status"] != STATUS_COMPLETE:
                    raise PhaseIncompleteError(
                        "Phase 6 re-runs phases 1-2, so phase %d must be complete "
                        "before phase 6 can be completed." % dep
                    )
        state["status"] = STATUS_COMPLETE
        state["completed_at"] = datetime.now().isoformat(timespec="seconds")
        return state

    # -- open questions / sources ------------------------------------------
    def add_question(self, text, phase=None):
        if not text or not str(text).strip():
            raise ValueError("question text must be non-empty")
        if phase is not None:
            phase = self._check_phase(phase)
        self.open_questions.append(
            {
                "text": str(text).strip(),
                "phase": phase,
                "recorded_at": datetime.now().isoformat(timespec="seconds"),
            }
        )
        return self.open_questions[-1]

    def add_source_consulted(self, source):
        if not source or not str(source).strip():
            raise ValueError("source must be a non-empty string")
        source = str(source).strip()
        if source not in self.sources_consulted:
            self.sources_consulted.append(source)
        return source

    # -- reads ---------------------------------------------------------------
    def coverage(self):
        """Per-vector finding counts across the whole run.

        Returns {vector: count} for every vector in the plan's coverage
        set (V-slots plus any named families selected), plus a
        "vectors_with_findings" / "vectors_total" summary.
        """
        counts = {v: 0 for v in self.plan.vectors}
        for state in self.phases.values():
            for f in state["findings"]:
                counts.setdefault(f["vector"], 0)
                counts[f["vector"]] += 1
        total = len(counts)
        covered = sum(1 for c in counts.values() if c > 0)
        return {"per_vector": counts, "vectors_with_findings": covered, "vectors_total": total}

    def uncovered_vectors(self):
        """Vectors in the plan's coverage set with zero findings."""
        cov = self.coverage()["per_vector"]
        return [v for v, c in cov.items() if c == 0]

    def status_summary(self):
        """One dict summarising the whole run (used by `status` + report)."""
        cov = self.coverage()
        return {
            "topic": self.plan.topic,
            "scope": self.plan.scope,
            "rre_version": self.plan.rre_version,
            "phases": {
                pid: {
                    "name": self._phase_name(pid),
                    "status": self.phases[pid]["status"],
                    "findings": len(self.phases[pid]["findings"]),
                    "completed_at": self.phases[pid]["completed_at"],
                }
                for pid in PHASE_IDS
            },
            "phases_complete": sum(
                1 for s in self.phases.values() if s["status"] == STATUS_COMPLETE
            ),
            "phases_total": len(PHASE_IDS),
            "findings_total": sum(len(s["findings"]) for s in self.phases.values()),
            "vectors_with_findings": cov["vectors_with_findings"],
            "vectors_total": cov["vectors_total"],
            "open_questions": len(self.open_questions),
            "sources_consulted": len(self.sources_consulted),
        }

    # -- serialisation -------------------------------------------------------
    def to_dict(self):
        return {
            "plan": self.plan.to_dict(),
            "phases": {str(pid): self.phases[pid] for pid in PHASE_IDS},
            "open_questions": list(self.open_questions),
            "sources_consulted": list(self.sources_consulted),
        }

    @classmethod
    def from_dict(cls, data):
        plan = Plan.from_dict(data["plan"])
        chk = cls(plan)
        for pid_s, state in data.get("phases", {}).items():
            pid = int(pid_s)
            if pid in chk.phases:
                chk.phases[pid] = {
                    "status": state.get("status", STATUS_NOT_STARTED),
                    "findings": list(state.get("findings", [])),
                    "completed_at": state.get("completed_at"),
                }
        chk.open_questions = list(data.get("open_questions", []))
        chk.sources_consulted = list(data.get("sources_consulted", []))
        return chk

    def save(self, path):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, indent=2, ensure_ascii=False)
            fh.write("\n")

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))

    # -- helpers ---------------------------------------------------------------
    @staticmethod
    def _check_phase(phase):
        try:
            phase = int(phase)
        except (TypeError, ValueError):
            raise ValueError("phase must be an integer 1-8, got %r" % (phase,))
        if phase not in PHASE_IDS:
            raise ValueError("phase must be 1-8, got %d" % phase)
        return phase

    @staticmethod
    def _phase_name(phase):
        for p in PHASES:
            if p["id"] == phase:
                return p["name"]
        return "Phase %d" % phase


def aggregate_confidence(findings):
    """Conservative per-vector confidence: the lowest rank present.

    Rank: unassessed 0 < low 1 < medium 2 < high 3. A vector with any
    unassessed finding aggregates to "unassessed" — the report must not
    claim confidence nobody recorded.
    """
    if not findings:
        return "unassessed"
    worst = min(CONFIDENCE_RANK[f.get("confidence", "unassessed")] for f in findings)
    for name, rank in CONFIDENCE_RANK.items():
        if rank == worst:
            return name
    return "unassessed"
