#!/usr/bin/env python3
"""XOVEI Router Score v1.0 — aggregate scoring for the XOVEI router.

Decision (delegated by Roger 2026-12-01 22:49 EST): aggregate the six
C-728 scoring variants into one implemented scorer. Full decision record:
``README.md`` in this folder, and the C-728 addendum in
``V1_BUILD_PLAN_2026-12-01.md``.

Status: IMPLEMENTED, UNCALIBRATED. The weights below are initial/advisory
values derived from the corpus by stated principles, NOT fitted to routing
outcomes — no routing-outcome data exists in the corpus. Every decision
carries its per-factor breakdown so future calibration has data to work
from. Do not cite a score as calibrated.

Safety property (inherited from ``handoff-core/agios/xovei.py``): a route
score is an advisory ranking and NEVER grants permission. This module
performs no approval, no execution, no file writes, and no network calls.
A ``ROUTE_PROPOSAL`` is a proposal. Execution requires an approval record
made elsewhere (see ``handoff-core/agios/approvals.py``). Nothing this
module returns authorizes anything.

Formula (balanced profile, positive weights sum to 1.00)::

    score = 0.35*capability_match + 0.25*performance
          + 0.15*health + 0.15*availability + 0.10*track_record
          - 0.20*risk

Thresholds (from DRV-B009 idx 081 / C-137, EXECUTE/WATCH/PASS, mapped to
advisory decisions — the scorer proposes, it does not execute)::

    score >= 0.65  -> ROUTE_PROPOSAL
    0.45 <= score < 0.65 -> REVIEW (hold for a human / approval)
    score < 0.45   -> ABSTAIN

Hard gates (any failure -> ABSTAIN, except risk -> QUARANTINE)::

    available, policy_allowed, dependencies_ready,
    every factor in [0, 1], margin >= 0 when a margin is supplied,
    risk > 0.8 -> QUARANTINE (V3 Guard-Stop; release only by an approval
    record outside this module, never by the scorer itself).

Stdlib only.
"""

import re
from dataclasses import dataclass, asdict, field

FORMULA_VERSION = "xovei-router-score/1.0"
SCORE_SEMANTICS = "uncalibrated advisory ranking; not authorization"

# profile -> {factor: weight}. Positive weights sum to 1.00 in every
# profile; risk is a separate subtractive term (W-score shape).
PROFILES = {
    "conservative": {
        "capability_match": 0.30, "performance": 0.20, "health": 0.20,
        "availability": 0.20, "track_record": 0.10, "risk": -0.30,
    },
    "balanced": {
        "capability_match": 0.35, "performance": 0.25, "health": 0.15,
        "availability": 0.15, "track_record": 0.10, "risk": -0.20,
    },
    "aggressive": {
        "capability_match": 0.45, "performance": 0.30, "health": 0.10,
        "availability": 0.05, "track_record": 0.10, "risk": -0.10,
    },
}

POSITIVE_FACTORS = (
    "capability_match", "performance", "health", "availability",
    "track_record",
)

THRESHOLD_ROUTE = 0.65
THRESHOLD_REVIEW = 0.45
RISK_QUARANTINE = 0.8

# Neutral value substituted when a factor is unknown. Unknowns are
# recorded in ``defaults_applied`` on every decision — never silent.
NEUTRAL = 0.5

# Bucket keyword sets, derived from the Purpose lines in
# 02_XOVEI_ROUTER_BUILD_MAP.md (Oct 1, 2026). Order is the build map's
# order; it is the tie-break order. UNCLASSIFIED_BUT_INDEXED has no
# keywords: it is the fallback only, never a scored target.
BUCKETS = [
    ("DOCS", ("whitepaper", "spec", "guide", "architecture", "manual",
              "document", "documentation", "handbook", "readme")),
    ("DATABASE", ("sqlite", "database", "schema", "manifest",
                  "provenance", "persistence", "graph", "table", "query")),
    ("CODE", ("python", "script", "code", "api", "cli", "config",
              "function", "module", "implementation", "server")),
    ("SECURITY", ("security", "approval", "compliance", "integrity",
                  "gate", "policy", "secret", "credential", "permission",
                  "risk")),
    ("DECISION_ENGINE", ("decision", "buy", "watch", "pass", "build",
                         "content")),
    ("XOVEI_ROUTER", ("router", "routing", "route", "xovei", "vevo",
                      "score", "scoring", "bucket", "eigenvalue")),
    ("PROMPT_ENGINE", ("prompt", "instruction", "simulation", "llm",
                       "handoff", "model", "template")),
    ("CONTINUITY", ("continuity", "memory", "recovery", "lineage",
                    "version", "state", "history", "log")),
    ("ARBITRAGE_ENGINE", ("arbitrage", "spread", "resale", "margin",
                          "market", "opportunity", "price", "profit")),
    ("REVENUE_ENGINE", ("revenue", "product", "licensing", "license",
                        "tier", "monetization", "sale", "pricing",
                        "subscription")),
    ("INTAKE_REFINERY", ("intake", "dropbox", "ingest", "normalize",
                         "dedupe", "deduplication", "sort")),
    ("TRIADE", ("triade", "triad", "manager", "coordinator", "agent",
                "role")),
    ("APPRAISAL_ENGINE", ("appraisal", "photo", "card", "item",
                          "comparable", "confidence", "resale")),
    ("ATOMIC_LIBRARY", ("atom", "atomic", "library", "extract",
                        "extraction", "unit", "reusable")),
    ("VEVO", ("vevo", "optimization", "optimize", "value", "vector",
              "calculus")),
    ("VORTEX", ("vortex", "refinement", "refine", "simulation", "replay",
                "feedback", "loop", "recursive")),
    ("UNCLASSIFIED_BUT_INDEXED", ()),
    ("AGIOS", ("agios", "apex", "canonical", "doctrine", "umbrella",
               "authority", "master")),
]

BUCKET_NAMES = [name for name, _ in BUCKETS]
FALLBACK_BUCKET = "UNCLASSIFIED_BUT_INDEXED"
# Number of distinct keyword hits that earns full affinity. v1.0
# heuristic, uncalibrated: keyword hits are sparse evidence; 3 hits is
# treated as strong.
AFFINITY_HITS_FOR_FULL = 3

_WORD_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class RouteCandidate:
    """A routing candidate.

    Field names mirror ``handoff-core/agios/xovei.py`` Candidate so the
    two shapes convert cleanly (see :func:`from_handoff_candidate`).
    New fields: ``availability`` (graded 0-1; is the target up and
    reachable with capacity now), ``track_record`` (graded 0-1; recent
    success rate of this candidate, 0.5 = unknown), ``dependencies_ready``
    (hard gate, defaults False — fail-closed), ``margin`` (optional;
    when supplied, a negative margin blocks routing per the idx=147
    Guard-Stop).
    """
    name: str
    capability_match: float
    performance: float
    risk: float
    health: float = 1.0
    availability: float = None
    track_record: float = None
    available: bool = True
    policy_allowed: bool = True
    dependencies_ready: bool = False
    margin: float = None


def from_handoff_candidate(candidate, *, dependencies_ready, availability=None,
                           track_record=None, margin=None):
    """Convert a ``handoff-core`` Candidate into a RouteCandidate.

    ``dependencies_ready`` is a REQUIRED keyword argument: a safety gate
    must never be defaulted silently. ``availability`` / ``track_record``
    default to neutral 0.5 and are recorded as defaults on the decision.
    """
    return RouteCandidate(
        name=candidate.name,
        capability_match=candidate.capability_match,
        performance=candidate.performance,
        risk=candidate.risk,
        health=candidate.health,
        availability=availability,
        track_record=track_record,
        available=candidate.available,
        policy_allowed=candidate.policy_allowed,
        dependencies_ready=dependencies_ready,
        margin=margin,
    )


def _factors(candidate):
    """Resolve factors, substituting NEUTRAL for unknowns.

    Returns (factors dict, defaults_applied list).
    """
    factors = {
        "capability_match": candidate.capability_match,
        "performance": candidate.performance,
        "risk": candidate.risk,
        "health": candidate.health,
        "availability": candidate.availability,
        "track_record": candidate.track_record,
    }
    defaults = []
    for key in ("availability", "track_record"):
        if factors[key] is None:
            factors[key] = NEUTRAL
            defaults.append(key)
    return factors, defaults


def _check_gates(candidate, factors):
    """Return (blocked_decision, reason) or (None, None).

    Order: factor range first, then the risk quarantine, then the
    remaining hard gates.
    """
    for key, value in factors.items():
        if not 0.0 <= value <= 1.0:
            return ("ABSTAIN", "factor %s out of range [0, 1]: %r" % (key, value))
    if candidate.risk > RISK_QUARANTINE:
        return ("QUARANTINE",
                "risk %.2f above quarantine limit %.2f; release requires "
                "an approval record outside this scorer"
                % (candidate.risk, RISK_QUARANTINE))
    if not candidate.available:
        return ("ABSTAIN", "candidate not available")
    if not candidate.policy_allowed:
        return ("ABSTAIN", "candidate not policy-allowed")
    if not candidate.dependencies_ready:
        return ("ABSTAIN", "dependencies not ready")
    if candidate.margin is not None and candidate.margin < 0:
        return ("ABSTAIN", "negative margin blocks routing (Guard-Stop)")
    return (None, None)


def score(candidate, profile="balanced"):
    """Score one candidate. Returns a full decision record (advisory only).

    The record always carries ``authorization: None`` — a score never
    grants permission.
    """
    if profile not in PROFILES:
        raise ValueError("Unknown profile: %r (known: %s)"
                         % (profile, ", ".join(sorted(PROFILES))))
    weights = PROFILES[profile]
    factors, defaults = _factors(candidate)
    record = {
        "formula": FORMULA_VERSION,
        "profile": profile,
        "candidate": candidate.name,
        "score_semantics": SCORE_SEMANTICS,
        "authorization": None,
        "defaults_applied": defaults,
        "factors": dict(factors),
        "contributions": {},
        "gates": {},
        "reasons": [],
    }
    blocked, reason = _check_gates(candidate, factors)
    if blocked is not None:
        record["decision"] = blocked
        record["score"] = None
        record["reasons"].append(reason)
        return record
    contributions = {}
    total = 0.0
    for factor in POSITIVE_FACTORS:
        contributions[factor] = round(weights[factor] * factors[factor], 6)
        total += contributions[factor]
    contributions["risk"] = round(weights["risk"] * factors["risk"], 6) + 0.0
    # (+ 0.0 normalises a -0.0 contribution to 0.0 when risk is 0.)
    total += contributions["risk"]
    # Round BEFORE banding: binary floats make exact-threshold totals
    # (0.65, 0.45) land a hair below the threshold otherwise.
    total = round(total, 6)
    record["contributions"] = contributions
    record["score"] = total
    if total >= THRESHOLD_ROUTE:
        record["decision"] = "ROUTE_PROPOSAL"
        record["reasons"].append(
            "score %.3f >= route threshold %.2f" % (total, THRESHOLD_ROUTE))
    elif total >= THRESHOLD_REVIEW:
        record["decision"] = "REVIEW"
        record["reasons"].append(
            "score %.3f in review band [%.2f, %.2f); hold for a human "
            "or an approval record" % (total, THRESHOLD_REVIEW, THRESHOLD_ROUTE))
    else:
        record["decision"] = "ABSTAIN"
        record["reasons"].append(
            "score %.3f below review threshold %.2f"
            % (total, THRESHOLD_REVIEW))
    if defaults:
        record["reasons"].append(
            "neutral defaults applied to: %s" % ", ".join(defaults))
    return record


def route(candidates, profile="balanced"):
    """Rank candidates, return the best one's decision record.

    Mirrors ``handoff-core/agios/xovei.py`` route() shape: the best
    eligible candidate wins; an empty or fully gated list abstains.
    """
    if not candidates:
        return {
            "formula": FORMULA_VERSION,
            "profile": profile,
            "decision": "ABSTAIN",
            "candidate": None,
            "score": None,
            "score_semantics": SCORE_SEMANTICS,
            "authorization": None,
            "reasons": ["no candidates supplied"],
        }
    scored = [score(c, profile) for c in candidates]
    ranked = sorted(
        (r for r in scored if r["score"] is not None),
        key=lambda r: -r["score"],
    )
    if not ranked:
        return {
            "formula": FORMULA_VERSION,
            "profile": profile,
            "decision": scored[0]["decision"],
            "candidate": scored[0]["candidate"],
            "score": None,
            "score_semantics": SCORE_SEMANTICS,
            "authorization": None,
            "reasons": [r["reasons"][0] for r in scored],
        }
    best = ranked[0]
    best = dict(best)
    best["ranking"] = [
        {"candidate": r["candidate"], "score": r["score"],
         "decision": r["decision"]} for r in ranked
    ]
    return best


def bucket_affinity(text, bucket_name):
    """Word-boundary keyword affinity of ``text`` for one bucket, [0, 1].

    Distinct bucket keywords present as whole words / ``hits / 3``,
    capped at 1.0. Word-boundary (token) matching on purpose: the RSOS
    keyword-lane router used substring matching and that class of match
    is defective (see V1 plan §3, F-13).
    """
    keywords = dict(BUCKETS)[bucket_name]
    if not keywords:
        return 0.0
    tokens = set(_WORD_RE.findall(text.lower()))
    hits = sum(1 for kw in keywords if kw in tokens)
    return min(1.0, hits / AFFINITY_HITS_FOR_FULL)


def route_atom(text, profile="balanced"):
    """Route one atom's text to a build-map bucket. Advisory only.

    Each bucket is scored as a candidate with capability_match =
    affinity and the remaining factors at neutral defaults (recorded).
    Buckets are output files, not executables, so a bucket candidate's
    risk is 0.0 by design — a bucket carries no execution risk; the risk
    of misrouting is expressed through the affinity itself. Dependencies
    are ready for every bucket candidate for the same reason. Bucket
    arithmetic (balanced): total = 0.35*affinity + 0.325, so 3+ keyword
    hits (affinity 1.0) -> 0.675 ROUTE_PROPOSAL, 2 hits -> 0.558 REVIEW,
    1 hit -> 0.442 ABSTAIN, 0 hits -> 0.325 ABSTAIN.
    """
    scored_buckets = []
    for index, (name, _keywords) in enumerate(BUCKETS):
        if name == FALLBACK_BUCKET:
            continue
        affinity = bucket_affinity(text, name)
        candidate = RouteCandidate(
            name=name,
            capability_match=affinity,
            performance=NEUTRAL,
            risk=0.0,
            health=NEUTRAL,
            availability=NEUTRAL,
            track_record=NEUTRAL,
            available=True,
            policy_allowed=True,
            dependencies_ready=True,
        )
        record = score(candidate, profile)
        record["bucket_index"] = index
        scored_buckets.append(record)
    ranked = sorted(scored_buckets,
                    key=lambda r: (-r["score"], r["bucket_index"]))
    best = ranked[0]
    decision = {
        "formula": FORMULA_VERSION,
        "profile": profile,
        "score_semantics": SCORE_SEMANTICS,
        "authorization": None,
        "text_preview": text[:120],
        "ranking": [
            {"bucket": r["candidate"], "score": r["score"],
             "affinity": r["factors"]["capability_match"],
             "decision": r["decision"]} for r in ranked[:5]
        ],
    }
    if best["decision"] == "ABSTAIN":
        decision["decision"] = "ABSTAIN"
        decision["bucket"] = FALLBACK_BUCKET
        decision["score"] = best["score"]
        decision["best_bucket"] = best["candidate"]
        decision["reasons"] = best["reasons"] + [
            "bucket factors neutral by design (performance/health/"
            "availability/track_record 0.5, risk 0.0 — buckets are files, "
            "not executors)",
            "no bucket reached the review threshold; indexed as %s for "
            "later routing, decoding, or human review" % FALLBACK_BUCKET]
    else:
        decision["decision"] = best["decision"]
        decision["bucket"] = best["candidate"]
        decision["score"] = best["score"]
        decision["reasons"] = best["reasons"] + [
            "bucket factors neutral by design (performance/health/"
            "availability/track_record 0.5, risk 0.0 — buckets are files, "
            "not executors)"]
        decision["factors"] = best["factors"]
        decision["contributions"] = best["contributions"]
        decision["defaults_applied"] = best["defaults_applied"]
    return decision
