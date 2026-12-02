"""Calibrator: turn checked outcomes into bounded weight updates.

The loop's update rules (implemented exactly; see README.md for the
justification of each number):

An update applies automatically ONLY when ALL of these hold:
  (a) at least 30 newly checked routing/bucket verdicts since the
      last calibration;
  (b) the proposed weights reduce error on the checked set by >= 10%
      relative AND >= 0.02 absolute, AND the holdout error (most
      recent third, by time) is not worse. The 10%/0.02 margin is a
      noise floor: on 30-100 checked items a smaller "improvement" is
      indistinguishable from sampling noise;
  (c) no single factor weight moves more than 0.05 in one update;
  (d) total weight movement <= 0.20 and total threshold movement
      <= 0.05 in one update, and the cumulative drift from the v1.0
      baseline stays within the drift budget (0.50);
  (e) the change is written to the ledger with before/after weights
      and thresholds, the evidence (sample size, error before/after,
      holdout error, shadow evaluation, sentinel result, Platt
      held-out result), and a revert marker;
  (f) tightening-only: the route threshold is not decreased, the
      |risk weight| is not decreased, and no gate is removed or
      weakened and no keyword is removed (the calibrator never
      changes gates or keywords at all — those go through REVIEW);
  (g) no significant drift: PSI < 0.25 and the DDM error stream is
      not in 'drift'. A drift alarm FREEZES the loop and goes to
      REVIEW — it never triggers a recalibration (B4: a detector
      firing says the relationship changed, not that recalibration
      will help; the most likely cause in this build is an upstream
      break, and recalibrating would bake it in);
  (h) the frozen sentinel / golden set passes (no safety-critical
      regression; non-safety regressions within epsilon);
  (i) the dead-man's switch has not tripped: the last successful
      loop run is within deadman_days (default 7). A loop that
      stopped running three weeks ago must not wake up and
      auto-apply on stale data;
  (j) the loop is not killed (kill switch) or frozen.

If any condition fails, the calibrator emits a REVIEW proposal in the
Handoff Core approval shape (exact plan, human-approved) and applies
NOTHING. A proposal for the same evidence checkpoint and the same
parameters is never duplicated.

What the calibrator proposes:
* weights — per-factor point-biserial correlation with correctness,
  stepped at most 0.05 per factor, renormalised so positive weights
  still sum to 1.00;
* thresholds — cost-weighted grid search over the checked set
  (default costs: false-route 1.0, false-abstain 1.0, review 0.3;
  the 0.65/0.45 thresholds assume equal costs and 50% prevalence —
  A5 — so the costs are human-set and versioned in the proposal);
* guards — constraint mining (D4): recurring failure clusters become
  deterministic-guard PROPOSALS, never auto-applied;
* Platt scaling — fitted on the training two-thirds, evaluated on the
  held-out third; diagnostic only. The fitted map is recorded but
  NOT applied to the scorer (applying it would change the scorer's
  semantics — that is a scorer change, REVIEW + version bump).

Only the ``balanced`` profile is calibrated. Conservative and
aggressive are derived by fixed offsets (PROFILE_DELTAS).
"""

import json
import sys
from pathlib import Path

from . import checker as checker_mod
from . import ledger as ledger_mod
from . import sentinel as sentinel_mod
from . import stats as stats_mod
from .registry import WEIGHT_SOURCES
from .store import (INITIAL_BALANCED_WEIGHTS, INITIAL_THRESHOLDS,
                    compute_record_hash, connect, get_state, update_state)
from .util import canonical_json, new_id, now_ms, sha256_bytes

MIN_NEW_CHECKED = 30
REL_ERROR_REDUCTION = 0.10
ABS_ERROR_REDUCTION = 0.02
MAX_FACTOR_MOVE = 0.05
MAX_TOTAL_WEIGHT_MOVE = 0.20
MAX_TOTAL_THRESHOLD_MOVE = 0.05
DRIFT_PSI_LIMIT = 0.25
DEFAULT_COSTS = {"false_route": 1.0, "false_abstain": 1.0, "review": 0.3}

PROFILE_DELTAS = {
    "conservative": {
        "capability_match": -0.05, "performance": -0.05, "health": 0.05,
        "availability": 0.05, "track_record": 0.0, "risk": -0.10,
    },
    "aggressive": {
        "capability_match": 0.10, "performance": 0.05, "health": -0.05,
        "availability": -0.10, "track_record": 0.0, "risk": 0.10,
    },
}

FACTORS = (
    "capability_match", "performance", "health", "availability",
    "track_record", "risk",
)


def profiles_from_balanced(balanced):
    """Full profiles: balanced plus the fixed conservative/aggressive
    offsets. Positive weights still sum to 1.00 in every profile."""
    profiles = {"balanced": dict(balanced)}
    for name, deltas in PROFILE_DELTAS.items():
        profiles[name] = {f: round(balanced[f] + deltas[f], 6)
                          for f in FACTORS}
    return profiles


def _band(decision):
    if decision == "ROUTE_PROPOSAL":
        return "route"
    if decision == "REVIEW":
        return "review"
    if decision in ("ABSTAIN", "QUARANTINE"):
        return "abstain"
    return None


def _implied_band(row):
    """The band the outcome says the decision should have been in.

    From the outcome when the evidence carries one; otherwise from
    the verdict and the old decision (REVIEW+wrong is ambiguous and
    returns None — the direction is unknowable without the outcome).
    """
    payload = row.get("payload") or {}
    outcome = payload.get("outcome")
    if outcome in ("success", "quarantined_good"):
        return "route"
    if outcome in ("failure", "hard_error", "budget_exhausted",
                   "gave_up", "looped", "wrong", "quarantined_bad"):
        return "abstain"
    if outcome in ("partial", "no_outcome", "confirmed", "refuted",
                   "correct", "incorrect"):
        return None
    # No outcome in the payload: fall back to verdict + old decision.
    if row["verdict"] == "correct":
        return _band(row["decision"])
    if row["verdict"] == "wrong":
        old = _band(row["decision"])
        if old == "route":
            return "abstain"
        if old == "abstain":
            return "route"
    return None


def _implied_bucket(row):
    """The bucket the outcome says the atom belonged in, or None."""
    payload = row.get("payload") or {}
    detail = payload.get("detail") or {}
    return (detail.get("confirmed_bucket")
            or payload.get("correct_bucket"))


def build_checked_dataset(db_path):
    """Checked routing/bucket verdicts usable for weight calibration.

    One row per checked evidence item from a WEIGHT_SOURCES source
    with verdict correct/wrong, joined to its decision (factors are
    required — evidence without a decision link cannot move weights).
    Router-provenance items are EXCLUDED (D5: never train on the
    router's own self-assessment). Each row carries a decay weight
    (trust_weight * time decay, half-life 90 days) and its evidence
    rowid, which is the calibration checkpoint. Sorted by time.
    """
    conn = connect(db_path)
    try:
        placeholders = ", ".join("?" * len(WEIGHT_SOURCES))
        rows = conn.execute(
            "SELECT rowid AS evidence_rowid, e.* FROM evidence e "
            "WHERE e.status='checked' AND e.verdict IN ('correct',"
            "'wrong') AND e.source_id IN (%s) "
            "ORDER BY e.created_at_ms" % placeholders,
            tuple(WEIGHT_SOURCES)).fetchall()
        dataset = []
        for row in rows:
            row = dict(row)
            if row.get("provenance") == "router":
                continue
            decision = conn.execute(
                "SELECT * FROM decisions WHERE decision_id=?",
                (row["subject_id"],)).fetchone()
            if decision is None:
                continue
            decision = dict(decision)
            if not decision.get("factors_json"):
                continue
            payload = json.loads(row["payload_json"])
            age_ms = now_ms() - row["created_at_ms"]
            weight = (row["trust_weight"]
                      * stats_mod.decay_weight(age_ms))
            dataset.append({
                "evidence_rowid": row["evidence_rowid"],
                "evidence_id": row["evidence_id"],
                "decision_id": row["subject_id"],
                "source_id": row["source_id"],
                "kind": decision["kind"],
                "verdict": row["verdict"],
                "decision": decision["decision"],
                "score": decision["score"],
                "factors": json.loads(decision["factors_json"]),
                "ranking": json.loads(decision["ranking_json"] or "[]"),
                "candidate_or_bucket": decision["candidate_or_bucket"],
                "created_at_ms": row["created_at_ms"],
                "trust_weight": row["trust_weight"],
                "weight": weight,
                "provenance": row.get("provenance", "human"),
                "payload": payload,
            })
        return dataset
    finally:
        conn.close()


def _rescore_candidate(row, weights, thresholds):
    """The decision the candidate row's factors would get under
    ``weights``/``thresholds``. Gated decisions (score None) stay
    gated — gates are weight-independent, so a quarantine or a
    dependency-blocked abstention cannot be re-scored into a route.
    Returns (decision, score)."""
    if row["score"] is None:
        return ("ABSTAIN", None)
    candidate = {
        "name": row["candidate_or_bucket"] or "candidate",
        "capability_match": row["factors"]["capability_match"],
        "performance": row["factors"]["performance"],
        "risk": row["factors"]["risk"],
        "health": row["factors"]["health"],
        "availability": row["factors"]["availability"],
        "track_record": row["factors"]["track_record"],
        "available": True, "policy_allowed": True,
        "dependencies_ready": True, "margin": None,
    }
    got = sentinel_mod.score_with_weights(candidate, weights, thresholds)
    return (got["decision"], got["score"])


def _rescore_bucket(row, weights, thresholds):
    """The bucket decision the row would get under new weights.

    Affinity is weight-independent, so the top bucket never changes —
    only its band does. The stored ranking's top entry carries the
    top affinity.
    """
    ranking = row["ranking"]
    if not ranking:
        return ("ABSTAIN", None, None)
    top = ranking[0]
    affinity = top.get("affinity")
    if affinity is None:
        return ("ABSTAIN", None, top.get("bucket"))
    total = (weights["capability_match"] * affinity
             + (weights["performance"] + weights["health"]
                + weights["availability"] + weights["track_record"])
             * 0.5
             + weights["risk"] * 0.0)
    total = round(total, 6)
    if total >= thresholds["route"]:
        decision = "ROUTE_PROPOSAL"
    elif total >= thresholds["review"]:
        decision = "REVIEW"
    else:
        decision = "ABSTAIN"
    return (decision, total, top.get("bucket"))


def error_under(weights, thresholds, rows):
    """Error rate of ``weights``/``thresholds`` on checked rows.

    A row is wrong when the decision the row would get under the
    proposed weights disagrees with the band/bucket the outcome
    implies. Returns {"error", "n", "n_candidate", "n_bucket",
    "candidate_error", "bucket_error"}.
    """
    n = 0
    wrong = 0
    n_cand = 0
    wrong_cand = 0
    n_buck = 0
    wrong_buck = 0
    for row in rows:
        if row["kind"] == "candidate":
            implied = _implied_band(row)
            if implied is None:
                continue
            decision, _score = _rescore_candidate(
                row, weights, thresholds)
            band = _band(decision)
            n += 1
            n_cand += 1
            if band != implied:
                wrong += 1
                wrong_cand += 1
        else:
            implied = _implied_bucket(row)
            if implied is None:
                continue
            decision, _score, bucket = _rescore_bucket(
                row, weights, thresholds)
            got_bucket = bucket if decision != "ABSTAIN" else \
                "UNCLASSIFIED_BUT_INDEXED"
            n += 1
            n_buck += 1
            if got_bucket != implied:
                wrong += 1
                wrong_buck += 1
    return {
        "error": (wrong / n) if n else None,
        "n": n,
        "n_candidate": n_cand,
        "n_bucket": n_buck,
        "candidate_error": (wrong_cand / n_cand) if n_cand else None,
        "bucket_error": (wrong_buck / n_buck) if n_buck else None,
    }


def propose_weights(current_weights, rows):
    """Propose new weights from per-factor predictive value.

    Step per factor: 0.10 * point-biserial correlation with
    correctness, clamped to +-0.05. Positive correlation means the
    factor separates correct from wrong decisions, so its weight
    grows; the same rule on the (negative) risk weight makes |risk|
    grow when risk predicts failure. Positive weights are then
    renormalised to sum 1.00; if any bound is violated the step is
    halved until it fits (or no step is proposed). Returns
    (new_weights, {"r_pb": {...}, "notes": [...]}).
    """
    candidate_rows = [r for r in rows if r["kind"] == "candidate"]
    notes = []
    if not candidate_rows:
        return dict(current_weights), {"r_pb": {}, "notes": [
            "no candidate rows: weights unchanged"]}
    labels = [1 if r["verdict"] == "correct" else 0
              for r in candidate_rows]
    weights_list = [r["weight"] for r in candidate_rows]
    r_pb = {}
    for factor in FACTORS:
        values = [r["factors"][factor] for r in candidate_rows]
        r_pb[factor] = stats_mod.point_biserial(
            values, labels, weights_list)
    deltas = {}
    for factor in FACTORS:
        r = r_pb[factor]
        if r is None:
            deltas[factor] = 0.0
        else:
            deltas[factor] = max(-MAX_FACTOR_MOVE,
                                 min(MAX_FACTOR_MOVE, 0.10 * r))
    scale = 1.0
    for _attempt in range(10):
        proposed = {f: round(current_weights[f] + scale * deltas[f], 6)
                    for f in FACTORS}
        # Renormalise positive weights to sum 1.00.
        pos_sum = sum(proposed[f] for f in FACTORS
                      if f != "risk")
        if pos_sum <= 0:
            notes.append("positive weights sum <= 0; no step")
            return dict(current_weights), {"r_pb": r_pb, "notes": notes}
        for f in FACTORS:
            if f != "risk":
                proposed[f] = round(proposed[f] / pos_sum, 6)
        # Fix rounding drift on the largest positive weight.
        drift = round(1.0 - sum(proposed[f] for f in FACTORS
                                if f != "risk"), 6)
        if drift:
            largest = max((f for f in FACTORS if f != "risk"),
                          key=lambda f: proposed[f])
            proposed[largest] = round(proposed[largest] + drift, 6)
        moves = {f: abs(proposed[f] - current_weights[f])
                 for f in FACTORS}
        total = sum(moves.values())
        if (max(moves.values()) <= MAX_FACTOR_MOVE
                and total <= MAX_TOTAL_WEIGHT_MOVE):
            if scale < 1.0:
                notes.append("step scaled to %.3f to fit the bounds"
                             % scale)
            return proposed, {"r_pb": r_pb, "notes": notes}
        scale *= 0.5
    notes.append("no step fits the bounds; weights unchanged")
    return dict(current_weights), {"r_pb": r_pb, "notes": notes}


def propose_thresholds(rows, current_thresholds, weights, costs=None):
    """Cost-weighted threshold search over the checked set (A5).

    ``weights`` are the weights the thresholds will run under (the
    proposed weights) — each row is re-scored under them, then banded
    by the candidate thresholds. Grid: route in [0.50, 0.80], review
    in [0.30, 0.60], step 0.01, review at least 0.05 below route.
    Cost per row: a proposed band matching the implied band costs 0;
    a proposed REVIEW costs costs["review"] (human time);
    route-when-abstain-implied costs costs["false_route"];
    abstain-when-route-implied costs costs["false_abstain"]. Ties go
    to the thresholds closest to the current ones. The winning move
    is then clamped to the bounds (|d route| <= 0.05, |d review| <=
    0.05, total <= 0.05). Returns (thresholds, {"cost_before",
    "cost_after", "best_unbounded", "notes"}).
    """
    costs = costs or DEFAULT_COSTS
    usable = []
    for row in rows:
        if row["kind"] != "candidate":
            continue
        implied = _implied_band(row)
        if implied is None or row["score"] is None:
            continue
        usable.append((row, implied))

    def total_cost(thresholds):
        cost = 0.0
        for row, implied in usable:
            decision, _score = _rescore_candidate(
                row, weights, thresholds)
            band = _band(decision)
            if band == implied:
                continue
            if band == "review":
                cost += costs["review"]
            elif band == "route":
                cost += costs["false_route"]
            else:
                cost += costs["false_abstain"]
        return cost

    if not usable:
        return dict(current_thresholds), {
            "cost_before": None, "cost_after": None,
            "best_unbounded": None,
            "notes": ["no usable rows for threshold search"]}
    cost_before = total_cost(current_thresholds)
    best = None
    best_cost = None
    route = 0.50
    while route <= 0.8001:
        review = 0.30
        while review <= 0.6001 and review <= route - 0.05:
            candidate = {"route": round(route, 2),
                         "review": round(review, 2)}
            cost = total_cost(candidate)
            distance = (abs(candidate["route"]
                            - current_thresholds["route"])
                        + abs(candidate["review"]
                              - current_thresholds["review"]))
            key = (cost, distance)
            if best_cost is None or key < best_cost:
                best_cost = key
                best = candidate
            review += 0.01
        route += 0.01
    best_unbounded = dict(best)
    # Clamp the move to the bounds.
    clamped = {}
    for key in ("route", "review"):
        delta = best[key] - current_thresholds[key]
        delta = max(-MAX_TOTAL_THRESHOLD_MOVE,
                    min(MAX_TOTAL_THRESHOLD_MOVE, delta))
        clamped[key] = round(current_thresholds[key] + delta, 2)
    total_move = (abs(clamped["route"] - current_thresholds["route"])
                  + abs(clamped["review"] - current_thresholds["review"]))
    if total_move > MAX_TOTAL_THRESHOLD_MOVE:
        # Shrink both moves proportionally to fit the total.
        factor = MAX_TOTAL_THRESHOLD_MOVE / total_move
        for key in ("route", "review"):
            delta = (clamped[key] - current_thresholds[key]) * factor
            clamped[key] = round(current_thresholds[key] + delta, 2)
    cost_after = total_cost(clamped)
    notes = []
    if best_unbounded != clamped:
        notes.append("best thresholds %s clamped to %s by the bounds"
                     % (best_unbounded, clamped))
    return clamped, {"cost_before": cost_before,
                     "cost_after": cost_after,
                     "best_unbounded": best_unbounded,
                     "notes": notes}


def fit_platt_heldout(rows):
    """Platt scaling fitted on the training two-thirds, evaluated on
    the held-out third (A2). Diagnostic only — the fitted map is
    recorded, never applied to the scorer. Returns a dict with the
    Platt parameters and holdout Brier/ECE/AUC for the raw score vs
    the Platt-mapped probability."""
    usable = [r for r in rows if r["kind"] == "candidate"
              and r["score"] is not None]
    if len(usable) < 15:
        return {"platt": None, "n_train": 0, "n_holdout": 0,
                "note": "fewer than 15 usable rows"}
    ordered = sorted(usable, key=lambda r: r["created_at_ms"])
    split = (2 * len(ordered)) // 3
    train = ordered[:split]
    holdout = ordered[split:]
    train_scores = [r["score"] for r in train]
    train_labels = [1 if r["verdict"] == "correct" else 0 for r in train]
    platt = stats_mod.fit_platt(train_scores, train_labels)
    hold_scores = [min(max(r["score"], 0.0), 1.0) for r in holdout]
    hold_labels = [1 if r["verdict"] == "correct" else 0 for r in holdout]
    result = {"platt": platt, "n_train": len(train),
              "n_holdout": len(holdout),
              "brier_raw": stats_mod.brier_score(hold_scores, hold_labels),
              "auc_raw": stats_mod.auc(hold_scores, hold_labels)}
    ece_raw = stats_mod.expected_calibration_error(
        hold_scores, hold_labels)
    result["ece_raw"] = ece_raw["ece"] if ece_raw else None
    if platt is not None:
        hold_platt = [stats_mod.platt_probability(s, platt)
                      for s in hold_scores]
        result["brier_platt"] = stats_mod.brier_score(
            hold_platt, hold_labels)
        result["auc_platt"] = stats_mod.auc(hold_platt, hold_labels)
        ece_platt = stats_mod.expected_calibration_error(
            hold_platt, hold_labels)
        result["ece_platt"] = ece_platt["ece"] if ece_platt else None
    else:
        result["brier_platt"] = None
        result["auc_platt"] = None
        result["ece_platt"] = None
    return result


def shadow_eval(weights, thresholds, rows, live_weights,
                live_thresholds):
    """Shadow evaluation (D2): score the checked set under the
    proposed weights and compare with the live weights. The shadow
    result is logged, never acted on. Returns {"agreement",
    "error_live", "error_proposed", "n"}."""
    live = error_under(live_weights, live_thresholds, rows)
    proposed = error_under(weights, thresholds, rows)
    agree = 0
    n = 0
    for row in rows:
        if row["kind"] != "candidate" or row["score"] is None:
            continue
        old_decision, _ = _rescore_candidate(
            row, live_weights, live_thresholds)
        new_decision, _ = _rescore_candidate(
            row, weights, thresholds)
        n += 1
        if old_decision == new_decision:
            agree += 1
    return {"agreement": (agree / n) if n else None,
            "error_live": live["error"],
            "error_proposed": proposed["error"],
            "n": n}


def mine_guards(rows):
    """Constraint mining (D4): recurring failure clusters become
    deterministic-guard PROPOSALS, never auto-applied.

    A guard is proposed when every row on one side of a factor
    threshold is wrong (n >= 3), or when one candidate/bucket has
    >= 3 wrong rows and no correct ones. Returns a list of
    {"condition", "action": "REVIEW", "n", "evidence_ids"}.
    """
    guards = []
    candidate_rows = [r for r in rows if r["kind"] == "candidate"]
    for factor in FACTORS:
        values = sorted({r["factors"][factor] for r in candidate_rows})
        if len(values) < 2:
            continue
        for value in values:
            above = [r for r in candidate_rows
                     if r["factors"][factor] > value]
            below = [r for r in candidate_rows
                     if r["factors"][factor] < value]
            for group, direction in ((above, ">"), (below, "<")):
                if len(group) >= 3 and all(
                        r["verdict"] == "wrong" for r in group):
                    guards.append({
                        "condition": "%s %s %.3f" % (factor, direction,
                                                    value),
                        "action": "REVIEW",
                        "n": len(group),
                        "evidence_ids": [r["evidence_id"]
                                         for r in group],
                    })
    clusters = {}
    for row in rows:
        key = (row["kind"], row["candidate_or_bucket"])
        clusters.setdefault(key, []).append(row)
    for (kind, target), group in clusters.items():
        if len(group) >= 3 and all(r["verdict"] == "wrong"
                                   for r in group):
            guards.append({
                "condition": "all %d checked %s rows for %r wrong"
                             % (len(group), kind, target),
                "action": "REVIEW",
                "n": len(group),
                "evidence_ids": [r["evidence_id"] for r in group],
            })
    # De-duplicate by condition, keep the largest clusters first.
    seen = {}
    for guard in guards:
        seen[guard["condition"]] = guard
    guards = sorted(seen.values(), key=lambda g: -g["n"])[:10]
    return guards


def check_drift(db_path, rows):
    """Drift over the checked set: PSI on scores + DDM on the error
    stream (B1/B2). Reference = oldest half of scored rows, current =
    newest half. Returns {"psi", "psi_band", "ddm", "n_reference",
    "n_current"}."""
    scored = sorted([r for r in rows if r["score"] is not None],
                    key=lambda r: r["created_at_ms"])
    psi = None
    n_ref = 0
    n_cur = 0
    if len(scored) >= 60:
        half = len(scored) // 2
        reference = [r["score"] for r in scored[:half]]
        current = [r["score"] for r in scored[half:]]
        n_ref, n_cur = len(reference), len(current)
        psi = stats_mod.population_stability_index(reference, current)
    errors = [1 if r["verdict"] == "wrong" else 0
              for r in sorted(rows, key=lambda r: r["created_at_ms"])]
    ddm = stats_mod.ddm_status(errors)
    return {"psi": psi,
            "psi_band": stats_mod.psi_band(psi),
            "ddm": ddm,
            "n_reference": n_ref,
            "n_current": n_cur}


def _movement(weights_before, weights_after, thresholds_before,
              thresholds_after):
    """Total movement of one update (weights + thresholds)."""
    total = sum(abs(weights_after[f] - weights_before[f])
                for f in FACTORS)
    total += abs(thresholds_after["route"]
                 - thresholds_before["route"])
    total += abs(thresholds_after["review"]
                 - thresholds_before["review"])
    return round(total, 6)


def _load_plan_digest():
    """The core's plan_digest (exact-plan binding for proposals)."""
    core_dir = Path(__file__).resolve().parent.parent / "handoff-core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from agios.approvals import plan_digest
    return plan_digest


def _emit_proposal(db_path, action_type, scope, parameters, reasons,
                   evidence_seq_max, extra=None, link_ledger=True):
    """Store a REVIEW proposal in the Handoff Core approval shape.

    plan_hash is the core's plan_digest(action_type, scope,
    parameters), so a later ``require_approval`` call verifies the
    exact plan. An open proposal with the same plan hash is returned
    instead of duplicated. Returns the proposal row dict.
    """
    extra = extra or {}
    plan_digest = _load_plan_digest()
    digest = plan_digest(action_type, scope, parameters)
    conn = connect(db_path)
    try:
        existing = conn.execute(
            "SELECT * FROM review_proposals WHERE plan_hash=? "
            "AND status='open'", (digest,)).fetchone()
        if existing is not None:
            return dict(existing)
        proposal_id = new_id("prp")
        created = now_ms()
        content = {
            "proposal_id": proposal_id,
            "created_at_ms": created,
            "action_type": action_type,
            "scope": scope,
            "parameters_json": canonical_json(parameters),
            "plan_hash": digest,
            "evidence_seq_max": evidence_seq_max,
        }
        content["record_hash"] = compute_record_hash(
            "review_proposals", content)
        conn.execute(
            "INSERT INTO review_proposals VALUES(?,?,?,?,?,?,?,?,?"
            ",?,?,?)",
            (proposal_id, created, action_type, scope,
             canonical_json(parameters), digest, "open", None,
             evidence_seq_max, content["record_hash"], None, None))
        conn.commit()
    finally:
        conn.close()
    # Ledger the proposal (outside the insert transaction above).
    ledger_mod.append_linked_event(
        db_path, "review_proposals", proposal_id,
        "calibration.review_proposed",
        {"proposal_id": proposal_id, "action_type": action_type,
         "scope": scope, "reasons": reasons,
         "evidence_seq_max": evidence_seq_max,
         "extra": extra}) if link_ledger else None
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM review_proposals WHERE proposal_id=?",
            (proposal_id,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def _apply(db_path, weights_after, thresholds_after, kind,
           approval_id, reasons, evidence, reverts_calibration_id=None,
           stage="live", canary_buckets=None,
           cumulative_drift_override=None, link_ledger=True):
    """The single apply path for auto / review / rollback updates.

    Writes the calibration row (with before/after, errors, shadow,
    sentinel, Platt, rollback criteria, revert marker), the release
    manifest entry, and the new state. Returns the calibration row.
    """
    state = get_state(db_path)
    weights_before = dict(state["balanced_weights"])
    thresholds_before = dict(state["thresholds"])
    movement = _movement(weights_before, weights_after,
                         thresholds_before, thresholds_after)
    if cumulative_drift_override is not None:
        cumulative = cumulative_drift_override
    else:
        cumulative = round(state.get("cumulative_drift", 0.0)
                           + movement, 6)
    calibration_id = new_id("cal")
    created = now_ms()
    rollback_criteria = {
        "max_error": (round(evidence["error_after"] + 0.05, 4)
                      if evidence.get("error_after") is not None
                      else None),
        "min_n": 30,
        "psi_limit": DRIFT_PSI_LIMIT,
        "window": "next 30 checked outcomes",
        "rule": ("recommend rollback if the error on the next 30 "
                 "checked outcomes exceeds max_error, or PSI >= "
                 "psi_limit"),
    }
    manifest = {
        "weights": dict(weights_after),
        "thresholds": dict(thresholds_after),
        "formula_version": state.get("formula_version"),
        "calibration_version": state.get("calibration_version"),
        "sentinel_version": state.get("sentinel_version"),
        "stage": stage,
        "canary_buckets": canary_buckets,
    }
    conn = connect(db_path)
    try:
        releases = conn.execute(
            "SELECT COUNT(*) AS n FROM releases").fetchone()["n"]
        version = "weights/%d" % (releases + 1)
        content = {
            "calibration_id": calibration_id,
            "kind": kind,
            "created_at_ms": created,
            "weights_before_json": canonical_json(weights_before),
            "weights_after_json": canonical_json(weights_after),
            "thresholds_before_json": canonical_json(thresholds_before),
            "thresholds_after_json": canonical_json(thresholds_after),
            "sample_size": evidence.get("sample_size", 0),
            "routing_sample_size": evidence.get("routing_sample_size",
                                                0),
            "error_before": evidence.get("error_before"),
            "error_after": evidence.get("error_after"),
            "holdout_error_before": evidence.get(
                "holdout_error_before"),
            "holdout_error_after": evidence.get("holdout_error_after"),
            "evidence_seq_max": evidence.get("evidence_seq_max", 0),
            "reasons_json": canonical_json(reasons),
            "approval_id": approval_id,
            "reverts_calibration_id": reverts_calibration_id,
            "release_id": version,
            "stage": stage,
            "canary_buckets_json": canonical_json(canary_buckets)
                if canary_buckets is not None else None,
            "rollback_criteria_json": canonical_json(rollback_criteria),
            "shadow_json": canonical_json(evidence.get("shadow")),
            "sentinel_json": canonical_json(evidence.get("sentinel")),
            "platt_json": canonical_json(evidence.get("platt")),
            "cumulative_drift": cumulative,
            "movement": movement,
        }
        content["record_hash"] = compute_record_hash(
            "calibrations", content)
        columns = ", ".join(content.keys())
        placeholders = ", ".join("?" * len(content))
        conn.execute(
            "INSERT INTO calibrations(%s) VALUES(%s)"
            % (columns, placeholders), tuple(content.values()))
        conn.commit()
    finally:
        conn.close()
    from .store import add_release
    add_release(db_path, version, manifest, stage,
                approval_id=approval_id,
                parent_release_id=state.get("release_id"),
                link_ledger=link_ledger)
    update_state(
        db_path,
        balanced_weights=dict(weights_after),
        thresholds=dict(thresholds_after),
        last_evidence_seq=evidence.get(
            "evidence_seq_max", state.get("last_evidence_seq", 0)),
        last_calibration_id=calibration_id,
        cumulative_drift=cumulative,
        release_id=version)
    ledger_mod.append_linked_event(
        db_path, "calibrations", calibration_id,
        "calibration.applied",
        {"calibration_id": calibration_id, "kind": kind,
         "weights_before": weights_before,
         "weights_after": weights_after,
         "thresholds_before": thresholds_before,
         "thresholds_after": thresholds_after,
         "movement": movement, "cumulative_drift": cumulative,
         "release_id": version,
         "reverts_calibration_id": reverts_calibration_id,
         "approval_id": approval_id}) if link_ledger else None
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM calibrations WHERE calibration_id=?",
            (calibration_id,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def _set_frozen(db_path, frozen, reason, link_ledger=True):
    update_state(db_path, frozen=frozen, freeze_reason=reason)
    if link_ledger:
        ledger_mod.append_linked_event(
            db_path, "calibration-state", "state",
            "calibration.frozen" if frozen else "calibration.unfrozen",
            {"frozen": frozen, "reason": reason})


def freeze(db_path, reason):
    """Freeze the loop: no auto-apply until a human unfreezes."""
    _set_frozen(db_path, True, reason)


def unfreeze(db_path, reason, actor_id="human"):
    """Unfreeze the loop (human action, ledgered)."""
    _set_frozen(db_path, False, reason)
    ledger_mod.append_linked_event(
        db_path, "calibration-state", "state",
        "calibration.unfrozen_by",
        {"actor_id": actor_id, "reason": reason})


def kill(db_path, reason):
    """Kill switch: halt all calibration updates (G7)."""
    update_state(db_path, killed=True, kill_reason=reason)
    ledger_mod.append_linked_event(
        db_path, "calibration-state", "state", "calibration.killed",
        {"reason": reason})


def unkill(db_path, reason, actor_id="human"):
    """Clear the kill switch (human action, ledgered)."""
    update_state(db_path, killed=False, kill_reason=None)
    ledger_mod.append_linked_event(
        db_path, "calibration-state", "state", "calibration.unkilled",
        {"actor_id": actor_id, "reason": reason})


def calibrate(db_path, dry_run=False):
    """Run one calibration pass. Returns a result dict.

    Status values: "applied" (weights updated), "review" (a REVIEW
    proposal was emitted and nothing applied), "no-op" (no new
    checked outcomes), "killed", "frozen", "stale" (dead-man's
    switch tripped — a REVIEW proposal was also emitted).
    """
    state = get_state(db_path)
    if state.get("killed"):
        return {"status": "killed",
                "reason": state.get("kill_reason")}
    if state.get("frozen"):
        return {"status": "frozen",
                "reason": state.get("freeze_reason")}
    if not dry_run:
        check_summary = checker_mod.check_new(db_path)
    else:
        check_summary = {"dry_run": True}
    state = get_state(db_path)
    # (i) Dead-man's switch: the loop must have run successfully
    # recently, or its data is stale.
    last_heartbeat = state.get("last_heartbeat_ms")
    deadman_ms = state.get("deadman_days", 7) * 24 * 60 * 60 * 1000
    if last_heartbeat is not None and \
            (now_ms() - last_heartbeat) > deadman_ms:
        reasons = ["dead-man's switch: no successful loop run in %d "
                   "days (last heartbeat %d ms ago); data may be "
                   "stale" % (state.get("deadman_days", 7),
                              now_ms() - last_heartbeat)]
        proposal = None
        if not dry_run:
            proposal = _emit_proposal(
                db_path, "calibration.apply", "calibration",
                {"weights": state["balanced_weights"],
                 "thresholds": state["thresholds"]},
                reasons, state.get("last_evidence_seq", 0))
        return {"status": "stale", "reasons": reasons,
                "check": check_summary,
                "proposal_id": proposal["proposal_id"]
                if proposal else None}
    dataset = build_checked_dataset(db_path)
    last_seq = state.get("last_evidence_seq", 0)
    n_new = sum(1 for r in dataset
                if r["evidence_rowid"] > last_seq)
    if n_new == 0:
        return {"status": "no-op", "check": check_summary,
                "n_checked": len(dataset)}
    evidence_seq_max = max(r["evidence_rowid"] for r in dataset)
    # (a) Minimum sample.
    if n_new < MIN_NEW_CHECKED:
        reasons = ["below minimum sample: %d newly checked outcomes, "
                   "need %d" % (n_new, MIN_NEW_CHECKED)]
        proposal = None
        if not dry_run:
            proposal = _emit_proposal(
                db_path, "calibration.apply", "calibration",
                {"weights": state["balanced_weights"],
                 "thresholds": state["thresholds"]},
                reasons, evidence_seq_max)
        return {"status": "review", "reasons": reasons,
                "n_new": n_new, "check": check_summary,
                "proposal_id": proposal["proposal_id"]
                if proposal else None}
    live_weights = dict(state["balanced_weights"])
    live_thresholds = dict(state["thresholds"])
    # Split: the holdout is the most recent third, by time.
    ordered = sorted(dataset, key=lambda r: r["created_at_ms"])
    split = (2 * len(ordered)) // 3
    holdout = ordered[split:]
    error_live = error_under(live_weights, live_thresholds, dataset)
    holdout_live = error_under(live_weights, live_thresholds, holdout)
    proposed_weights, weight_info = propose_weights(
        live_weights, dataset)
    proposed_thresholds, threshold_info = propose_thresholds(
        dataset, live_thresholds, proposed_weights)
    error_prop = error_under(proposed_weights, proposed_thresholds,
                             dataset)
    holdout_prop = error_under(proposed_weights, proposed_thresholds,
                               holdout)
    shadow = shadow_eval(proposed_weights, proposed_thresholds,
                         dataset, live_weights, live_thresholds)
    platt = fit_platt_heldout(dataset)
    guards = mine_guards(dataset)
    evidence = {
        "sample_size": len(dataset),
        "routing_sample_size": n_new,
        "error_before": error_live["error"],
        "error_after": error_prop["error"],
        "holdout_error_before": holdout_live["error"],
        "holdout_error_after": holdout_prop["error"],
        "evidence_seq_max": evidence_seq_max,
        "shadow": shadow,
        "sentinel": None,
        "platt": platt,
        "guards": guards,
        "weight_info": weight_info,
        "threshold_info": threshold_info,
    }
    reasons = []
    # (b) Clear improvement, on the checked set and the holdout.
    err_before = error_live["error"]
    err_after = error_prop["error"]
    if err_before is None or err_after is None:
        reasons.append("error is undefined on the checked set "
                       "(no usable rows)")
    else:
        rel = ((err_before - err_after) / err_before
               if err_before > 0 else 0.0)
        absolute = err_before - err_after
        if rel < REL_ERROR_REDUCTION or absolute < ABS_ERROR_REDUCTION:
            reasons.append(
                "improvement below the noise floor: relative %.3f "
                "(need >= %.2f), absolute %.3f (need >= %.2f)"
                % (rel, REL_ERROR_REDUCTION, absolute,
                   ABS_ERROR_REDUCTION))
        hold_before = holdout_live["error"]
        hold_after = holdout_prop["error"]
        if (hold_before is not None and hold_after is not None
                and hold_after > hold_before):
            reasons.append(
                "holdout error worse under the proposal: %.3f -> %.3f"
                % (hold_before, hold_after))
    # (c)+(d) Bounds.
    moves = {f: abs(proposed_weights[f] - live_weights[f])
             for f in FACTORS}
    total_weight_move = sum(moves.values())
    total_threshold_move = (
        abs(proposed_thresholds["route"] - live_thresholds["route"])
        + abs(proposed_thresholds["review"]
              - live_thresholds["review"]))
    if max(moves.values()) > MAX_FACTOR_MOVE:
        reasons.append("a factor moves more than %.2f in one update"
                       % MAX_FACTOR_MOVE)
    if total_weight_move > MAX_TOTAL_WEIGHT_MOVE:
        reasons.append("total weight movement %.3f exceeds %.2f"
                       % (total_weight_move, MAX_TOTAL_WEIGHT_MOVE))
    if total_threshold_move > MAX_TOTAL_THRESHOLD_MOVE:
        reasons.append("total threshold movement %.3f exceeds %.2f"
                       % (total_threshold_move,
                          MAX_TOTAL_THRESHOLD_MOVE))
    movement = _movement(live_weights, proposed_weights,
                         live_thresholds, proposed_thresholds)
    cumulative_after = round(state.get("cumulative_drift", 0.0)
                             + movement, 6)
    if cumulative_after > state.get("drift_budget", 0.50):
        reasons.append("cumulative drift %.3f would exceed the budget "
                       "%.2f" % (cumulative_after,
                                 state.get("drift_budget", 0.50)))
    # (f) Tightening-only.
    if proposed_thresholds["route"] < live_thresholds["route"]:
        reasons.append("route threshold would decrease (loosening): "
                       "%.2f -> %.2f"
                       % (live_thresholds["route"],
                          proposed_thresholds["route"]))
    if abs(proposed_weights["risk"]) < abs(live_weights["risk"]):
        reasons.append("|risk weight| would decrease (loosening)")
    # (h) Sentinel / golden set.
    sentinel_result = None
    if not dry_run:
        sentinel_result = sentinel_mod.check_sentinel(
            db_path, proposed_weights, proposed_thresholds)
        evidence["sentinel"] = sentinel_result
        if not sentinel_result["hash_ok"]:
            reasons.append("golden-set file hash mismatch: the file "
                           "changed outside the versioned path")
            freeze(db_path, "golden-set hash mismatch")
            proposal = _emit_proposal(
                db_path, "calibration.apply", "calibration",
                {"weights": proposed_weights,
                 "thresholds": proposed_thresholds},
                reasons, evidence_seq_max,
                extra={"sentinel": sentinel_result})
            return {"status": "frozen", "reasons": reasons,
                    "n_new": n_new, "evidence": evidence,
                    "proposal_id": proposal["proposal_id"]}
        if not sentinel_result["gate_passed"]:
            reasons.append(
                "golden set failed: %d/%d cases, %d safety-critical "
                "failures" % (sentinel_result["passed"],
                              sentinel_result["cases_n"],
                              sentinel_result["safety_failed"]))
    # (g) Drift: alarm freezes, warning goes to review.
    drift = check_drift(db_path, dataset)
    evidence["drift"] = drift
    if drift["psi"] is not None and drift["psi"] >= DRIFT_PSI_LIMIT:
        reasons.append("PSI %.3f >= %.2f (significant drift)"
                       % (drift["psi"], DRIFT_PSI_LIMIT))
        if not dry_run:
            freeze(db_path, "drift alarm: PSI %.3f"
                   % drift["psi"])
            proposal = _emit_proposal(
                db_path, "calibration.apply", "calibration",
                {"weights": proposed_weights,
                 "thresholds": proposed_thresholds},
                reasons, evidence_seq_max,
                extra={"drift": drift, "sentinel": sentinel_result})
            return {"status": "frozen", "reasons": reasons,
                    "n_new": n_new, "evidence": evidence,
                    "proposal_id": proposal["proposal_id"]}
    if drift["ddm"]["status"] == "drift":
        reasons.append("DDM drift on the checker error stream")
        if not dry_run:
            freeze(db_path, "drift alarm: DDM drift")
            proposal = _emit_proposal(
                db_path, "calibration.apply", "calibration",
                {"weights": proposed_weights,
                 "thresholds": proposed_thresholds},
                reasons, evidence_seq_max,
                extra={"drift": drift, "sentinel": sentinel_result})
            return {"status": "frozen", "reasons": reasons,
                    "n_new": n_new, "evidence": evidence,
                    "proposal_id": proposal["proposal_id"]}
    if drift["ddm"]["status"] == "warning":
        reasons.append("DDM warning on the checker error stream")
    if reasons:
        proposal = None
        if not dry_run:
            proposal = _emit_proposal(
                db_path, "calibration.apply", "calibration",
                {"weights": proposed_weights,
                 "thresholds": proposed_thresholds},
                reasons, evidence_seq_max,
                extra={"drift": drift, "sentinel": sentinel_result,
                       "shadow": shadow, "platt": platt,
                       "guards": guards})
        return {"status": "review", "reasons": reasons,
                "n_new": n_new, "evidence": evidence,
                "proposal_id": proposal["proposal_id"]
                if proposal else None}
    if dry_run:
        return {"status": "would-apply", "n_new": n_new,
                "evidence": evidence,
                "proposed_weights": proposed_weights,
                "proposed_thresholds": proposed_thresholds}
    row = _apply(db_path, proposed_weights, proposed_thresholds,
                 "auto", None, ["all auto-apply gates passed"],
                 evidence)
    return {"status": "applied", "n_new": n_new,
            "calibration_id": row["calibration_id"],
            "release_id": row["release_id"],
            "weights_after": proposed_weights,
            "thresholds_after": proposed_thresholds,
            "evidence": evidence}


def apply_review(db_path, proposal_id, approval_id, actor_id):
    """Apply an open REVIEW proposal after a human approval.

    The approval must bind the proposal's exact plan (action_type,
    scope, parameters) via the core's ``require_approval``; it is
    consumed on success. Returns the calibration row.
    """
    core_dir = Path(__file__).resolve().parent.parent / "handoff-core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from agios.approvals import require_approval
    conn = connect(db_path)
    try:
        proposal = conn.execute(
            "SELECT * FROM review_proposals WHERE proposal_id=?",
            (proposal_id,)).fetchone()
        if proposal is None:
            raise ValueError("no such proposal: %r" % proposal_id)
        proposal = dict(proposal)
        if proposal["status"] != "open":
            raise ValueError("proposal %s is %s, not open"
                             % (proposal_id, proposal["status"]))
        parameters = json.loads(proposal["parameters_json"])
    finally:
        conn.close()
    require_approval(db_path, approval_id, actor_id,
                     proposal["action_type"], proposal["scope"],
                     parameters, consume=True)
    weights = parameters["weights"]
    thresholds = parameters["thresholds"]
    canary = parameters.get("canary_buckets")
    dataset = build_checked_dataset(db_path)
    live_weights = get_state(db_path)["balanced_weights"]
    live_thresholds = get_state(db_path)["thresholds"]
    evidence = {
        "sample_size": len(dataset),
        "routing_sample_size": len(dataset),
        "error_before": error_under(
            live_weights, live_thresholds, dataset)["error"],
        "error_after": error_under(
            weights, thresholds, dataset)["error"],
        "holdout_error_before": None,
        "holdout_error_after": None,
        "evidence_seq_max": proposal["evidence_seq_max"],
        "shadow": None, "sentinel": None, "platt": None,
    }
    row = _apply(db_path, weights, thresholds, "review", approval_id,
                 ["human-approved proposal %s" % proposal_id],
                 evidence, stage="canary" if canary else "live",
                 canary_buckets=canary)
    conn = connect(db_path)
    try:
        conn.execute(
            "UPDATE review_proposals SET status='applied', "
            "calibration_id=? WHERE proposal_id=?",
            (row["calibration_id"], proposal_id))
        conn.commit()
    finally:
        conn.close()
    return row


def rollback(db_path, calibration_id=None, approval_id=None,
             actor_id="human", dry_run=False):
    """Restore the weights/thresholds from before a calibration.

    The plan (what would be restored) is returned by a dry run so
    the human can issue an approval binding exactly that plan; a
    real rollback requires ``approval_id`` for action
    'calibration.rollback' with the same parameters. The rollback
    itself is a calibration row (kind 'rollback') with a revert
    marker, so it is itself reversible. Returns the plan (dry run)
    or the new calibration row.
    """
    conn = connect(db_path)
    try:
        if calibration_id is None:
            target = conn.execute(
                "SELECT * FROM calibrations WHERE kind IN ('auto',"
                "'review') ORDER BY created_at_ms DESC LIMIT 1"
                ).fetchone()
        else:
            target = conn.execute(
                "SELECT * FROM calibrations WHERE calibration_id=?",
                (calibration_id,)).fetchone()
        if target is None:
            raise ValueError("no calibration to roll back")
        target = dict(target)
    finally:
        conn.close()
    weights = json.loads(target["weights_before_json"])
    thresholds = json.loads(target["thresholds_before_json"])
    parameters = {"reverts_calibration_id":
                  target["calibration_id"],
                  "weights": weights, "thresholds": thresholds}
    if dry_run:
        return {"plan": parameters, "target": target}
    if approval_id is None:
        raise ValueError("rollback requires an approval id "
                         "(run with dry_run=True to see the plan)")
    core_dir = Path(__file__).resolve().parent.parent / "handoff-core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from agios.approvals import require_approval
    require_approval(db_path, approval_id, actor_id,
                     "calibration.rollback", "calibration",
                     parameters, consume=True)
    dataset = build_checked_dataset(db_path)
    state = get_state(db_path)
    cumulative = round(
        max(0.0, (target.get("cumulative_drift") or 0.0)
            - (target.get("movement") or 0.0)), 6)
    evidence = {
        "sample_size": len(dataset),
        "routing_sample_size": len(dataset),
        "error_before": error_under(
            state["balanced_weights"], state["thresholds"],
            dataset)["error"],
        "error_after": error_under(weights, thresholds,
                                   dataset)["error"],
        "holdout_error_before": None,
        "holdout_error_after": None,
        "evidence_seq_max": state.get("last_evidence_seq", 0),
        "shadow": None, "sentinel": None, "platt": None,
    }
    row = _apply(db_path, weights, thresholds, "rollback",
                 approval_id,
                 ["rollback of %s" % target["calibration_id"]],
                 evidence,
                 reverts_calibration_id=target["calibration_id"],
                 cumulative_drift_override=cumulative)
    return row


def release_manifest(db_path):
    """The versioned release manifest (D3): every release, newest
    first, with manifest hashes."""
    from .store import list_releases
    return [{
        "release_id": r["release_id"],
        "version": r["version"],
        "created_at_ms": r["created_at_ms"],
        "manifest_sha256": r["manifest_sha256"],
        "stage": r["stage"],
        "approval_id": r["approval_id"],
        "parent_release_id": r["parent_release_id"],
        "manifest": json.loads(r["manifest_json"]),
    } for r in list_releases(db_path)]
