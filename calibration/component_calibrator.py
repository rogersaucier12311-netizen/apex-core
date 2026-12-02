"""Generic per-component calibration engine.

One loop per component (Roger, 2026-12-01 23:36 EST: the continuous
update system applies to EVERY aspect of the build individually).
Each component keeps its OWN state, releases, calibration history
and evidence checkpoint in the store — no shared pool, so
calibrating one component never moves another, and a freeze/kill
on one never affects another or the router.

The gates are the SAME as the router loop, per component:
  (a) >= 30 newly checked outcomes for that component since its
      last calibration (per-component last_evidence_seq — never the
      global one);
  (b) clear improvement: error down >= 10% relative AND >= 0.02
      absolute on the checked set AND holdout (most recent third)
      not worse;
  (c) no parameter moves more than its ``step`` in one update;
  (d) total normalised movement (sum over params of
      |move|/(max-min)) <= 0.20 in one update AND cumulative drift
      from the v1 baseline within the 0.50 budget;
  (e) ledgered with before/after params, errors, shadow, sentinel,
      revert marker + a component release manifest entry;
  (f) tightening-only: a parameter with a ``tighten`` direction may
      only move that way on auto-apply — a move the other way goes
      to REVIEW;
  (g) no significant drift: PSI < 0.25 and DDM not in 'drift' on
      the component's checked stream — an alarm FREEZES that
      component only (never the router, never other components)
      and goes to REVIEW, never recalibrates;
  (h) the component's golden set passes (0 safety-critical
      regressions; non-safety within max(1, 10%)); a golden-file
      hash mismatch freezes that component + REVIEW;
  (i) dead-man's switch per component (last successful run for
      that component within 7 days — per-component heartbeat job
      "calibration-loop:<component>");
  (j) not killed/frozen (per-component kill/freeze, reusing the
      same ledgered pattern as the router loop).

Any gate failure -> REVIEW proposal via the existing _emit_proposal
machinery with scope "calibration:<component>" and action_type
"calibration.apply", parameters {"component_id": ..., "params":
{...}} — dedup by plan_hash as before — and NOTHING applied.

Monitoring-only components (safe-run, handoff-core) NEVER
auto-apply: calibrate_component computes their metrics and, only
when a stated alert condition in the profile fires, emits a REVIEW
proposal; otherwise it returns {"status": "monitoring-only",
metrics, ...}.

Proposal mechanism for tunable components: coordinate search — for
each parameter, try +/-step (within min/max), keep the direction
that most reduces error_under on the checked set, then verify all
gates on the combined proposal (same as the router: propose, then
gate, then apply-or-review).

Error functions live in components.py and use checked evidence
rows (each row: verdict correct/wrong + payload with features +
params_at_decision). Where a component has no recorded outcome
data yet, error_under returns None and calibrate goes to REVIEW
with reason "no usable checked rows" — never invent data.

The "router" component id delegates to the router loop
(calibrator.calibrate / the global state) — the router loop is
NOT reimplemented here.
"""

import json
import sys
from pathlib import Path

from . import checker as checker_mod
from . import components as components_mod
from . import ledger as ledger_mod
from .calibrator import _emit_proposal, check_drift
from .components import COMPONENTS, MIN_NEW_CHECKED, get_component
from .store import (add_component_release, connect,
                    get_component_state, list_component_calibrations,
                    list_component_releases, list_proposals,
                    record_component_calibration,
                    record_component_sentinel_run,
                    update_component_state)
from .util import canonical_json, new_id, now_ms, sha256_bytes

REL_ERROR_REDUCTION = 0.10
ABS_ERROR_REDUCTION = 0.02
MAX_TOTAL_NORM_MOVEMENT = 0.20
DRIFT_PSI_LIMIT = 0.25
DEADMAN_DAYS = 7

GOLDEN_DIR = Path(__file__).resolve().parent / "golden"


def component_heartbeat_job(component_id):
    """Per-component heartbeat job name."""
    return "calibration-loop:%s" % component_id


def record_component_heartbeat(db_path, component_id, row_count=None,
                               error=None, success=True):
    """Record a heartbeat for one component's loop job and, on
    success, stamp the component state's last_heartbeat_ms (the
    per-component dead-man's switch reads it)."""
    from .store import record_heartbeat
    record_heartbeat(db_path, component_heartbeat_job(component_id),
                     86400, 21600, row_count=row_count, error=error,
                     success=success)
    if success:
        update_component_state(db_path, component_id,
                               last_heartbeat_ms=now_ms())


# ---------------------------------------------------------------------------
# Dataset
# ---------------------------------------------------------------------------

def build_component_dataset(db_path, component_id):
    """Checked "<component>_check" verdicts usable for calibration.

    One row per checked evidence item of that kind with verdict
    correct/wrong, from a source wired to the component in its
    profile. Router-provenance items are excluded (never train on
    self-assessment). Ordered by evidence rowid (insertion order),
    which is also the calibration checkpoint. Each row carries its
    parsed payload (features + expected + params_at_decision).
    """
    profile = get_component(component_id)
    if profile is None:
        raise ValueError("unknown component: %r" % component_id)
    allowed_sources = set(profile["sources"])
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT rowid AS evidence_rowid, e.* FROM evidence e "
            "WHERE e.status='checked' AND e.verdict IN ('correct',"
            "'wrong') AND e.kind=? ORDER BY e.rowid",
            ("%s_check" % component_id,)).fetchall()
        dataset = []
        for row in rows:
            row = dict(row)
            if row.get("provenance") == "router":
                continue
            if row["source_id"] not in allowed_sources:
                continue
            payload = json.loads(row["payload_json"])
            dataset.append({
                "evidence_rowid": row["evidence_rowid"],
                "evidence_id": row["evidence_id"],
                "source_id": row["source_id"],
                "verdict": row["verdict"],
                "created_at_ms": row["created_at_ms"],
                "trust_weight": row["trust_weight"],
                "score": None,
                "payload": payload,
                "params_at_decision": payload.get("params_at_decision"),
            })
        return dataset
    finally:
        conn.close()


def evaluate_component_error(component_id, params, rows):
    """Error of ``params`` on checked rows (components.error_under).

    Returns {"error", "n", "n_usable"}; error is None when there
    are no usable rows."""
    return components_mod.error_under(component_id, params, rows)


def propose_component_params(component_id, current_params, rows):
    """Coordinate search over the component's parameters.

    For each parameter, try current +/-step (clamped to [min, max],
    ints kept integral); keep the direction that most reduces
    error_under on the checked set. Returns (proposed_params,
    {"moves": {name: {"from", "to", "error_before", "error_after"}},
    "error_before", "error_after"}). A parameter that does not
    reduce the error does not move.
    """
    profile = get_component(component_id)
    current = dict(current_params)
    base = components_mod.error_under(component_id, current, rows)
    base_error = base["error"] if base else None
    proposed = dict(current)
    moves = {}
    if base_error is None:
        return proposed, {"moves": moves, "error_before": None,
                          "error_after": None,
                          "notes": ["no usable rows"]}
    for param in profile["parameters"]:
        name = param["name"]
        best_value = current[name]
        best_error = base_error
        for direction in (1, -1):
            candidate_value = current[name] + direction * param["step"]
            candidate_value = max(param["min"],
                                  min(param["max"], candidate_value))
            if param["type"] == "int":
                candidate_value = int(round(candidate_value))
            if candidate_value == current[name]:
                continue
            # Each parameter is judged on its OWN: the trial changes
            # only this parameter from the live values, so a move
            # that contributes nothing cannot ride along on another
            # parameter's improvement.
            trial = dict(current)
            trial[name] = candidate_value
            result = components_mod.error_under(
                component_id, trial, rows)
            if result["error"] is not None \
                    and result["error"] < best_error:
                best_error = result["error"]
                best_value = candidate_value
        if best_value != current[name]:
            moves[name] = {"from": current[name], "to": best_value,
                           "error_before": base_error,
                           "error_after": best_error}
            proposed[name] = best_value
    after = components_mod.error_under(component_id, proposed, rows)
    return proposed, {"moves": moves, "error_before": base_error,
                      "error_after": after["error"],
                      "notes": []}


# ---------------------------------------------------------------------------
# Golden sets
# ---------------------------------------------------------------------------

def load_component_golden(component_id):
    """Load one component's golden file. Returns (data, sha256)."""
    profile = get_component(component_id)
    if profile is None:
        raise ValueError("unknown component: %r" % component_id)
    path = GOLDEN_DIR / Path(profile["golden_file"]).name
    raw = path.read_bytes()
    return json.loads(raw.decode("utf-8")), sha256_bytes(raw)


def check_component_golden(db_path, component_id, params,
                           link_ledger=True):
    """Evaluate the component's golden set under ``params`` and
    record the run. Verifies the file hash against the pin in the
    component state (a mismatch means the file changed outside the
    versioned path). On a first run with no pinned hash, pins the
    current file. Returns the eval result plus "hash_ok"."""
    data, sha = load_component_golden(component_id)
    state = get_component_state(db_path, component_id)
    pinned = state.get("golden_sha256")
    hash_ok = True
    if pinned is None:
        update_component_state(db_path, component_id,
                               golden_sha256=sha,
                               golden_version=data.get("version"))
    elif pinned != sha:
        hash_ok = False
    result = components_mod.golden_evaluate(
        component_id, params, data["cases"])
    result["hash_ok"] = hash_ok
    result["golden_version"] = data.get("version")
    result["golden_sha256"] = sha
    result["params_hash"] = sha256_bytes(
        canonical_json(params).encode())
    record_component_sentinel_run(db_path, component_id, result,
                                  link_ledger=link_ledger)
    return result


def add_component_golden_case(db_path, component_id, case,
                              actor_id="human"):
    """Versioned growth path for a component's golden set.

    Mirrors sentinel.add_golden_case: validates, appends, bumps
    the file version, re-pins the hash in the component state, and
    writes a ledger event. Cases are never edited or deleted.
    """
    required = ("case_id", "kind", "input", "expected")
    missing = [k for k in required if k not in case]
    if missing:
        raise ValueError("golden case missing keys: %s"
                         % ", ".join(missing))
    profile = get_component(component_id)
    if profile is None:
        raise ValueError("unknown component: %r" % component_id)
    data, _sha = load_component_golden(component_id)
    if any(c["case_id"] == case["case_id"] for c in data["cases"]):
        raise ValueError("golden case id already exists: %r"
                         % case["case_id"])
    if profile["kind"] == "monitoring-only":
        if case["kind"] != "monitor":
            raise ValueError(
                "monitoring component golden cases must be kind "
                "'monitor'")
    else:
        if case["kind"] not in ("quality", "chunk", "atom_length",
                                "search", "ingest", "mentions",
                                "traverse"):
            raise ValueError("unknown golden case kind for %s: %r"
                             % (component_id, case["kind"]))
        if not isinstance(case["input"], dict) \
                or "features" not in case["input"]:
            raise ValueError(
                "tunable golden case input must carry features")
    case = dict(case)
    case.setdefault("safety", False)
    case.setdefault("source", "human")
    case["added_at_ms"] = now_ms()
    data["cases"].append(case)
    try:
        version = int(data.get("version", "1")) + 1
    except ValueError:
        version = 1
    data["version"] = str(version)
    path = GOLDEN_DIR / Path(profile["golden_file"]).name
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8")
    _data, sha = load_component_golden(component_id)
    update_component_state(db_path, component_id,
                           golden_sha256=sha,
                           golden_version=data["version"])
    ledger_mod.append_linked_event(
        db_path, "component_golden", case["case_id"],
        "calibration.component_golden_added",
        {"case_id": case["case_id"], "component_id": component_id,
         "kind": case["kind"], "golden_version": data["version"],
         "actor_id": actor_id})
    return {"case_id": case["case_id"],
            "component_id": component_id,
            "golden_version": data["version"],
            "golden_sha256": sha}


# ---------------------------------------------------------------------------
# Movement / drift
# ---------------------------------------------------------------------------

def _normalised_movement(params_before, params_after, profile):
    """Total normalised movement of one update, plus per-param."""
    total = 0.0
    per_param = {}
    for param in profile["parameters"]:
        span = param["max"] - param["min"]
        move = (abs(params_after[param["name"]]
                    - params_before[param["name"]]) / span
               if span else 0.0)
        per_param[param["name"]] = round(move, 6)
        total += move
    return round(total, 6), per_param


def _cumulative_drift(params, profile, baseline=None):
    """Normalised distance from the v1 baseline params."""
    baseline = baseline if baseline is not None else {
        p["name"]: p["value"] for p in profile["parameters"]}
    total = 0.0
    for param in profile["parameters"]:
        span = param["max"] - param["min"]
        if span:
            total += abs(params[param["name"]]
                         - baseline[param["name"]]) / span
    return round(total, 6)


# ---------------------------------------------------------------------------
# Apply / freeze / kill
# ---------------------------------------------------------------------------

def _apply_component(db_path, component_id, params_after, kind,
                     approval_id, reasons, evidence,
                     reverts_calibration_id=None, stage="live",
                     cumulative_drift_override=None, link_ledger=True):
    """The single apply path for auto / review / rollback updates
    of one component. Writes the component calibration row (with
    before/after, errors, shadow, sentinel, revert marker), the
    component release manifest entry, and the new component state.
    Returns the calibration row."""
    profile = get_component(component_id)
    state = get_component_state(db_path, component_id)
    params_before = dict(state["params"])
    movement, _per = _normalised_movement(
        params_before, params_after, profile)
    if cumulative_drift_override is not None:
        cumulative = cumulative_drift_override
    else:
        cumulative = round(
            state.get("cumulative_drift", 0.0) + movement, 6)
    calibration_id = new_id("ccal")
    created = now_ms()
    rollback_criteria = {
        "max_error": (round(evidence["error_after"] + 0.05, 4)
                      if evidence.get("error_after") is not None
                      else None),
        "min_n": MIN_NEW_CHECKED,
        "psi_limit": DRIFT_PSI_LIMIT,
        "window": "next 30 checked outcomes",
        "rule": ("recommend rollback if the error on the next 30 "
                 "checked outcomes exceeds max_error, or PSI >= "
                 "psi_limit"),
    }
    # Release version: v1 is the seeded baseline (no release row);
    # the first applied update is v2, then v3, ...
    count = len(list_component_releases(
        db_path, component_id=component_id, limit=1000))
    version = "%s/v%d" % (component_id, count + 2)
    manifest = {
        "component_id": component_id,
        "params": dict(params_after),
        "golden_version": state.get("golden_version"),
        "stage": stage,
    }
    content = {
        "calibration_id": calibration_id,
        "component_id": component_id,
        "kind": kind,
        "created_at_ms": created,
        "params_before_json": canonical_json(params_before),
        "params_after_json": canonical_json(params_after),
        "sample_size": evidence.get("sample_size", 0),
        "error_before": evidence.get("error_before"),
        "error_after": evidence.get("error_after"),
        "holdout_error_before": evidence.get("holdout_error_before"),
        "holdout_error_after": evidence.get("holdout_error_after"),
        "evidence_seq_max": evidence.get("evidence_seq_max", 0),
        "reasons_json": canonical_json(reasons),
        "approval_id": approval_id,
        "reverts_calibration_id": reverts_calibration_id,
        "release_id": version,
        "rollback_criteria_json": canonical_json(rollback_criteria),
        "shadow_json": canonical_json(evidence.get("shadow")),
        "sentinel_json": canonical_json(evidence.get("sentinel")),
        "cumulative_drift": cumulative,
        "movement": movement,
    }
    row = record_component_calibration(
        db_path, content, link_ledger=link_ledger)
    add_component_release(db_path, component_id, version, manifest,
                          stage, approval_id=approval_id,
                          parent_release_id=state.get("release_id"),
                          link_ledger=link_ledger)
    update_component_state(
        db_path, component_id,
        params=dict(params_after),
        last_evidence_seq=evidence.get(
            "evidence_seq_max", state.get("last_evidence_seq", 0)),
        last_calibration_id=calibration_id,
        cumulative_drift=cumulative,
        release_id=version)
    return row


def _freeze_component(db_path, component_id, reason, link_ledger=True):
    update_component_state(db_path, component_id, frozen=True,
                           freeze_reason=reason)
    if link_ledger:
        ledger_mod.append_linked_event(
            db_path, "component_state", component_id,
            "calibration.component_frozen",
            {"component_id": component_id, "frozen": True,
             "reason": reason})


def freeze_component(db_path, component_id, reason):
    """Freeze one component: no auto-apply until a human unfreezes.
    Never affects another component or the router."""
    _freeze_component(db_path, component_id, reason)


def unfreeze_component(db_path, component_id, reason,
                       actor_id="human"):
    """Unfreeze one component (human action, ledgered)."""
    update_component_state(db_path, component_id, frozen=False,
                           freeze_reason=None)
    ledger_mod.append_linked_event(
        db_path, "component_state", component_id,
        "calibration.component_unfrozen",
        {"component_id": component_id, "frozen": False,
         "reason": reason, "actor_id": actor_id})


def kill_component(db_path, component_id, reason):
    """Kill switch for one component only."""
    update_component_state(db_path, component_id, killed=True,
                           kill_reason=reason)
    ledger_mod.append_linked_event(
        db_path, "component_state", component_id,
        "calibration.component_killed",
        {"component_id": component_id, "reason": reason})


def unkill_component(db_path, component_id, reason,
                     actor_id="human"):
    """Clear one component's kill switch (human action, ledgered)."""
    update_component_state(db_path, component_id, killed=False,
                           kill_reason=None)
    ledger_mod.append_linked_event(
        db_path, "component_state", component_id,
        "calibration.component_unkilled",
        {"component_id": component_id, "reason": reason,
         "actor_id": actor_id})


def _review_proposal(db_path, component_id, params, reasons,
                     evidence_seq_max, extra=None):
    """Emit a REVIEW proposal scoped to one component."""
    return _emit_proposal(
        db_path, "calibration.apply", "calibration:%s" % component_id,
        {"component_id": component_id, "params": dict(params)},
        reasons, evidence_seq_max, extra=extra)


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

def component_status(db_path, component_id):
    """One component's status at a glance."""
    profile = get_component(component_id)
    if profile is None:
        raise ValueError("unknown component: %r" % component_id)
    if component_id == "router":
        from .store import get_state
        state = get_state(db_path)
        from .calibrator import build_checked_dataset
        router_dataset = build_checked_dataset(db_path)
        n_new = sum(1 for r in router_dataset
                    if r["evidence_rowid"]
                    > state.get("last_evidence_seq", 0))
        return {
            "component_id": "router",
            "kind": "tunable",
            "params": dict(state["balanced_weights"]),
            "release_id": state.get("release_id"),
            "cumulative_drift": state.get("cumulative_drift"),
            "drift_budget": state.get("drift_budget"),
            "n_checked_since_last_calibration": n_new,
            "n_checked_total": len(router_dataset),
            "killed": state.get("killed"),
            "frozen": state.get("frozen"),
            "open_proposals": len([
                p for p in list_proposals(db_path, status="open")
                if p["scope"] == "calibration"]),
            "last_calibration_id": state.get("last_calibration_id"),
            "golden_version": state.get("sentinel_version"),
            "last_heartbeat_ms": state.get("last_heartbeat_ms"),
        }
    state = get_component_state(db_path, component_id)
    dataset = build_component_dataset(db_path, component_id)
    last_seq = state.get("last_evidence_seq", 0)
    n_new = sum(1 for r in dataset
                if r["evidence_rowid"] > last_seq)
    calibrations = list_component_calibrations(
        db_path, component_id=component_id, limit=1)
    conn = connect(db_path)
    try:
        open_proposals = conn.execute(
            "SELECT COUNT(*) AS n FROM review_proposals "
            "WHERE status='open' AND scope=?",
            ("calibration:%s" % component_id,)).fetchone()["n"]
    finally:
        conn.close()
    return {
        "component_id": component_id,
        "kind": profile["kind"],
        "params": dict(state["params"]),
        "release_id": state.get("release_id"),
        "cumulative_drift": state.get("cumulative_drift"),
        "drift_budget": state.get("drift_budget"),
        "n_checked_since_last_calibration": n_new,
        "n_checked_total": len(dataset),
        "killed": state.get("killed"),
        "frozen": state.get("frozen"),
        "kill_reason": state.get("kill_reason"),
        "freeze_reason": state.get("freeze_reason"),
        "open_proposals": open_proposals,
        "last_calibration_id": state.get("last_calibration_id"),
        "last_calibration": ({
            "calibration_id": calibrations[0]["calibration_id"],
            "kind": calibrations[0]["kind"],
            "created_at_ms": calibrations[0]["created_at_ms"],
        } if calibrations else None),
        "golden_version": state.get("golden_version"),
        "golden_sha256": state.get("golden_sha256"),
        "last_heartbeat_ms": state.get("last_heartbeat_ms"),
    }


def all_components_status(db_path):
    """Status for every registered component, in definition order."""
    return [component_status(db_path, component_id)
            for component_id in COMPONENTS]


# ---------------------------------------------------------------------------
# Calibrate
# ---------------------------------------------------------------------------

def calibrate_component(db_path, component_id, dry_run=False):
    """Run one calibration pass for one component.

    Status values: "applied", "review", "no-op", "killed",
    "frozen", "stale", "monitoring-only", "would-apply" (dry run).
    The "router" id delegates to the router loop.
    """
    profile = get_component(component_id)
    if profile is None:
        raise ValueError("unknown component: %r" % component_id)
    if component_id == "router":
        from . import calibrator as calibrator_mod
        return calibrator_mod.calibrate(db_path, dry_run=dry_run)
    state = get_component_state(db_path, component_id)
    if state.get("killed"):
        return {"status": "killed", "component_id": component_id,
                "reason": state.get("kill_reason")}
    if state.get("frozen"):
        return {"status": "frozen", "component_id": component_id,
                "reason": state.get("freeze_reason")}
    if not dry_run:
        check_summary = checker_mod.check_new(
            db_path, component=component_id)
    else:
        check_summary = {"dry_run": True}
    state = get_component_state(db_path, component_id)
    # (i) Dead-man's switch, per component.
    last_heartbeat = state.get("last_heartbeat_ms")
    deadman_ms = state.get("deadman_days", DEADMAN_DAYS) \
        * 24 * 60 * 60 * 1000
    if last_heartbeat is not None and \
            (now_ms() - last_heartbeat) > deadman_ms:
        reasons = ["dead-man's switch: no successful run for %s in "
                   "%d days (last heartbeat %d ms ago); data may be "
                   "stale" % (component_id,
                              state.get("deadman_days", DEADMAN_DAYS),
                              now_ms() - last_heartbeat)]
        proposal = None
        if not dry_run:
            proposal = _review_proposal(
                db_path, component_id, state["params"], reasons,
                state.get("last_evidence_seq", 0))
        return {"status": "stale", "component_id": component_id,
                "reasons": reasons, "check": check_summary,
                "proposal_id": proposal["proposal_id"]
                if proposal else None}
    dataset = build_component_dataset(db_path, component_id)
    last_seq = state.get("last_evidence_seq", 0)
    n_new = sum(1 for r in dataset
                if r["evidence_rowid"] > last_seq)
    evidence_seq_max = max(
        (r["evidence_rowid"] for r in dataset), default=last_seq)
    # --- monitoring-only: never auto-apply -------------------------
    if profile["kind"] == "monitoring-only":
        metrics = components_mod.monitoring_metrics(
            component_id, dataset)
        payloads = [r["payload"] for r in dataset]
        alerts = components_mod.monitoring_alerts(
            component_id, payloads)
        sentinel_result = None
        if not dry_run:
            sentinel_result = check_component_golden(
                db_path, component_id, dict(state["params"]))
            if not sentinel_result["gate_passed"]:
                alerts = alerts + [{
                    "alert": "golden_failed",
                    "n": sentinel_result["failed"],
                    "detail": "monitoring golden set failed: "
                              "%d/%d cases"
                              % (sentinel_result["passed"],
                                 sentinel_result["cases_n"])}]
            if not sentinel_result["hash_ok"]:
                _freeze_component(
                    db_path, component_id,
                    "golden-set hash mismatch")
                proposal = _review_proposal(
                    db_path, component_id, dict(state["params"]),
                    ["golden-set file hash mismatch: the file "
                     "changed outside the versioned path"],
                    evidence_seq_max,
                    extra={"sentinel": sentinel_result})
                return {"status": "frozen", "component_id": component_id,
                        "reasons": ["golden-set hash mismatch"],
                        "metrics": metrics, "alerts": alerts,
                        "proposal_id": proposal["proposal_id"]}
        if alerts:
            proposal = None
            if not dry_run:
                proposal = _emit_proposal(
                    db_path, "calibration.apply",
                    "calibration:%s" % component_id,
                    {"component_id": component_id,
                     "alerts": [a["alert"] for a in alerts],
                     "metrics": metrics},
                    ["monitoring alert(s) for %s: %s"
                     % (component_id,
                        ", ".join(a["alert"] for a in alerts))],
                    evidence_seq_max,
                    extra={"alerts": alerts, "metrics": metrics,
                           "sentinel": sentinel_result})
            return {"status": "review", "component_id": component_id,
                    "metrics": metrics, "alerts": alerts,
                    "n_new": n_new, "check": check_summary,
                    "proposal_id": proposal["proposal_id"]
                    if proposal else None}
        return {"status": "monitoring-only",
                "component_id": component_id,
                "metrics": metrics, "alerts": [],
                "n_new": n_new, "n_checked": len(dataset),
                "check": check_summary,
                "sentinel": sentinel_result}
    # --- tunable: no new data is a no-op ---------------------------
    if n_new == 0:
        return {"status": "no-op", "component_id": component_id,
                "check": check_summary, "n_checked": len(dataset)}
    # (a) Minimum sample.
    if n_new < MIN_NEW_CHECKED:
        reasons = ["below minimum sample: %d newly checked outcomes "
                   "for %s, need %d"
                   % (n_new, component_id, MIN_NEW_CHECKED)]
        proposal = None
        if not dry_run:
            proposal = _review_proposal(
                db_path, component_id, state["params"], reasons,
                evidence_seq_max)
        return {"status": "review", "component_id": component_id,
                "reasons": reasons, "n_new": n_new,
                "check": check_summary,
                "proposal_id": proposal["proposal_id"]
                if proposal else None}
    live_params = dict(state["params"])
    ordered = sorted(dataset, key=lambda r: r["evidence_rowid"])
    split = (2 * len(ordered)) // 3
    holdout = ordered[split:]
    error_live = components_mod.error_under(
        component_id, live_params, dataset)
    holdout_live = components_mod.error_under(
        component_id, live_params, holdout)
    if error_live["error"] is None:
        reasons = ["no usable checked rows for %s: error is "
                   "undefined (never invent data)" % component_id]
        proposal = None
        if not dry_run:
            proposal = _review_proposal(
                db_path, component_id, live_params, reasons,
                evidence_seq_max)
        return {"status": "review", "component_id": component_id,
                "reasons": reasons, "n_new": n_new,
                "check": check_summary,
                "proposal_id": proposal["proposal_id"]
                if proposal else None}
    proposed_params, proposal_info = propose_component_params(
        component_id, live_params, dataset)
    error_prop = components_mod.error_under(
        component_id, proposed_params, dataset)
    holdout_prop = components_mod.error_under(
        component_id, proposed_params, holdout)
    shadow = {"error_live": error_live["error"],
              "error_proposed": error_prop["error"],
              "n": error_live["n"]}
    evidence = {
        "sample_size": len(dataset),
        "error_before": error_live["error"],
        "error_after": error_prop["error"],
        "holdout_error_before": holdout_live["error"],
        "holdout_error_after": holdout_prop["error"],
        "evidence_seq_max": evidence_seq_max,
        "shadow": shadow,
        "sentinel": None,
        "proposal_info": proposal_info,
    }
    reasons = []
    # (b) Clear improvement, on the checked set and the holdout.
    err_before = error_live["error"]
    err_after = error_prop["error"]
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
    movement, per_param = _normalised_movement(
        live_params, proposed_params, profile)
    for param in profile["parameters"]:
        name = param["name"]
        if abs(proposed_params[name] - live_params[name]) \
                > param["step"] + 1e-9:
            reasons.append("parameter %s moves more than its step "
                           "%.4g in one update" % (name, param["step"]))
    if movement > MAX_TOTAL_NORM_MOVEMENT:
        reasons.append("total normalised movement %.3f exceeds %.2f"
                       % (movement, MAX_TOTAL_NORM_MOVEMENT))
    cumulative_after = round(state.get("cumulative_drift", 0.0)
                             + movement, 6)
    if cumulative_after > state.get("drift_budget", 0.50):
        reasons.append("cumulative drift %.3f would exceed the budget "
                       "%.2f" % (cumulative_after,
                                 state.get("drift_budget", 0.50)))
    # (f) Tightening-only.
    for param in profile["parameters"]:
        name = param["name"]
        tighten = param["tighten"]
        if tighten is None:
            continue
        delta = proposed_params[name] - live_params[name]
        if tighten == "up" and delta < 0:
            reasons.append(
                "parameter %s would loosen (decrease %.4g -> %.4g; "
                "tightening direction is up)"
                % (name, live_params[name], proposed_params[name]))
        if tighten == "down" and delta > 0:
            reasons.append(
                "parameter %s would loosen (increase %.4g -> %.4g; "
                "tightening direction is down)"
                % (name, live_params[name], proposed_params[name]))
    # (h) Sentinel / golden set.
    sentinel_result = None
    if not dry_run:
        sentinel_result = check_component_golden(
            db_path, component_id, proposed_params)
        evidence["sentinel"] = sentinel_result
        if not sentinel_result["hash_ok"]:
            reasons.append("golden-set file hash mismatch: the file "
                           "changed outside the versioned path")
            _freeze_component(db_path, component_id,
                              "golden-set hash mismatch")
            proposal = _review_proposal(
                db_path, component_id, proposed_params, reasons,
                evidence_seq_max,
                extra={"sentinel": sentinel_result})
            return {"status": "frozen", "component_id": component_id,
                    "reasons": reasons, "n_new": n_new,
                    "evidence": evidence,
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
            _freeze_component(db_path, component_id,
                              "drift alarm: PSI %.3f" % drift["psi"])
            proposal = _review_proposal(
                db_path, component_id, proposed_params, reasons,
                evidence_seq_max,
                extra={"drift": drift, "sentinel": sentinel_result})
            return {"status": "frozen", "component_id": component_id,
                    "reasons": reasons, "n_new": n_new,
                    "evidence": evidence,
                    "proposal_id": proposal["proposal_id"]}
    if drift["ddm"]["status"] == "drift":
        reasons.append("DDM drift on the checker error stream")
        if not dry_run:
            _freeze_component(db_path, component_id,
                              "drift alarm: DDM drift")
            proposal = _review_proposal(
                db_path, component_id, proposed_params, reasons,
                evidence_seq_max,
                extra={"drift": drift, "sentinel": sentinel_result})
            return {"status": "frozen", "component_id": component_id,
                    "reasons": reasons, "n_new": n_new,
                    "evidence": evidence,
                    "proposal_id": proposal["proposal_id"]}
    if drift["ddm"]["status"] == "warning":
        reasons.append("DDM warning on the checker error stream")
    if reasons:
        proposal = None
        if not dry_run:
            proposal = _review_proposal(
                db_path, component_id, proposed_params, reasons,
                evidence_seq_max,
                extra={"drift": drift, "sentinel": sentinel_result,
                       "shadow": shadow,
                       "proposal_info": proposal_info})
        return {"status": "review", "component_id": component_id,
                "reasons": reasons, "n_new": n_new,
                "evidence": evidence,
                "proposal_id": proposal["proposal_id"]
                if proposal else None}
    if dry_run:
        return {"status": "would-apply", "component_id": component_id,
                "n_new": n_new, "evidence": evidence,
                "proposed_params": proposed_params}
    row = _apply_component(
        db_path, component_id, proposed_params, "auto", None,
        ["all auto-apply gates passed"], evidence)
    return {"status": "applied", "component_id": component_id,
            "n_new": n_new, "calibration_id": row["calibration_id"],
            "release_id": row["release_id"],
            "params_after": proposed_params, "evidence": evidence}


# ---------------------------------------------------------------------------
# Review / rollback
# ---------------------------------------------------------------------------

def apply_component_review(db_path, proposal_id, approval_id, actor_id):
    """Apply an open REVIEW proposal for one component after a human
    approval. The approval must bind the proposal's exact plan
    (action_type, scope, parameters) via the core's
    ``require_approval``; it is consumed on success.

    A "calibration.apply" proposal carries {"component_id",
    "params"} and is applied as a review calibration row. A
    monitoring alert proposal carries {"component_id", "alerts",
    "metrics"} and has nothing to apply — after approval it is
    marked applied as an acknowledgement, with no calibration row.
    Returns the calibration row, or an acknowledgement dict.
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
    if not proposal["scope"].startswith("calibration:"):
        raise ValueError(
            "proposal %s is not a component proposal (scope %r)"
            % (proposal_id, proposal["scope"]))
    component_id = parameters["component_id"]
    require_approval(db_path, approval_id, actor_id,
                     proposal["action_type"], proposal["scope"],
                     parameters, consume=True)
    if "params" not in parameters:
        # Monitoring alert acknowledgement: nothing to apply.
        conn = connect(db_path)
        try:
            conn.execute(
                "UPDATE review_proposals SET status='applied' "
                "WHERE proposal_id=?", (proposal_id,))
            conn.commit()
        finally:
            conn.close()
        return {"status": "acknowledged", "component_id": component_id,
                "proposal_id": proposal_id}
    params = parameters["params"]
    dataset = build_component_dataset(db_path, component_id)
    live_params = get_component_state(
        db_path, component_id)["params"]
    evidence = {
        "sample_size": len(dataset),
        "error_before": components_mod.error_under(
            component_id, live_params, dataset)["error"],
        "error_after": components_mod.error_under(
            component_id, params, dataset)["error"],
        "holdout_error_before": None,
        "holdout_error_after": None,
        "evidence_seq_max": proposal["evidence_seq_max"],
        "shadow": None, "sentinel": None,
    }
    row = _apply_component(
        db_path, component_id, params, "review", approval_id,
        ["human-approved proposal %s" % proposal_id], evidence)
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


def rollback_component(db_path, component_id, calibration_id=None,
                       approval_id=None, actor_id="human",
                       dry_run=False):
    """Restore a component's parameters from before a component
    calibration. Mirrors calibrator.rollback: a dry run returns the
    exact plan for the human to approve; a real rollback requires
    ``approval_id`` for action 'calibration.rollback' with scope
    'calibration:<component>' and the same parameters. The rollback
    itself is a component calibration row (kind 'rollback') with a
    revert marker, so it is itself reversible."""
    profile = get_component(component_id)
    if profile is None:
        raise ValueError("unknown component: %r" % component_id)
    if component_id == "router":
        raise ValueError(
            "router rollback uses calibrator.rollback, not this "
            "function")
    conn = connect(db_path)
    try:
        if calibration_id is None:
            target = conn.execute(
                "SELECT * FROM component_calibrations WHERE "
                "component_id=? AND kind IN ('auto','review') "
                "ORDER BY created_at_ms DESC LIMIT 1",
                (component_id,)).fetchone()
        else:
            target = conn.execute(
                "SELECT * FROM component_calibrations WHERE "
                "calibration_id=? AND component_id=?",
                (calibration_id, component_id)).fetchone()
        if target is None:
            raise ValueError(
                "no component calibration to roll back for %r"
                % component_id)
        target = dict(target)
    finally:
        conn.close()
    params = json.loads(target["params_before_json"])
    parameters = {"component_id": component_id, "params": params,
                  "reverts_calibration_id": target["calibration_id"]}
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
                     "calibration.rollback",
                     "calibration:%s" % component_id,
                     parameters, consume=True)
    dataset = build_component_dataset(db_path, component_id)
    state = get_component_state(db_path, component_id)
    cumulative = round(
        max(0.0, (target.get("cumulative_drift") or 0.0)
            - (target.get("movement") or 0.0)), 6)
    evidence = {
        "sample_size": len(dataset),
        "error_before": components_mod.error_under(
            component_id, state["params"], dataset)["error"],
        "error_after": components_mod.error_under(
            component_id, params, dataset)["error"],
        "holdout_error_before": None,
        "holdout_error_after": None,
        "evidence_seq_max": state.get("last_evidence_seq", 0),
        "shadow": None, "sentinel": None,
    }
    row = _apply_component(
        db_path, component_id, params, "rollback", approval_id,
        ["rollback of %s" % target["calibration_id"]],
        evidence,
        reverts_calibration_id=target["calibration_id"],
        cumulative_drift_override=cumulative)
    return row
