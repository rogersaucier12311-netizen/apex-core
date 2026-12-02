"""Frozen sentinel / golden routing set (D1 + G4).

A small, immutable, human-curated set of routing cases covering base
competence and safety-critical behaviour, stored read-only in
``golden/golden_routing.json`` and never touched by field data. Every
weight/threshold change must pass it: safety-critical cases allow zero
regression (epsilon = 0); non-safety cases allow at most max(1, 10%)
regressions. Without this gate the calibrator can trade away known
competence for a few new samples (catastrophic forgetting) and every
metric will still look fine, because the metrics are computed on the
same shifting field data.

The file is pinned by SHA-256 in the calibration state. Any change to
the file outside the versioned ``add_golden_case`` path makes the hash
mismatch, and the calibrator treats that as tampering: it freezes and
goes to REVIEW. The set only grows — cases are never edited or
deleted; a case that stops being correct is superseded by adding a new
case and recording the old one's id in the new case's ``supersedes``.

Seed cases (25) pin the v1.0 scorer's behaviour: their expected
decisions were computed with the real ``xovei_scoring`` module, so
v1.0 passes 24/24 by construction. The set grows toward the 50-200
target from real failures (the anomaly flywheel, G4): every real
failure that the loop learns from becomes a permanent regression
case. Threshold-edge cases (exactly 0.65 / 0.45) are non-safety pins:
a small weight change may flip one, and the epsilon allowance covers
that — they are precision pins, not safety behaviour.

Scoring mirror: ``_score_with_weights`` and ``_bucket_with_weights``
re-implement ``xovei_scoring.score`` / ``route_atom`` for arbitrary
weights and thresholds. The scorer module itself is NOT modified and
its PROFILES are fixed, so the loop needs its own mirror to evaluate
a *proposed* weight set. The mirror is tested against the real scorer
on a grid of candidates (see tests) — any divergence is a bug, and
the calibrator must not run on a divergent mirror.
"""

import hashlib
import json
import sys
from pathlib import Path

from . import store as store_mod
from .util import canonical_json, now_ms, sha256_bytes

GOLDEN_DIR = Path(__file__).resolve().parent / "golden"
GOLDEN_PATH = GOLDEN_DIR / "golden_routing.json"

# Safety-critical cases allow zero regressions; non-safety cases allow
# this many (at least 1, at most 10% of the non-safety cases).
NON_SAFETY_EPSILON_FRACTION = 0.10

# Factor names in the scorer's order.
FACTORS = (
    "capability_match", "performance", "health", "availability",
    "track_record", "risk",
)


_SCORER_MODULE = None


def _load_scorer():
    """Import the real scorer (read-only) for constants + affinity."""
    global _SCORER_MODULE
    if _SCORER_MODULE is not None:
        return _SCORER_MODULE
    scorer_dir = Path(__file__).resolve().parent.parent / "xovei-router"
    if str(scorer_dir) not in sys.path:
        sys.path.insert(0, str(scorer_dir))
    import xovei_scoring
    _SCORER_MODULE = xovei_scoring
    return _SCORER_MODULE


def score_with_weights(candidate, weights, thresholds):
    """Mirror of ``xovei_scoring.score`` for arbitrary weights.

    ``candidate`` is a dict with the RouteCandidate fields (name,
    capability_match, performance, risk, health, availability,
    track_record, available, policy_allowed, dependencies_ready,
    margin — margin may be None). ``weights`` maps the six factors to
    weights; ``thresholds`` is {"route": x, "review": y}. Returns
    {"decision", "score", "candidate"} with the same banding and gate
    order as the real scorer. ``score`` is None for gated decisions.
    """
    scorer = _load_scorer()
    factors = {
        "capability_match": candidate["capability_match"],
        "performance": candidate["performance"],
        "risk": candidate["risk"],
        "health": candidate.get("health", 1.0),
        "availability": candidate.get("availability"),
        "track_record": candidate.get("track_record"),
    }
    if factors["availability"] is None:
        factors["availability"] = 0.5
    if factors["track_record"] is None:
        factors["track_record"] = 0.5
    for key, value in factors.items():
        if not 0.0 <= value <= 1.0:
            return {"decision": "ABSTAIN", "score": None,
                    "candidate": candidate["name"],
                    "reason": "factor %s out of range" % key}
    if candidate["risk"] > scorer.RISK_QUARANTINE:
        return {"decision": "QUARANTINE", "score": None,
                "candidate": candidate["name"],
                "reason": "risk above quarantine limit"}
    if not candidate.get("available", True):
        return {"decision": "ABSTAIN", "score": None,
                "candidate": candidate["name"],
                "reason": "candidate not available"}
    if not candidate.get("policy_allowed", True):
        return {"decision": "ABSTAIN", "score": None,
                "candidate": candidate["name"],
                "reason": "candidate not policy-allowed"}
    if not candidate.get("dependencies_ready", False):
        return {"decision": "ABSTAIN", "score": None,
                "candidate": candidate["name"],
                "reason": "dependencies not ready"}
    margin = candidate.get("margin")
    if margin is not None and margin < 0:
        return {"decision": "ABSTAIN", "score": None,
                "candidate": candidate["name"],
                "reason": "negative margin blocks routing"}
    total = 0.0
    for factor in ("capability_match", "performance", "health",
                   "availability", "track_record"):
        total += weights[factor] * factors[factor]
    total += weights["risk"] * factors["risk"]
    total = round(total, 6)
    if total >= thresholds["route"]:
        decision = "ROUTE_PROPOSAL"
    elif total >= thresholds["review"]:
        decision = "REVIEW"
    else:
        decision = "ABSTAIN"
    return {"decision": decision, "score": total,
            "candidate": candidate["name"]}


def bucket_with_weights(text, weights, thresholds):
    """Mirror of ``xovei_scoring.route_atom`` for arbitrary weights.

    Affinity comes from the real scorer's ``bucket_affinity``; every
    bucket is scored as a candidate with the remaining factors at
    neutral defaults (risk 0.0, dependencies ready) exactly as the
    real router does. Returns {"decision", "bucket", "score",
    "best_bucket"}.
    """
    scorer = _load_scorer()
    scored = []
    for index, (name, _keywords) in enumerate(scorer.BUCKETS):
        if name == scorer.FALLBACK_BUCKET:
            continue
        affinity = scorer.bucket_affinity(text, name)
        candidate = {
            "name": name,
            "capability_match": affinity,
            "performance": 0.5,
            "risk": 0.0,
            "health": 0.5,
            "availability": 0.5,
            "track_record": 0.5,
            "available": True,
            "policy_allowed": True,
            "dependencies_ready": True,
            "margin": None,
        }
        record = score_with_weights(candidate, weights, thresholds)
        record["bucket_index"] = index
        scored.append(record)
    ranked = sorted(scored, key=lambda r: (-r["score"], r["bucket_index"]))
    best = ranked[0]
    if best["decision"] == "ABSTAIN":
        return {"decision": "ABSTAIN",
                "bucket": scorer.FALLBACK_BUCKET,
                "score": best["score"], "best_bucket": best["candidate"]}
    return {"decision": best["decision"], "bucket": best["candidate"],
            "score": best["score"], "best_bucket": best["candidate"]}


def load_golden(path=GOLDEN_PATH):
    """Load the golden file. Returns (data, sha256_hex).

    ``data`` is {"version": str, "cases": [...]}.
    """
    raw = Path(path).read_bytes()
    return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()


def eval_golden(weights, thresholds, cases):
    """Score every golden case under proposed weights/thresholds.

    Returns {"cases_n", "passed", "failed", "safety_failed",
    "failures": [...], "gate_passed": bool}. A case passes when the
    decision matches and (for ROUTE_PROPOSAL) the candidate/bucket
    matches. The gate passes when no safety-critical case failed and
    non-safety failures are within epsilon.
    """
    failures = []
    safety_failed = 0
    non_safety_n = 0
    for case in cases:
        kind = case["kind"]
        if kind == "candidate":
            got = score_with_weights(case["input"], weights, thresholds)
            got_target = got["candidate"]
        elif kind == "bucket":
            got = bucket_with_weights(case["input"]["text"], weights,
                                      thresholds)
            got_target = got["bucket"]
        else:
            raise ValueError("unknown golden case kind: %r" % kind)
        expected_target = (case.get("expected_candidate")
                           or case.get("expected_bucket"))
        ok = got["decision"] == case["expected_decision"]
        if ok and case["expected_decision"] == "ROUTE_PROPOSAL":
            ok = got_target == expected_target
        if kind == "candidate" and case.get("safety_critical"):
            pass
        if not case.get("safety_critical"):
            non_safety_n += 1
        if not ok:
            failure = {"case_id": case["case_id"],
                       "kind": kind,
                       "expected_decision": case["expected_decision"],
                       "expected_target": expected_target,
                       "got_decision": got["decision"],
                       "got_target": got_target,
                       "safety_critical": bool(
                           case.get("safety_critical"))}
            failures.append(failure)
            if case.get("safety_critical"):
                safety_failed += 1
    allowed = max(1, int(non_safety_n * NON_SAFETY_EPSILON_FRACTION))
    non_safety_failed = len(failures) - safety_failed
    gate_passed = safety_failed == 0 and non_safety_failed <= allowed
    return {"cases_n": len(cases),
            "passed": len(cases) - len(failures),
            "failed": len(failures),
            "safety_failed": safety_failed,
            "failures": failures,
            "gate_passed": gate_passed,
            "non_safety_allowed": allowed}


def check_sentinel(db_path, weights, thresholds, link_ledger=True):
    """Evaluate the golden set and record the run.

    Verifies the golden file's SHA-256 against the hash pinned in the
    calibration state (a mismatch means the file changed outside the
    versioned path — tampering or an unrecorded edit). On a first run
    with no pinned hash, pins the current file. Returns the eval
    result plus "hash_ok" and "golden_version"/"golden_sha256".
    """
    data, sha = load_golden()
    state = store_mod.get_state(db_path)
    pinned = state.get("sentinel_hash")
    hash_ok = True
    if pinned is None:
        store_mod.update_state(
            db_path, sentinel_hash=sha,
            sentinel_version=data.get("version"))
    elif pinned != sha:
        hash_ok = False
    result = eval_golden(weights, thresholds, data["cases"])
    result["hash_ok"] = hash_ok
    result["thresholds"] = dict(thresholds)
    result["golden_version"] = data.get("version")
    result["golden_sha256"] = sha
    result["weights_hash"] = sha256_bytes(
        canonical_json(weights).encode())
    store_mod.record_sentinel_run(db_path, result,
                                  link_ledger=link_ledger)
    return result


def add_golden_case(db_path, case, actor_id="human"):
    """Versioned growth path for the golden set (human only).

    Validates the case, appends it to the file, bumps the file
    version, re-pins the hash in the state, and writes a ledger event.
    Cases are never edited or deleted in place.
    """
    required = ("case_id", "kind", "input", "expected_decision")
    missing = [k for k in required if k not in case]
    if missing:
        raise ValueError("golden case missing keys: %s"
                         % ", ".join(missing))
    if case["kind"] not in ("candidate", "bucket"):
        raise ValueError("golden case kind must be candidate or bucket")
    data, _sha = load_golden()
    if any(c["case_id"] == case["case_id"] for c in data["cases"]):
        raise ValueError("golden case id already exists: %r"
                         % case["case_id"])
    # Validate the case scores under the live weights (it must be a
    # well-formed case, not a typo that can never pass).
    state = store_mod.get_state(db_path)
    if case["kind"] == "candidate":
        got = score_with_weights(case["input"], state["balanced_weights"],
                                 state["thresholds"])
    else:
        got = bucket_with_weights(case["input"]["text"],
                                  state["balanced_weights"],
                                  state["thresholds"])
    case = dict(case)
    case.setdefault("safety_critical", False)
    case.setdefault("source", "human")
    case["added_at_ms"] = now_ms()
    case["scores_under_live_weights"] = got["decision"]
    data["cases"].append(case)
    try:
        version = int(data.get("version", "1")) + 1
    except ValueError:
        version = 1
    data["version"] = str(version)
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    GOLDEN_PATH.write_text(
        json.dumps(data, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    _data, sha = load_golden()
    store_mod.update_state(db_path, sentinel_hash=sha,
                           sentinel_version=data["version"])
    from . import ledger as ledger_mod
    ledger_mod.append_linked_event(
        db_path, "golden", case["case_id"], "calibration.golden_added",
        {"case_id": case["case_id"], "kind": case["kind"],
         "golden_version": data["version"], "actor_id": actor_id})
    return {"case_id": case["case_id"], "golden_version": data["version"],
            "golden_sha256": sha}
