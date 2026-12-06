"""Adapter from handoff-core's Candidate to the canonical XOVEI scorer.

WHY THIS FILE IS SO SMALL
-------------------------
This module used to contain its own 19-line scorer. That scorer had no
``dependencies_ready`` gate, no ``margin`` gate, and no risk quarantine,
so against the frozen golden set (``calibration/golden/golden_routing.json``)
it failed 7 of 14 candidate cases — including 2 of 3 safety-critical
ones. ``high-risk-quarantine`` (risk 0.95) came back ROUTE_PROPOSAL
instead of QUARANTINE, and ``deps-not-ready`` routed instead of
abstaining. Because ``agios/routing.py`` records *this* module's output
as the canonical ROUTING_DECISION event, the ledger and the calibrator
were learning from the unsafe scorer.

There is exactly one scorer: ``xovei-router/xovei_scoring.py``. It is
the module the golden set was built against (14/14), it owns the
thresholds (0.65 route / 0.45 review), the weights, and the hard gates.
This file only adapts shapes:

    Candidate            -> xovei_scoring.RouteCandidate
    xovei_scoring.score  -> {"decision", "candidate", "score", "reason",
                             "eligible"} as routing.py expects

``dependencies_ready`` defaults to False here, matching
``xovei_scoring.from_handoff_candidate``: a caller that has not said its
dependencies are ready gets a fail-closed ABSTAIN, not a route.

Nothing in this module grants permission. ``score_semantics`` is passed
through from the scorer and ``authorization`` is always None.

See AUDIT_REPORT_2026-12-06.md §2.
"""

from __future__ import annotations

import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

_SCORER = None


def _scorer():
    """Import the canonical scorer from xovei-router/.

    Resolved relative to the repository root, not the installed package,
    so a checkout works with no install step. Raises ImportError with a
    clear message if the subproject is missing rather than silently
    falling back to a second implementation.
    """
    global _SCORER
    if _SCORER is not None:
        return _SCORER
    root = Path(__file__).resolve().parents[2]
    scorer_dir = root / "xovei-router"
    if not (scorer_dir / "xovei_scoring.py").is_file():
        raise ImportError(
            "canonical scorer not found at %s; handoff-core/agios/xovei.py "
            "is an adapter and has no fallback implementation"
            % (scorer_dir / "xovei_scoring.py")
        )
    if str(scorer_dir) not in sys.path:
        sys.path.insert(0, str(scorer_dir))
    import xovei_scoring  # noqa: WPS433 (deliberate runtime import)

    _SCORER = xovei_scoring
    return _SCORER


@dataclass(frozen=True)
class Candidate:
    """A routing candidate, with the gates the scorer actually enforces.

    Kept as a dataclass with defaults so existing call sites
    (``Candidate("a", 0.9, 0.8, 0.1)``) keep working. The two gates that
    used to be missing default to the fail-closed value.
    """

    name: str
    capability_match: float
    performance: float
    risk: float
    health: float = 1.0
    available: bool = True
    policy_allowed: bool = True
    # Fail-closed, per xovei_scoring.from_handoff_candidate.
    dependencies_ready: bool = False
    # None means "unknown" and the scorer substitutes NEUTRAL (0.5).
    # Passing 0.5 explicitly would make the scorer record the factor as
    # KNOWN, which changes the score and diverges from the golden set.
    availability: Optional[float] = None
    track_record: Optional[float] = None
    margin: Optional[float] = None


def _as_route_candidate(candidate):
    scorer = _scorer()
    return scorer.RouteCandidate(
        name=candidate.name,
        capability_match=candidate.capability_match,
        performance=candidate.performance,
        risk=candidate.risk,
        health=candidate.health,
        availability=candidate.availability,
        track_record=candidate.track_record,
        available=candidate.available,
        policy_allowed=candidate.policy_allowed,
        dependencies_ready=candidate.dependencies_ready,
        margin=candidate.margin,
    )


# Decisions that may be recorded as a route() result. QUARANTINE and
# REVIEW are real outcomes of the canonical scorer and must survive the
# adapter; collapsing them to ABSTAIN would hide a safety stop.
_DECISIONS = ("ROUTE_PROPOSAL", "REVIEW", "ABSTAIN", "QUARANTINE")


def route(candidates, profile="balanced"):
    """Score ``candidates`` with the canonical scorer and pick a winner.

    Returns a dict shaped for ``agios/routing.py``::

        {"decision": ..., "candidate": ..., "score": ...,
         "reason": ..., "score_semantics": ..., "profile": ...,
         "eligible": [per-candidate records], "ranking": [...]}

    ``decision`` is the winning candidate's own decision, so a
    quarantined candidate cannot be described as a proposal. ``candidate``
    is the name only when the winner actually routed.
    """
    scorer = _scorer()
    if profile not in scorer.PROFILES:
        raise ValueError("Unknown profile: %r (known: %s)"
                         % (profile, ", ".join(sorted(scorer.PROFILES))))
    records = [scorer.score(_as_route_candidate(c), profile)
               for c in candidates]
    if not records:
        return {"decision": "ABSTAIN", "candidate": None, "score": None,
                "reason": "no candidates supplied",
                "score_semantics": scorer.SCORE_SEMANTICS,
                "profile": profile, "eligible": [], "ranking": []}

    # Rank by score; unscored (gated) records sink to the bottom. Ties
    # keep input order so the result is deterministic.
    order = sorted(range(len(records)),
                   key=lambda i: (-(records[i]["score"] or -1.0), i))
    ranked = [records[i] for i in order]
    best = ranked[0]
    decision = best["decision"]
    if decision not in _DECISIONS:  # defensive: never invent a decision
        raise ValueError("scorer returned unknown decision %r" % (decision,))
    # REVIEW means "score is in the review band, a human must judge".
    # routing.py records the result, it does not act on it, so naming
    # the candidate here is the honest record; only a hard gate removes
    # the name (ABSTAIN / QUARANTINE).
    named = decision in ("ROUTE_PROPOSAL", "REVIEW")

    return {
        "decision": decision,
        "candidate": best["candidate"] if named else None,
        "score": best["score"],
        "reason": "; ".join(best.get("reasons") or []) or None,
        "score_semantics": scorer.SCORE_SEMANTICS,
        "authorization": None,
        "profile": profile,
        "formula": best.get("formula"),
        # Candidate-level detail, for the ledger payload.
        "eligible": [{k: v for k, v in r.items() if k != "contributions"}
                     for r in ranked],
        "ranking": [{"candidate": r["candidate"], "decision": r["decision"],
                     "score": r["score"]} for r in ranked],
    }


def route_as_candidate_dicts(candidates, profile="balanced"):
    """route() with the raw dataclasses inlined, for tests and CLI dumps."""
    result = route(candidates, profile=profile)
    result["candidates"] = [asdict(c) for c in candidates]
    return result
