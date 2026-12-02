"""Simulation engine v1 — AGIOS V1 build, piece D.

A first REAL simulation engine, built from scratch. The corpus has no
usable one: the shed RF calculator is real code but broken (crashes, and
its FSPL formula applies the km/MHz constant to metres, ~60 dB too lossy)
and narrow (RF link budgets only); the Recursive Simulation Engine (FILE
38) is spec-only prose + a prompt with no code; R-08 PART 15 is policy and
schema only. This module implements the RSE's formulas and R-08 PART 15's
branch model as runnable stdlib-only Python.

Design inputs (SOURCED — see README.md for exact corpus locations):
  * RSE branch score: SCORE = 0.30*Performance + 0.25*Stability
    + 0.20*Efficiency + 0.15*Scalability + 0.10*Risk   (FILE 38, section 3)
  * RSE confidence: CONFIDENCE = 0.40*Accuracy + 0.25*Consistency
    + 0.20*Completeness + 0.15*Novelty, with the 90/70/50/30 bands
    (FILE 38, section 6)
  * RSE anomaly taxonomy (section 4) and error-reversion protocol
    (section 5); branch tree limits max depth 10, branching factor 2-4
    (section 3)
  * R-08 PART 15 branch model: branch_id, parent_branch_id,
    parameter_delta (limit 0.03, configurable), assumptions, outputs,
    confidence, anomaly_state (NONE | DETECTED | RETRACTED),
    termination_state (RUNNING | COMPLETED | FAILED | RETRACTED)
  * R-08 PART 15 hard boundary: simulation output may create a plan
    candidate or recommendation ONLY — never execution commands,
    connector calls, listings, purchases, transfers, messages, or
    external state changes.

HARD POLICY (enforced in code, not just documented):
  * There is no execution path in this module: no subprocess, no shell,
    no eval, no run hook, no connector call. The result types
    (PlanCandidate, SimulationRun) carry no execution-shaped fields.
  * attach_execution_command() ALWAYS refuses: it raises
    ExecutionRefusedError and records the refusal (redacted — only a
    hash of the attempt is stored, never the command text).
  * assert_plan_candidate_only() walks any result object and raises if
    an execution-shaped key or command-like string is present.

DESIGNED (not sourced) — the source gives no rule for these, so the
choice is recorded here and in the README, not presented as corpus
material:
  * Scenario deltas are RELATIVE fractions of the factor value
    (e.g. +0.03 = +3% of the current value), bounded by the R-08 0.03
    limit. The source states the 0.03 limit but never states its scale;
    a relative fraction is the only interpretation that makes the limit
    meaningful on 0-100 factors.
  * The RSE branch-score formula is implemented VERBATIM, including its
    "+ 0.10*Risk" term. The source never states the sign convention for
    the Risk term (risk level, where higher is worse, or a risk-handling
    score, where higher is better). Implemented as written; flagged as
    open question C-742 (candidate) in the README. Do not "fix" the sign
    without Roger's ruling — silently changing a sourced formula would
    be worse than carrying the ambiguity openly.
  * The RSE gives no numeric rule for RISK = f(Complexity, Dependencies,
    Impact, Failure_Probability) — no weights, no mapping to levels.
    So v1 takes risk_level (Critical/High/Medium/Low, with the RSE's
    STOP/REVIEW/MONITOR/PROCEED actions) as a caller-supplied input and
    does NOT invent a risk formula.
  * Reversion in v1 is a state transition, not a real rollback: a
    retracted branch records reverted_to = its parent branch id (the
    last known good state) and is excluded from recommendations. There
    is no executed state to roll back, because nothing here executes.
  * Branch eligibility for recommendation: a branch is ineligible when
    terminated FAILED/RETRACTED, anomaly RETRACTED, or risk Critical
    (RSE: Critical = STOP, redesign). Ineligible branches stay in the
    ranking with their reason recorded — per R-08 PART 16, no failed
    branch silently disappears.

Terminology (R-08 PART 15): this classical engine is described as
"quantum-inspired parallel simulation". The word "quantum" alone is
never used for it. An actual quantum backend is refused in v1
(default future; no approved backend connector exists).
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
from dataclasses import dataclass, field

__all__ = [
    "ExecutionRefusedError",
    "BranchFactors",
    "ConfidenceEvidence",
    "Branch",
    "Scenario",
    "PlanCandidate",
    "AnomalyRecord",
    "SimulationRun",
    "branch_score",
    "confidence_score",
    "confidence_band",
    "rank_branches",
    "assert_plan_candidate_only",
    "attach_execution_command",
    "refuse_execution",
]

# ---------------------------------------------------------------------------
# Sourced constants — RSE FILE 38
# ---------------------------------------------------------------------------

# FILE 38 section 3: SCORE = (Performance x 0.30) + (Stability x 0.25)
#   + (Efficiency x 0.20) + (Scalability x 0.15) + (Risk x 0.10).
BRANCH_SCORE_WEIGHTS = {
    "performance": 0.30,
    "stability": 0.25,
    "efficiency": 0.20,
    "scalability": 0.15,
    "risk": 0.10,
}

# FILE 38 section 6: CONFIDENCE = f(Accuracy, Consistency, Completeness,
# Novelty); weights Accuracy 0.40, Consistency 0.25, Completeness 0.20,
# Novelty 0.15.
CONFIDENCE_WEIGHTS = {
    "accuracy": 0.40,
    "consistency": 0.25,
    "completeness": 0.20,
    "novelty": 0.15,
}

# FILE 38 section 6 bands: 90-100 very high (proceed immediately);
# 70-89 high (minor review); 50-69 medium (review required);
# 30-49 low (significant review); 0-29 very low (do not proceed).
CONFIDENCE_BANDS = (
    (90.0, "very_high", "proceed immediately"),
    (70.0, "high", "minor review"),
    (50.0, "medium", "review required"),
    (30.0, "low", "significant review"),
    (0.0, "very_low", "do not proceed"),
)

# FILE 38 section 6 risk levels: Critical (STOP - redesign),
# High (REVIEW), Medium (MONITOR), Low (PROCEED).
RISK_LEVELS = {
    "critical": "STOP - redesign",
    "high": "REVIEW",
    "medium": "MONITOR",
    "low": "PROCEED",
}

# FILE 38 section 4 anomaly types.
ANOMALY_TYPES = (
    "unexpected_outcome",
    "pathological_behavior",
    "resource_exhaustion",
    "hallucination",
)
ANOMALY_SEVERITIES = ("low", "medium", "high", "critical")

# FILE 38 section 3 tree limits: max depth 10; branching factor 2-4.
MAX_DEPTH = 10
MAX_BRANCHING_FACTOR = 4

# R-08 PART 15 branch states.
ANOMALY_STATES = ("NONE", "DETECTED", "RETRACTED")
TERMINATION_STATES = ("RUNNING", "COMPLETED", "FAILED", "RETRACTED")

# R-08 PART 15: the processed layer says "12 allowed" classical
# backends but enumerates 13 names (L1_DRV_B012.md:1321). v1 accepts
# all 13 enumerated names and carries the count discrepancy — see
# README. Quantum-inspired: 6 allowed, but the processed layer never
# enumerates their names, so v1 accepts the kind with its required
# label and records no backend names it cannot source.
CLASSICAL_BACKENDS = (
    "deterministic_scenario_analysis",
    "monte_carlo",
    "bootstrap_resampling",
    "sensitivity_sweep",
    "discrete_event_simulation",
    "agent_based_simulation",
    "graph_search",
    "dynamic_programming",
    "integer_programming",
    "evolutionary_optimization",
    "multiprocessing",
    "distributed_workers",
    "gpu_vectorized_computation",
)
# R-08 PART 15: 12 classical backends are claimed in the processed
# layer, but 13 names are enumerated (see the list below) — the count
# discrepancy is carried, not resolved (see README).
QUANTUM_INSPIRED_LABEL = "quantum_inspired_classical_computation"

# Public label for this classical engine, per the R-08 PART 15
# terminology rule.
SIMULATION_KIND_LABEL = "quantum-inspired parallel simulation"

# ---------------------------------------------------------------------------
# Hard policy: plan candidates only, never execution
# ---------------------------------------------------------------------------

class ExecutionRefusedError(Exception):
    """Raised whenever execution is attempted through the simulation
    engine. Simulation output may create plan candidates only (R-08
    PART 15 hard boundary)."""


# Keys that must never appear in any simulation result object. These are
# the execution-shaped outputs R-08 PART 15 forbids: execution commands,
# connector calls, listings, purchases, transfers, messages, external
# state changes.
FORBIDDEN_RESULT_KEYS = frozenset({
    "execution_command",
    "command",
    "shell_command",
    "shell",
    "subprocess",
    "run_command",
    "exec",
    "connector_call",
    "listing",
    "purchase",
    "transfer",
    "send_message",
    "message_send",
    "external_state_change",
    "state_change",
    "execute",
})

# Command-like string values: a leading shell/program token. Checked
# against string values inside result objects only.
_COMMAND_PATTERN = re.compile(
    r"^\s*(rm|curl|wget|sudo|bash|sh|python3?|chmod|chown|kill|docker|"
    r"kubectl|systemctl|nc|ncat|ssh|scp|rsync|tar|zip|unzip|pip3?|"
    r"apt|node|npm|git|systemd-run|nohup)\b",
    re.IGNORECASE,
)


def assert_plan_candidate_only(obj, _path="$"):
    """Walk a result object and raise ExecutionRefusedError if anything
    execution-shaped is found: a forbidden key, or a string value that
    looks like a shell/program command. Plan candidates only — this is
    the structural half of the R-08 PART 15 hard boundary."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in FORBIDDEN_RESULT_KEYS:
                raise ExecutionRefusedError(
                    "forbidden execution-shaped key in simulation "
                    "result: %r at %s" % (key, _path)
                )
            assert_plan_candidate_only(value, _path + "." + str(key))
    elif isinstance(obj, (list, tuple)):
        for i, value in enumerate(obj):
            assert_plan_candidate_only(value, "%s[%d]" % (_path, i))
    elif isinstance(obj, str):
        if _COMMAND_PATTERN.match(obj):
            raise ExecutionRefusedError(
                "command-like string in simulation result at %s: %r"
                % (_path, obj[:80])
            )
    return True


def refuse_execution(refusal_log, attempted_kind, attempted_text=""):
    """Record a refused execution attempt and raise. The attempted text
    is never stored verbatim — only a SHA-256 prefix, so a hostile or
    mistaken command string is not echoed into stored records."""
    digest = hashlib.sha256(attempted_text.encode("utf-8")).hexdigest()[:16]
    record = {
        "refused": True,
        "attempted_kind": attempted_kind,
        "attempt_sha256_prefix": digest,
        "reason": (
            "simulation output may create plan candidates only; "
            "never execution commands (R-08 PART 15 hard boundary)"
        ),
    }
    if refusal_log is not None:
        refusal_log.append(record)
    raise ExecutionRefusedError(
        "refused %s: simulation output may create plan candidates "
        "only, never execution commands" % attempted_kind
    )


def attach_execution_command(candidate, command, refusal_log=None):
    """Attempting to attach an execution command to a simulation result
    is refused: raises ExecutionRefusedError and logs the refusal.
    There is no code path in this module that attaches, stores, or runs
    an execution command — this function exists so the refusal is
    explicit and testable."""
    return refuse_execution(
        refusal_log, "attach_execution_command", str(command)
    )


# ---------------------------------------------------------------------------
# Scoring — RSE FILE 38 formulas, verbatim
# ---------------------------------------------------------------------------

def _check_0_100(name, value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError("%s must be a number, got %r" % (name, value))
    value = float(value)
    if not (0.0 <= value <= 100.0):
        raise ValueError("%s must be in [0, 100], got %r" % (name, value))
    return value


@dataclass(frozen=True)
class BranchFactors:
    """The five RSE branch-score factors, each 0-100 (FILE 38 section 3).
    `risk` is the spec's own Risk term, carried verbatim — see the module
    docstring on the unspecified sign convention (open question C-742)."""
    performance: float
    stability: float
    efficiency: float
    scalability: float
    risk: float

    def __post_init__(self):
        for name in ("performance", "stability", "efficiency",
                     "scalability", "risk"):
            object.__setattr__(
                self, name, _check_0_100(name, getattr(self, name)))

    def as_dict(self):
        return {
            "performance": self.performance,
            "stability": self.stability,
            "efficiency": self.efficiency,
            "scalability": self.scalability,
            "risk": self.risk,
        }


@dataclass(frozen=True)
class ConfidenceEvidence:
    """The four RSE confidence inputs, each 0-100 (FILE 38 section 6).
    Higher values mean stronger evidence on that axis."""
    accuracy: float
    consistency: float
    completeness: float
    novelty: float

    def __post_init__(self):
        for name in ("accuracy", "consistency", "completeness", "novelty"):
            object.__setattr__(
                self, name, _check_0_100(name, getattr(self, name)))

    def as_dict(self):
        return {
            "accuracy": self.accuracy,
            "consistency": self.consistency,
            "completeness": self.completeness,
            "novelty": self.novelty,
        }


def branch_score(factors):
    """RSE branch score, verbatim (FILE 38 section 3):
    SCORE = 0.30*Performance + 0.25*Stability + 0.20*Efficiency
          + 0.15*Scalability + 0.10*Risk. Result in [0, 100]."""
    if isinstance(factors, BranchFactors):
        factors = factors.as_dict()
    total = 0.0
    for name, weight in BRANCH_SCORE_WEIGHTS.items():
        total += weight * _check_0_100(name, factors[name])
    return round(total, 6)


def confidence_score(evidence):
    """RSE confidence, verbatim (FILE 38 section 6):
    CONFIDENCE = 0.40*Accuracy + 0.25*Consistency
               + 0.20*Completeness + 0.15*Novelty. Result in [0, 100]."""
    if isinstance(evidence, ConfidenceEvidence):
        evidence = evidence.as_dict()
    total = 0.0
    for name, weight in CONFIDENCE_WEIGHTS.items():
        total += weight * _check_0_100(name, evidence[name])
    return round(total, 6)


def confidence_band(value):
    """RSE confidence band (FILE 38 section 6). Returns
    (band_name, guidance). Bands: >=90 very_high, >=70 high,
    >=50 medium, >=30 low, else very_low."""
    value = _check_0_100("confidence", value)
    for threshold, name, guidance in CONFIDENCE_BANDS:
        if value >= threshold:
            return name, guidance
    raise AssertionError("unreachable")  # pragma: no cover


# ---------------------------------------------------------------------------
# Branches — R-08 PART 15 branch model
# ---------------------------------------------------------------------------

@dataclass
class Branch:
    """One simulation branch (R-08 PART 15 branch contract).
    branch_id, parent_branch_id, parameter_delta (limit 0.03),
    assumptions, outputs, confidence, anomaly_state, termination_state.
    `factors` and `evidence` are the RSE scoring inputs; `risk_level`
    is the RSE risk level (Critical/High/Medium/Low) supplied by the
    caller — v1 invents no risk formula, the RSE gives no numeric rule
    for RISK = f(Complexity, Dependencies, Impact, Failure_Probability).
    `depth` and `children` enforce the RSE tree limits (max depth 10,
    branching factor <= 4)."""
    branch_id: str
    parent_branch_id: str | None
    parameter_delta: float
    factors: BranchFactors
    evidence: ConfidenceEvidence
    assumptions: tuple = ()
    risk_level: str = "low"
    outputs: dict = field(default_factory=dict)
    anomaly_state: str = "NONE"
    termination_state: str = "RUNNING"
    depth: int = 0

    def __post_init__(self):
        if not self.branch_id or not isinstance(self.branch_id, str):
            raise ValueError("branch_id must be a non-empty string")
        if self.parent_branch_id is not None and not isinstance(
                self.parent_branch_id, str):
            raise ValueError("parent_branch_id must be a string or None")
        if not isinstance(self.parameter_delta, (int, float)):
            raise ValueError("parameter_delta must be a number")
        if self.risk_level.lower() not in RISK_LEVELS:
            raise ValueError(
                "risk_level must be one of %s, got %r"
                % (sorted(RISK_LEVELS), self.risk_level))
        self.risk_level = self.risk_level.lower()
        if self.anomaly_state not in ANOMALY_STATES:
            raise ValueError(
                "anomaly_state must be one of %s" % (ANOMALY_STATES,))
        if self.termination_state not in TERMINATION_STATES:
            raise ValueError(
                "termination_state must be one of %s"
                % (TERMINATION_STATES,))
        if not isinstance(self.depth, int) or self.depth < 0:
            raise ValueError("depth must be a non-negative integer")
        self.assumptions = tuple(str(a) for a in self.assumptions)
        # Assumptions are plan text, not commands: scan them now.
        assert_plan_candidate_only({"assumptions": list(self.assumptions)})

    @property
    def score(self):
        return branch_score(self.factors)

    @property
    def confidence(self):
        return confidence_score(self.evidence)

    @property
    def confidence_band_name(self):
        return confidence_band(self.confidence)[0]

    def to_dict(self):
        data = {
            "branch_id": self.branch_id,
            "parent_branch_id": self.parent_branch_id,
            "parameter_delta": self.parameter_delta,
            "depth": self.depth,
            "factors": self.factors.as_dict(),
            "score": self.score,
            "evidence": self.evidence.as_dict(),
            "confidence": self.confidence,
            "confidence_band": self.confidence_band_name,
            "risk_level": self.risk_level,
            "risk_action": RISK_LEVELS[self.risk_level],
            "assumptions": list(self.assumptions),
            "outputs": dict(self.outputs),
            "anomaly_state": self.anomaly_state,
            "termination_state": self.termination_state,
        }
        assert_plan_candidate_only(data)
        return data


@dataclass(frozen=True)
class Scenario:
    """A what-if scenario: named relative perturbations of branch
    factors. Each delta is a RELATIVE fraction (DESIGNED interpretation
    of the R-08 0.03 limit — see module docstring): +0.03 means +3% of
    the factor's current value. Every |delta| must be <= the engine's
    delta limit (default 0.03)."""
    name: str
    deltas: tuple  # tuple of (factor_name, delta) pairs

    def __post_init__(self):
        if not self.name:
            raise ValueError("scenario name must be non-empty")
        cleaned = []
        for item in self.deltas:
            factor, delta = item
            if factor not in BRANCH_SCORE_WEIGHTS:
                raise ValueError(
                    "unknown factor %r; must be one of %s"
                    % (factor, sorted(BRANCH_SCORE_WEIGHTS)))
            if not isinstance(delta, (int, float)):
                raise ValueError("delta for %s must be a number" % factor)
            cleaned.append((factor, float(delta)))
        object.__setattr__(self, "deltas", tuple(cleaned))

    def as_dict(self):
        return {"name": self.name, "deltas": dict(self.deltas)}


def apply_scenario(factors, scenario, delta_limit=0.03):
    """Apply a scenario's relative deltas to a BranchFactors, returning
    new factors. Any |delta| > delta_limit is rejected (R-08 PART 15
    parameter_delta limit 0.03, configurable). Results are clamped to
    [0, 100]."""
    if isinstance(factors, BranchFactors):
        values = factors.as_dict()
    else:
        values = dict(factors)
    for factor, delta in scenario.deltas:
        if abs(delta) > delta_limit:
            raise ValueError(
                "scenario %r delta for %s is %r, over the limit %r "
                "(R-08 PART 15 parameter_delta limit)"
                % (scenario.name, factor, delta, delta_limit))
        values[factor] = min(
            100.0, max(0.0, values[factor] * (1.0 + delta)))
    return BranchFactors(**values)


@dataclass
class AnomalyRecord:
    """One anomaly, RSE section 4 taxonomy + R-08 PART 15 states.
    severity critical, or type hallucination, retracts the branch
    (RSE section 5: hallucination is immediately reverted; critical
    anomalies trigger reversion)."""
    branch_id: str
    anomaly_type: str
    severity: str
    detail: str
    action: str
    reverted_to: str | None = None

    def to_dict(self):
        return {
            "branch_id": self.branch_id,
            "anomaly_type": self.anomaly_type,
            "severity": self.severity,
            "detail": self.detail,
            "action": self.action,
            "reverted_to": self.reverted_to,
        }


@dataclass(frozen=True)
class PlanCandidate:
    """The ONLY output type of a simulation run (R-08 PART 15 hard
    boundary). A plan candidate or recommendation — never an execution
    command. Frozen: no field can be added or changed after creation,
    and there is no execution-shaped field to fill. Any attempt to
    attach execution behaviour must go through attach_execution_command,
    which refuses."""
    branch_id: str
    score: float
    confidence: float
    confidence_band: str
    risk_level: str
    recommendation: str
    assumptions: tuple
    scenario_summary: dict
    rationale: str

    def __post_init__(self):
        assert_plan_candidate_only(self.to_dict())

    def to_dict(self):
        data = {
            "type": "plan_candidate",
            "branch_id": self.branch_id,
            "score": self.score,
            "confidence": self.confidence,
            "confidence_band": self.confidence_band,
            "risk_level": self.risk_level,
            "recommendation": self.recommendation,
            "assumptions": list(self.assumptions),
            "scenario_summary": dict(self.scenario_summary),
            "rationale": self.rationale,
        }
        assert_plan_candidate_only(data)
        return data


# ---------------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------------

def rank_branches(branches):
    """Rank branches by RSE score (desc), tie-broken by confidence
    (desc), then branch_id (deterministic). Returns a list of dicts, one
    per branch, each with `eligible` and, when ineligible, `reason`.
    Ineligible: termination FAILED/RETRACTED, anomaly RETRACTED, or
    risk Critical (RSE: Critical = STOP, redesign). Ineligible branches
    stay in the ranking with their reason — per R-08 PART 16, no failed
    branch silently disappears."""
    rows = []
    for branch in branches:
        reason = None
        if branch.termination_state in ("FAILED", "RETRACTED"):
            reason = "termination_state=%s" % branch.termination_state
        elif branch.anomaly_state == "RETRACTED":
            reason = "anomaly_state=RETRACTED"
        elif branch.risk_level == "critical":
            reason = "risk_level=critical (STOP - redesign)"
        rows.append({
            "branch": branch,
            "score": branch.score,
            "confidence": branch.confidence,
            "confidence_band": branch.confidence_band_name,
            "eligible": reason is None,
            "ineligibility_reason": reason,
        })
    rows.sort(key=lambda r: (-r["score"], -r["confidence"],
                             r["branch"].branch_id))
    return rows


def recommendations_from_ranking(ranking):
    """Build PlanCandidates for the eligible branches in ranking order.
    The recommendation text is composed from sourced vocabulary only:
    the RSE confidence-band guidance plus the RSE risk action."""
    candidates = []
    for row in ranking:
        if not row["eligible"]:
            continue
        branch = row["branch"]
        _, guidance = confidence_band(row["confidence"])
        recommendation = (
            "candidate plan from branch %s: score %.2f, confidence %.2f "
            "(%s — %s), risk %s (%s)"
            % (branch.branch_id, row["score"], row["confidence"],
               row["confidence_band"], guidance, branch.risk_level,
               RISK_LEVELS[branch.risk_level])
        )
        rationale = (
            "Ranked by RSE branch score (FILE 38 section 3); confidence "
            "by RSE weights (FILE 38 section 6). Branch assumptions: %s."
            % ("; ".join(branch.assumptions) if branch.assumptions
               else "none recorded")
        )
        candidates.append(PlanCandidate(
            branch_id=branch.branch_id,
            score=row["score"],
            confidence=row["confidence"],
            confidence_band=row["confidence_band"],
            risk_level=branch.risk_level,
            recommendation=recommendation,
            assumptions=branch.assumptions,
            scenario_summary={},
            rationale=rationale,
        ))
    return candidates


# ---------------------------------------------------------------------------
# Backend validation — R-08 PART 15
# ---------------------------------------------------------------------------

def validate_backend(kind, backend=None):
    """Validate a simulation backend per R-08 PART 15.
    kind "classical": backend must be one of the 12 allowed; the run is
    labelled "quantum-inspired parallel simulation" (terminology rule).
    kind "quantum-inspired": allowed, experimental, must carry the
    required label quantum_inspired_classical_computation; no backend
    names are sourced for the 6, so none are enumerated here.
    kind "quantum": REFUSED in v1 — actual quantum is default-future
    and requires an approved backend connector, recorded identity,
    execution receipt, circuit/program hash, policy allowance and
    reproducibility, none of which exists. Returns a backend record."""
    kind = kind.lower()
    if kind == "classical":
        if backend is None:
            backend = "deterministic_scenario_analysis"
        if backend not in CLASSICAL_BACKENDS:
            raise ValueError(
                "unknown classical backend %r; allowed: %s"
                % (backend, ", ".join(CLASSICAL_BACKENDS)))
        return {
            "kind": "classical",
            "backend": backend,
            "label": SIMULATION_KIND_LABEL,
            "status": "approved_for_local_prototyping",
        }
    if kind == "quantum-inspired":
        return {
            "kind": "quantum-inspired",
            "backend": backend,
            "label": QUANTUM_INSPIRED_LABEL,
            "status": "experimental",
        }
    if kind == "quantum":
        raise ValueError(
            "actual quantum backend refused in v1: R-08 PART 15 default "
            "is future; it requires an approved backend connector, "
            "recorded identity, execution receipt, circuit/program hash, "
            "policy allowance and reproducibility, none of which exists")
    raise ValueError(
        "unknown backend kind %r; must be classical, quantum-inspired "
        "or quantum" % kind)


# ---------------------------------------------------------------------------
# Simulation run
# ---------------------------------------------------------------------------

class SimulationRun:
    """One deterministic simulation run: a branch tree, scenarios run
    against it with a fixed seed, a ranking, and plan candidates as the
    only output. No execution path exists on this object."""

    def __init__(self, seed, backend_kind="classical", backend=None,
                 delta_limit=0.03, name="simulation"):
        if not isinstance(seed, int):
            raise ValueError("seed must be an integer")
        if not (0.0 < delta_limit <= 1.0):
            raise ValueError("delta_limit must be in (0, 1]")
        self.name = str(name)
        self.seed = seed
        self.delta_limit = float(delta_limit)
        self.backend = validate_backend(backend_kind, backend)
        self.branches = {}
        self.scenarios = []
        self.anomalies = []
        self.refusals = []
        self._scenario_results = {}
        digest = hashlib.sha256(json.dumps(
            {"name": self.name, "seed": seed,
             "backend": self.backend,
             "delta_limit": self.delta_limit},
            sort_keys=True).encode("utf-8")).hexdigest()[:16]
        self.run_id = "sim_" + digest

    # -- branches ------------------------------------------------------

    def add_branch(self, branch):
        """Add a branch, enforcing the RSE tree limits and the R-08
        parameter_delta limit: |parameter_delta| <= delta_limit;
        parent must exist; depth <= 10; a parent may have at most 4
        children (branching factor 2-4)."""
        if branch.branch_id in self.branches:
            raise ValueError(
                "duplicate branch_id %r" % branch.branch_id)
        if abs(branch.parameter_delta) > self.delta_limit:
            raise ValueError(
                "branch %r parameter_delta %r over the limit %r "
                "(R-08 PART 15)"
                % (branch.branch_id, branch.parameter_delta,
                   self.delta_limit))
        if branch.parent_branch_id is not None:
            parent = self.branches.get(branch.parent_branch_id)
            if parent is None:
                raise ValueError(
                    "parent branch %r does not exist"
                    % branch.parent_branch_id)
            if branch.depth != parent.depth + 1:
                raise ValueError(
                    "branch %r depth %d must be parent depth + 1 (%d)"
                    % (branch.branch_id, branch.depth, parent.depth + 1))
            siblings = [b for b in self.branches.values()
                        if b.parent_branch_id == branch.parent_branch_id]
            if len(siblings) >= MAX_BRANCHING_FACTOR:
                raise ValueError(
                    "parent %r already has %d children (RSE branching "
                    "factor limit %d)"
                    % (branch.parent_branch_id, len(siblings),
                       MAX_BRANCHING_FACTOR))
        elif branch.depth != 0:
            raise ValueError("root branch depth must be 0")
        if branch.depth > MAX_DEPTH:
            raise ValueError(
                "branch %r depth %d over the RSE max depth %d"
                % (branch.branch_id, branch.depth, MAX_DEPTH))
        self.branches[branch.branch_id] = branch
        return branch

    def child_branch(self, parent_id, branch_id, parameter_delta,
                     factors, evidence, assumptions=(), risk_level="low"):
        """Convenience: build a child branch of `parent_id` with the
        correct depth filled in."""
        parent = self.branches.get(parent_id)
        if parent is None:
            raise ValueError("parent branch %r does not exist" % parent_id)
        branch = Branch(
            branch_id=branch_id,
            parent_branch_id=parent_id,
            parameter_delta=parameter_delta,
            factors=factors,
            evidence=evidence,
            assumptions=assumptions,
            risk_level=risk_level,
            depth=parent.depth + 1,
        )
        return self.add_branch(branch)

    # -- anomalies / reversion (RSE sections 4-5) ----------------------

    def record_anomaly(self, branch_id, anomaly_type, severity, detail):
        """Record an anomaly on a branch. severity critical, or type
        hallucination, retracts the branch (RSE section 5: hallucination
        is immediately reverted; critical anomalies trigger reversion).
        Reversion records reverted_to = the parent branch id — the last
        known good state. The branch is never deleted (R-08 PART 16)."""
        branch = self.branches.get(branch_id)
        if branch is None:
            raise ValueError("unknown branch %r" % branch_id)
        if anomaly_type not in ANOMALY_TYPES:
            raise ValueError(
                "unknown anomaly type %r; must be one of %s"
                % (anomaly_type, ANOMALY_TYPES))
        if severity not in ANOMALY_SEVERITIES:
            raise ValueError(
                "unknown severity %r; must be one of %s"
                % (severity, ANOMALY_SEVERITIES))
        retract = (severity == "critical"
                   or anomaly_type == "hallucination")
        if retract:
            branch.anomaly_state = "RETRACTED"
            branch.termination_state = "RETRACTED"
            action = ("retract branch; revert to last known good state "
                      "(parent branch)")
            reverted_to = branch.parent_branch_id
        else:
            branch.anomaly_state = "DETECTED"
            action = ("log anomaly; human review if severity high; "
                      "branch continues")
        record = AnomalyRecord(
            branch_id=branch_id,
            anomaly_type=anomaly_type,
            severity=severity,
            detail=detail,
            action=action,
            reverted_to=reverted_to if retract else None,
        )
        self.anomalies.append(record)
        return record

    def complete_branch(self, branch_id, outputs=None):
        """Mark a branch COMPLETED with its outputs (plan text only —
        outputs are scanned for execution-shaped content)."""
        branch = self.branches.get(branch_id)
        if branch is None:
            raise ValueError("unknown branch %r" % branch_id)
        if outputs:
            assert_plan_candidate_only({"outputs": outputs})
            branch.outputs = dict(outputs)
        branch.termination_state = "COMPLETED"
        return branch

    def fail_branch(self, branch_id, reason):
        """Mark a branch FAILED. It stays in the run with its record
        (R-08 PART 16: no failed branch silently disappears)."""
        branch = self.branches.get(branch_id)
        if branch is None:
            raise ValueError("unknown branch %r" % branch_id)
        branch.termination_state = "FAILED"
        branch.outputs = {"failure_reason": str(reason)}
        return branch

    # -- scenarios -----------------------------------------------------

    def add_scenario(self, scenario):
        for _, delta in scenario.deltas:
            if abs(delta) > self.delta_limit:
                raise ValueError(
                    "scenario %r delta %r over the limit %r (R-08 PART 15)"
                    % (scenario.name, delta, self.delta_limit))
        self.scenarios.append(scenario)
        return scenario

    def run_scenario(self, branch_id, scenario):
        """Run one what-if scenario against one branch: apply the
        scenario's relative deltas and re-score. Returns a plan-shaped
        result (scores only — no execution content)."""
        branch = self.branches.get(branch_id)
        if branch is None:
            raise ValueError("unknown branch %r" % branch_id)
        new_factors = apply_scenario(
            branch.factors, scenario, self.delta_limit)
        result = {
            "type": "scenario_result",
            "branch_id": branch_id,
            "scenario": scenario.name,
            "base_score": branch.score,
            "scenario_score": branch_score(new_factors),
            "base_confidence": branch.confidence,
            "scenario_factors": new_factors.as_dict(),
        }
        assert_plan_candidate_only(result)
        self._scenario_results.setdefault(branch_id, []).append(result)
        return result

    def run_monte_carlo(self, branch_id, samples=100):
        """Monte Carlo over the branch's factors (R-08 PART 15 classical
        backend "monte_carlo"): each sample perturbs every factor by a
        uniform relative delta in [-delta_limit, +delta_limit], using
        random.Random(self.seed) — so the same seed always gives the
        same result. Returns mean/min/max/stdev of the branch score."""
        branch = self.branches.get(branch_id)
        if branch is None:
            raise ValueError("unknown branch %r" % branch_id)
        if samples < 1:
            raise ValueError("samples must be >= 1")
        rng = random.Random(self.seed)
        base = branch.factors.as_dict()
        scores = []
        for _ in range(samples):
            perturbed = {}
            for name, value in base.items():
                delta = rng.uniform(-self.delta_limit, self.delta_limit)
                perturbed[name] = min(
                    100.0, max(0.0, value * (1.0 + delta)))
            scores.append(branch_score(perturbed))
        mean = sum(scores) / len(scores)
        variance = sum((s - mean) ** 2 for s in scores) / len(scores)
        result = {
            "type": "monte_carlo_result",
            "branch_id": branch_id,
            "seed": self.seed,
            "samples": samples,
            "delta_limit": self.delta_limit,
            "base_score": branch.score,
            "mean_score": round(mean, 6),
            "min_score": round(min(scores), 6),
            "max_score": round(max(scores), 6),
            "stdev_score": round(math.sqrt(variance), 6),
        }
        assert_plan_candidate_only(result)
        return result

    def run_all_scenarios(self):
        """Run every registered scenario against every branch."""
        results = []
        for branch_id in sorted(self.branches):
            for scenario in self.scenarios:
                results.append(self.run_scenario(branch_id, scenario))
        return results

    # -- ranking / output ----------------------------------------------

    def ranking(self):
        return rank_branches(list(self.branches.values()))

    def plan_candidates(self):
        """The run's output: plan candidates only, in ranking order.
        Each candidate carries the scenario summary for its branch when
        scenarios were run."""
        candidates = recommendations_from_ranking(self.ranking())
        by_branch = {}
        for branch_id, results in self._scenario_results.items():
            by_branch[branch_id] = {
                r["scenario"]: r["scenario_score"] for r in results
            }
        enriched = []
        for candidate in candidates:
            summary = by_branch.get(candidate.branch_id, {})
            if summary:
                enriched.append(PlanCandidate(
                    branch_id=candidate.branch_id,
                    score=candidate.score,
                    confidence=candidate.confidence,
                    confidence_band=candidate.confidence_band,
                    risk_level=candidate.risk_level,
                    recommendation=candidate.recommendation,
                    assumptions=candidate.assumptions,
                    scenario_summary=summary,
                    rationale=candidate.rationale,
                ))
            else:
                enriched.append(candidate)
        return enriched

    def attach_execution_command(self, command):
        """Refused, always. Records the refusal on this run and raises
        ExecutionRefusedError."""
        return refuse_execution(
            self.refusals, "attach_execution_command", str(command))

    def to_dict(self):
        """Full run record: ranking, plan candidates, anomalies,
        refusals. Scanned for execution-shaped content before return."""
        data = {
            "type": "simulation_run",
            "run_id": self.run_id,
            "name": self.name,
            "seed": self.seed,
            "backend": self.backend,
            "delta_limit": self.delta_limit,
            "label": SIMULATION_KIND_LABEL,
            "ranking": [
                {
                    "branch_id": row["branch"].branch_id,
                    "score": row["score"],
                    "confidence": row["confidence"],
                    "confidence_band": row["confidence_band"],
                    "eligible": row["eligible"],
                    "ineligibility_reason": row["ineligibility_reason"],
                }
                for row in self.ranking()
            ],
            "plan_candidates": [c.to_dict()
                                for c in self.plan_candidates()],
            "anomalies": [a.to_dict() for a in self.anomalies],
            "refusals": list(self.refusals),
        }
        assert_plan_candidate_only(data)
        return data
