#!/usr/bin/env python3
"""Capability profiler and best-fit ranking.

``profile_fit(asset, requirements)`` scores one asset against a
task's required capabilities. ``best_fit(registry, task)`` ranks all
active, healthy assets for a task and ABSTAINS (empty ranking + a
reason) when no asset meets every required capability at its minimum
level.

Hard-fail rule: missing a required capability, or declaring it below
the required minimum level, scores 0 for that capability — it is a
hard fail for the asset, not a soft penalty. An asset that hard-fails
any required capability is never ranked. A capability an asset does
not declare is never invented for it.

Relationship to the XOVEI scorer (``xovei-router/xovei_scoring.py``,
XOVEI Router Score v1.0, balanced profile): the ranking here is
implemented DIRECTLY in this module, not by the XOVEI scorer. The
mapping is lossy, and pretending otherwise would be dishonest:

* The XOVEI score weights ``capability_match`` at 0.35 — an asset
  could score >= 0.65 (ROUTE_PROPOSAL) while missing a required
  capability outright, because the other factors compensate. That
  breaks the hard-fail rule above, which is the whole point of this
  profiler.
* The XOVEI scorer hard-gates on ``dependencies_ready`` and
  ``policy_allowed``. The asset registry carries no dependency or
  policy data, so either every asset would gate to ABSTAIN
  (``dependencies_ready=False``) or the gate would be passed on an
  assumption (``=True``) with no evidence behind it.
* The XOVEI scorer has a ``risk`` factor and a risk-quarantine gate;
  the registry carries no risk data for an asset.

So the ranking key is the fit score itself (primary), then health,
then cost, then name. The XOVEI scorer IS reused — as an advisory
cross-check, not as the ranking. ``advisory_xovei_score`` maps an
asset's fit to the scorer's ``capability_match`` factor, passes real
health/availability/track-record through, and records every
assumption it has to make (neutral performance, neutral risk,
dependencies and policy assumed ready/allowed — the registry has no
data for those). The advisory score is attached to each ranked entry
as ``xovei_advisory`` and is never used for ordering. A best-fit
result is a proposal, never an authorization — same rule as the
XOVEI scorer.
"""

import os
import sys

# The XOVEI scorer lives in xovei-router/ as a top-level module, the
# same layout the router-cascade module imports it from. It is used
# read-only, as a library, never copied or modified.
_HERE = os.path.dirname(os.path.abspath(__file__))
_XOVEI_DIR = os.path.join(_HERE, "..", "xovei-router")
if os.path.isdir(_XOVEI_DIR):
    _XOVEI_DIR = os.path.abspath(_XOVEI_DIR)
    if _XOVEI_DIR not in sys.path:
        sys.path.insert(0, _XOVEI_DIR)

try:
    import xovei_scoring as _xs
except ImportError:  # pragma: no cover - scorer present in this repo
    _xs = None

NEUTRAL = 0.5


def _validate_requirements(requirements):
    """Normalise a requirements list.

    Each entry: ``{"capability": str, "min_level": 0..1,
    "weight": >0 (default 1.0)}``. Raises ValueError on anything
    malformed. Duplicate capability names are rejected.
    """
    if not isinstance(requirements, list):
        raise ValueError("requirements must be a list, got %r"
                         % type(requirements).__name__)
    seen = set()
    out = []
    for entry in requirements:
        if not isinstance(entry, dict):
            raise ValueError("requirement must be an object, got %r"
                             % (entry,))
        name = entry.get("capability")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("requirement needs a non-empty 'capability' "
                             "string, got %r" % (entry,))
        if name in seen:
            raise ValueError("duplicate requirement %r" % name)
        seen.add(name)
        if "min_level" not in entry:
            raise ValueError("requirement %r needs a 'min_level'" % name)
        min_level = entry["min_level"]
        if isinstance(min_level, bool) or not isinstance(min_level,
                                                        (int, float)):
            raise ValueError("requirement %r min_level must be a number, "
                             "got %r" % (name, min_level))
        if not 0.0 <= float(min_level) <= 1.0:
            raise ValueError("requirement %r min_level out of range "
                             "[0, 1]: %r" % (name, min_level))
        weight = entry.get("weight", 1.0)
        if isinstance(weight, bool) or not isinstance(weight, (int, float)):
            raise ValueError("requirement %r weight must be a number, "
                             "got %r" % (name, weight))
        if float(weight) <= 0:
            raise ValueError("requirement %r weight must be > 0, got %r"
                             % (name, weight))
        out.append({"capability": name, "min_level": float(min_level),
                    "weight": float(weight)})
    return out


def profile_fit(asset, requirements):
    """Score one asset against a task's required capabilities.

    ``asset`` is a registry asset dict (``capabilities`` is a list of
    ``{"capability", "level"}``). ``requirements`` is a list of
    ``{"capability", "min_level", "weight"}``.

    Returns::

        {
          "asset_id": ...,
          "fit": 0..1,                 # weighted mean of met levels
          "hard_fail": bool,           # True if any requirement unmet
          "per_capability": [
            {"capability", "min_level", "weight", "declared_level",
             "met": bool, "contribution": float}],
          "reasons": [str, ...],
        }

    Per capability: if the asset declares the capability at or above
    ``min_level``, the contribution is ``weight * level`` (a higher
    declared level scores higher); otherwise the contribution is 0
    and the capability is a hard fail. A task with no requirements
    fits every asset at 1.0.
    """
    reqs = _validate_requirements(list(requirements))
    declared = {c["capability"]: c["level"]
                for c in asset.get("capabilities", [])}
    per_capability = []
    reasons = []
    total_weight = 0.0
    weighted_sum = 0.0
    hard_fail = False
    for req in reqs:
        level = declared.get(req["capability"])
        if level is None:
            met = False
            contribution = 0.0
            reasons.append(
                "asset %s does not declare capability %r"
                % (asset.get("id"), req["capability"]))
        elif level < req["min_level"]:
            met = False
            contribution = 0.0
            reasons.append(
                "asset %s declares %r at %.2f, below required minimum "
                "%.2f" % (asset.get("id"), req["capability"], level,
                          req["min_level"]))
        else:
            met = True
            contribution = req["weight"] * level
            reasons.append(
                "asset %s declares %r at %.2f (>= %.2f)"
                % (asset.get("id"), req["capability"], level,
                   req["min_level"]))
        if not met:
            hard_fail = True
        per_capability.append({
            "capability": req["capability"],
            "min_level": req["min_level"],
            "weight": req["weight"],
            "declared_level": level,
            "met": met,
            "contribution": round(contribution, 6),
        })
        total_weight += req["weight"]
        weighted_sum += contribution
    fit = 1.0 if total_weight == 0 else weighted_sum / total_weight
    return {
        "asset_id": asset.get("id"),
        "fit": round(fit, 6),
        "hard_fail": hard_fail,
        "per_capability": per_capability,
        "reasons": reasons,
    }


def _health_factor(asset):
    """Health factor for the advisory XOVEI mapping: closed 1.0,
    half-open 0.5. Open circuits never reach here — they are excluded
    before scoring."""
    return 0.5 if asset.get("circuit_state") == "half-open" else 1.0


def _track_record(asset):
    """Recent success rate from the asset's own call totals, or
    neutral 0.5 when the asset has never been called (unknown, not
    failure)."""
    calls = asset.get("total_calls") or 0
    if calls == 0:
        return NEUTRAL, True
    failures = asset.get("total_failures") or 0
    return (calls - failures) / calls, False


def advisory_xovei_score(asset, fit_result, profile="balanced"):
    """Advisory XOVEI score for one asset, for cross-checking only.

    Maps the profiler's fit to the scorer's ``capability_match``
    factor and passes real health (circuit state), availability
    (active + healthy = 1.0) and track record (success rate from the
    asset's own call totals, neutral when never called) through.
    What the registry cannot supply is recorded as an assumption,
    never silently defaulted:

    * ``performance`` — no asset performance data: neutral 0.5.
    * ``risk`` — no asset risk data: neutral 0.5.
    * ``dependencies_ready`` / ``policy_allowed`` — no dependency or
      policy data: assumed True, recorded here. The advisory score
      therefore says nothing about dependencies or policy.

    Returns the scorer's decision record plus an ``assumptions``
    list, or ``{"available": False, "reason": ...}`` when the scorer
    module cannot be imported. The advisory score is NEVER used for
    ordering in :func:`best_fit`.
    """
    if _xs is None:
        return {"available": False,
                "reason": "xovei_scoring module not importable"}
    track_record, track_default = _track_record(asset)
    candidate = _xs.RouteCandidate(
        name=asset["id"],
        capability_match=fit_result["fit"],
        performance=NEUTRAL,
        risk=NEUTRAL,
        health=_health_factor(asset),
        availability=1.0,
        track_record=track_record,
        available=True,
        policy_allowed=True,
        dependencies_ready=True,
    )
    record = _xs.score(candidate, profile)
    record["available"] = True
    record["assumptions"] = [
        "performance neutral 0.5 (no asset performance data)",
        "risk neutral 0.5 (no asset risk data)",
        "dependencies_ready assumed True (registry carries no "
        "dependency data)",
        "policy_allowed assumed True (registry carries no policy data)",
        "advisory only — not used for best-fit ordering",
    ]
    if track_default:
        record["assumptions"].append(
            "track_record neutral 0.5 (asset never called)")
    return record


def best_fit(registry, task, profile="balanced", now_ms=None,
             include_xovei_advisory=True):
    """Rank active, healthy assets for a task by capability fit.

    ``task`` is ``{"task_id": str, "requirements": [...]}``.
    ``registry`` is a :class:`assets.registry.Registry`.

    Ranking (implemented directly in this module — see the module
    docstring for why the XOVEI scorer does not rank here):

    1. Eligibility: status ``active`` only; circuit-open / unhealthy
       assets excluded (a failed asset is never ranked best-fit while
       open); assets that hard-fail any required capability excluded.
    2. Order: fit descending, then health (closed before half-open),
       then cost ascending (unknown cost sorts last), then asset id
       for determinism.

    Returns::

        {"decision": "BEST_FIT", "task_id": ..., "best": <entry>,
         "ranking": [<entry>, ...], "excluded": [{"asset_id", "reason"}]}
        # or, when nothing qualifies:
        {"decision": "ABSTAIN", "task_id": ..., "best": None,
         "ranking": [], "excluded": [...],
         "reason": "no asset meets every required capability ..."}

    Each ranking entry is ``{"asset_id", "asset_name", "kind", "fit",
    "cost_value", "cost_unit", "health_reason", "profile": <fit
    record>, "xovei_advisory": <advisory record or None>}``. ABSTAIN
    is a research outcome, not an error: it means the registry has
    no asset that can do this task, and no asset is invented to fill
    the gap.
    """
    task_id = task.get("task_id")
    requirements = _validate_requirements(list(task.get("requirements", [])))
    excluded = []
    ranked = []
    for asset in registry.list_assets(status="active"):
        asset_id = asset["id"]
        healthy, health_reason = registry.is_healthy(asset_id, now_ms=now_ms)
        if not healthy:
            excluded.append({"asset_id": asset_id,
                             "reason": "unhealthy: %s" % health_reason})
            continue
        fit_result = profile_fit(asset, requirements)
        if fit_result["hard_fail"]:
            failed = [p["capability"]
                      for p in fit_result["per_capability"] if not p["met"]]
            excluded.append({
                "asset_id": asset_id,
                "reason": "hard fail on required capabilit%s: %s"
                          % ("y" if len(failed) == 1 else "ies",
                             ", ".join(failed)),
                "details": fit_result["reasons"],
            })
            continue
        cost = asset.get("cost_value")
        entry = {
            "asset_id": asset_id,
            "asset_name": asset.get("name"),
            "kind": asset.get("kind"),
            "fit": fit_result["fit"],
            "cost_value": cost,
            "cost_unit": asset.get("cost_unit"),
            "health_reason": health_reason,
            "circuit_state": asset.get("circuit_state"),
            "profile": fit_result,
            "xovei_advisory": (
                advisory_xovei_score(asset, fit_result, profile)
                if include_xovei_advisory else None),
        }
        ranked.append(entry)
    ranked.sort(key=lambda e: (
        -e["fit"],
        0 if e["circuit_state"] == "closed" else 1,
        e["cost_value"] if e["cost_value"] is not None else float("inf"),
        e["asset_id"],
    ))
    if not ranked:
        return {
            "decision": "ABSTAIN",
            "task_id": task_id,
            "best": None,
            "ranking": [],
            "excluded": excluded,
            "reason": ("no active, healthy asset meets every required "
                       "capability at its minimum level"),
        }
    return {
        "decision": "BEST_FIT",
        "task_id": task_id,
        "best": ranked[0],
        "ranking": ranked,
        "excluded": excluded,
    }
