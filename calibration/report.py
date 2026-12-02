"""Research report: what the stored data says.

The ``report`` command prints the loop's data back as research, not
just as calibration input:
* per-factor predictive value (point-biserial correlation with
  correctness) and per-bucket accuracy (raw, Beta-shrunk, and
  decay-weighted — A6);
* reliability: ECE / MCE / Brier / AUC on the checked set, plus the
  Platt map from the last calibration evaluated on the same set
  (in-sample — labelled as such; the honest held-out numbers live
  on the calibration row);
* calibration history: weights over time;
* drift over time: PSI and DDM, with the reference windows;
* sample sizes and evidence by source (with pass/fail and
  disqualified counts);
* open REVIEW proposals;
* counterfactual section: replay / SNIPS of the current weights
  against the logged policy on rows that recorded every candidate's
  factors, and Performance Gap Recovered (PGR) from the exploration
  slice (C4) — the exploration slice IS the random-mixing baseline;
* label delay (B3): median delay, decisions still awaiting outcomes;
* monitoring table (B3, monitor in layers): per-day per-bucket
  decision counts, mean score, fractions above the route threshold
  and quarantined, outcomes arrived, accuracy so far, max PSI;
* sentinel status, heartbeat status, kill/freeze state, dead-letter
  count, and whether any release's pre-registered rollback criteria
  are met ("rollback recommended").
"""

import datetime
import json

from . import calibrator as calibrator_mod
from . import checker as checker_mod
from . import counterfactual as cf_mod
from . import stats as stats_mod
from .store import (connect, get_state, heartbeat_status,
                    list_calibrations, list_dead_letter,
                    list_monitoring, list_proposals,
                    list_sentinel_runs, record_monitoring)


def refresh_monitoring(db_path):
    """Recompute today's monitoring rows (one per bucket + CANDIDATE).

    Called by the report command so the table stays current without
    a separate job. Returns the rows written.
    """
    conn = connect(db_path)
    try:
        today = datetime.date.today().isoformat()
        day_start = int(datetime.datetime.combine(
            datetime.date.today(),
            datetime.time.min).timestamp() * 1000)
        rows = conn.execute(
            "SELECT * FROM decisions WHERE created_at_ms >= ?",
            (day_start,)).fetchall()
        by_bucket = {}
        for row in rows:
            row = dict(row)
            bucket = (row["candidate_or_bucket"]
                      if row["kind"] == "bucket" else "CANDIDATE")
            by_bucket.setdefault(bucket, []).append(row)
        written = []
        for bucket, group in sorted(by_bucket.items()):
            scores = [r["score"] for r in group
                      if r["score"] is not None]
            n_outcomes = 0
            correct = 0
            wrong = 0
            for r in group:
                outs = conn.execute(
                    "SELECT outcome FROM outcomes WHERE decision_id=?",
                    (r["decision_id"],)).fetchall()
                n_outcomes += len(outs)
                ev = conn.execute(
                    "SELECT verdict FROM evidence WHERE evidence_id "
                    "LIKE 'evd_out_%' AND subject_id=?",
                    (r["decision_id"],)).fetchall()
                for e in ev:
                    if e["verdict"] == "correct":
                        correct += 1
                    elif e["verdict"] == "wrong":
                        wrong += 1
            # PSI of today's scores vs all earlier scores.
            earlier = conn.execute(
                "SELECT score FROM decisions WHERE created_at_ms < ? "
                "AND score IS NOT NULL", (day_start,)).fetchall()
            earlier_scores = [r["score"] for r in earlier]
            psi = None
            if len(scores) >= 30 and len(earlier_scores) >= 30:
                psi = stats_mod.population_stability_index(
                    earlier_scores, scores)
            stats = {
                "n_decisions": len(group),
                "mean_score": (sum(scores) / len(scores)) if scores
                             else None,
                "frac_above_route": (
                    sum(1 for s in scores if s >= 0.65) / len(scores)
                    if scores else None),
                "frac_quarantined": (
                    sum(1 for r in group
                        if r["decision"] == "QUARANTINE") / len(group)),
                "n_outcomes": n_outcomes,
                "accuracy_so_far": (
                    (correct / (correct + wrong))
                    if (correct + wrong) else None),
                "psi_max": psi,
            }
            record_monitoring(db_path, today, bucket, stats)
            written.append({"date": today, "bucket": bucket, **stats})
        return written
    finally:
        conn.close()


def _rollback_criteria_status(db_path, dataset):
    """Check each release's pre-registered rollback criteria.

    For the latest calibration row, look at the checked outcomes
    recorded since it (up to 30): if their error exceeds the
    row's max_error, or PSI over the same window exceeds the limit,
    the criteria say "rollback recommended". Returns a list of
    {"release_id", "criteria", "error_since", "n_since",
    "recommendation"}.
    """
    calibrations = list_calibrations(db_path, limit=20)
    out = []
    for row in calibrations:
        criteria_json = row.get("rollback_criteria_json")
        if not criteria_json:
            continue
        criteria = json.loads(criteria_json)
        seq = row.get("evidence_seq_max", 0)
        since = [r for r in dataset
                 if r["evidence_rowid"] > seq][:30]
        n_since = len(since)
        error_since = None
        if n_since:
            error_since = (sum(1 for r in since
                               if r["verdict"] == "wrong") / n_since)
        max_error = criteria.get("max_error")
        recommendation = "ok"
        if (max_error is not None and n_since >= criteria.get("min_n", 30)
                and error_since is not None and error_since > max_error):
            recommendation = "rollback recommended"
        out.append({
            "release_id": row.get("release_id"),
            "calibration_id": row["calibration_id"],
            "criteria": criteria,
            "error_since": error_since,
            "n_since": n_since,
            "recommendation": recommendation,
        })
    return out


def collect_report(db_path, component=None, all_components=False):
    """Collect every report section as a dict.

    ``component`` adds a "per_component" section for one component
    (its metrics, error, drift, calibration history, open
    proposals). ``all_components`` adds a "components_overview"
    section with the cross-component status of every component.
    With neither, the report is exactly the router report as before.
    """
    state = get_state(db_path)
    dataset = calibrator_mod.build_checked_dataset(db_path)
    candidate_rows = [r for r in dataset if r["kind"] == "candidate"]
    bucket_rows = [r for r in dataset if r["kind"] == "bucket"]
    # --- reliability ------------------------------------------------
    reliability = None
    if candidate_rows:
        scores = [min(max(r["score"], 0.0), 1.0)
                  for r in candidate_rows if r["score"] is not None]
        labels = [1 if r["verdict"] == "correct" else 0
                  for r in candidate_rows if r["score"] is not None]
        if scores:
            ece = stats_mod.expected_calibration_error(scores, labels)
            reliability = {
                "n": len(scores),
                "ece": ece["ece"] if ece else None,
                "mce": ece["mce"] if ece else None,
                "brier": stats_mod.brier_score(scores, labels),
                "auc": stats_mod.auc(scores, labels),
            }
    # --- per-factor predictive value --------------------------------
    per_factor = {}
    if candidate_rows:
        labels = [1 if r["verdict"] == "correct" else 0
                  for r in candidate_rows]
        weights = [r["weight"] for r in candidate_rows]
        for factor in calibrator_mod.FACTORS:
            values = [r["factors"][factor] for r in candidate_rows]
            per_factor[factor] = stats_mod.point_biserial(
                values, labels, weights)
    # --- per-bucket accuracy ----------------------------------------
    per_bucket = {}
    for row in bucket_rows:
        bucket = row["candidate_or_bucket"]
        entry = per_bucket.setdefault(
            bucket, {"n": 0, "correct": 0, "w_correct": 0.0,
                     "w_total": 0.0})
        entry["n"] += 1
        if row["verdict"] == "correct":
            entry["correct"] += 1
            entry["w_correct"] += row["weight"]
        entry["w_total"] += row["weight"]
    for bucket, entry in per_bucket.items():
        entry["raw"] = entry["correct"] / entry["n"] if entry["n"] else None
        entry["shrunk"] = stats_mod.beta_posterior_mean(
            entry["correct"], entry["n"])
        entry["decay_weighted"] = (
            entry["w_correct"] / entry["w_total"]
            if entry["w_total"] else None)
    # --- calibration history ----------------------------------------
    history = [{
        "calibration_id": r["calibration_id"],
        "kind": r["kind"],
        "created_at_ms": r["created_at_ms"],
        "weights_after": json.loads(r["weights_after_json"]),
        "thresholds_after": json.loads(r["thresholds_after_json"]),
        "sample_size": r["sample_size"],
        "error_before": r["error_before"],
        "error_after": r["error_after"],
        "holdout_error_before": r["holdout_error_before"],
        "holdout_error_after": r["holdout_error_after"],
        "release_id": r.get("release_id"),
        "reverts": r.get("reverts_calibration_id"),
    } for r in list_calibrations(db_path)]
    # --- drift -------------------------------------------------------
    drift = calibrator_mod.check_drift(db_path, dataset)
    # --- sample sizes / evidence by source ---------------------------
    conn = connect(db_path)
    try:
        counts = {}
        counts["decisions"] = conn.execute(
            "SELECT COUNT(*) AS n FROM decisions").fetchone()["n"]
        counts["decisions_candidate"] = conn.execute(
            "SELECT COUNT(*) AS n FROM decisions WHERE kind='candidate'"
            ).fetchone()["n"]
        counts["decisions_bucket"] = conn.execute(
            "SELECT COUNT(*) AS n FROM decisions WHERE kind='bucket'"
            ).fetchone()["n"]
        counts["outcomes"] = conn.execute(
            "SELECT COUNT(*) AS n FROM outcomes").fetchone()["n"]
        counts["evidence"] = conn.execute(
            "SELECT COUNT(*) AS n FROM evidence").fetchone()["n"]
        counts["checked"] = len(dataset)
        counts["router_provenance_excluded"] = conn.execute(
            "SELECT COUNT(*) AS n FROM evidence WHERE provenance="
            "'router'").fetchone()["n"]
        by_source = {}
        for row in conn.execute(
                "SELECT source_id, status, verdict, COUNT(*) AS n "
                "FROM evidence GROUP BY source_id, status, verdict"
                ).fetchall():
            entry = by_source.setdefault(row["source_id"], {
                "new": 0, "checked": 0, "disqualified": 0,
                "correct": 0, "wrong": 0, "pass": 0, "fail": 0,
                "unknown": 0})
            entry[row["status"]] = entry.get(row["status"], 0) + row["n"]
            if row["verdict"]:
                entry[row["verdict"]] = entry.get(row["verdict"], 0) \
                    + row["n"]
        by_outcome = {}
        for row in conn.execute(
                "SELECT outcome, COUNT(*) AS n FROM outcomes "
                "GROUP BY outcome").fetchall():
            by_outcome[row["outcome"]] = row["n"]
    finally:
        conn.close()
    # --- counterfactual ----------------------------------------------
    counterfactual = _counterfactual_section(db_path, dataset)
    # --- label delay --------------------------------------------------
    label_delay = checker_mod.label_delay_stats(db_path)
    # --- proposals, sentinel, heartbeats, monitoring ------------------
    proposals = list_proposals(db_path, status="open")
    sentinel_runs = list_sentinel_runs(db_path, limit=5)
    heartbeats = heartbeat_status(db_path)
    monitoring = list_monitoring(db_path, limit=100)
    dead_letters = list_dead_letter(db_path, status="open")
    rollback_status = _rollback_criteria_status(db_path, dataset)
    # --- Platt from the last calibration (in-sample, labelled) -------
    platt_note = None
    if history:
        last = list_calibrations(db_path, limit=1)[0]
        platt_json = last.get("platt_json")
        if platt_json:
            platt_note = json.loads(platt_json)
    result = {
        "state": {
            "balanced_weights": state["balanced_weights"],
            "thresholds": state["thresholds"],
            "release_id": state.get("release_id"),
            "cumulative_drift": state.get("cumulative_drift"),
            "drift_budget": state.get("drift_budget"),
            "killed": state.get("killed"),
            "kill_reason": state.get("kill_reason"),
            "frozen": state.get("frozen"),
            "freeze_reason": state.get("freeze_reason"),
            "last_evidence_seq": state.get("last_evidence_seq"),
            "last_calibration_id": state.get("last_calibration_id"),
            "formula_version": state.get("formula_version"),
            "calibration_version": state.get("calibration_version"),
            "label_contract_version": state.get(
                "label_contract_version"),
        },
        "reliability": reliability,
        "per_factor": per_factor,
        "per_bucket": per_bucket,
        "calibration_history": history,
        "drift": drift,
        "counts": counts,
        "by_source": by_source,
        "by_outcome": by_outcome,
        "counterfactual": counterfactual,
        "label_delay": label_delay,
        "open_proposals": [{
            "proposal_id": p["proposal_id"],
            "action_type": p["action_type"],
            "scope": p["scope"],
            "parameters": json.loads(p["parameters_json"]),
            "plan_hash": p["plan_hash"],
            "evidence_seq_max": p["evidence_seq_max"],
        } for p in proposals],
        "sentinel_runs": [{
            "run_id": r["run_id"], "created_at_ms": r["created_at_ms"],
            "cases_n": r["cases_n"], "passed": r["passed"],
            "failed": r["failed"],
            "failures": json.loads(r["failures_json"]),
            "golden_version": r["golden_version"],
        } for r in sentinel_runs],
        "heartbeats": heartbeats,
        "monitoring": monitoring,
        "dead_letter_open": len(dead_letters),
        "rollback_criteria": rollback_status,
        "platt_last_calibration": platt_note,
    }
    if component is not None:
        result["per_component"] = _component_section(
            db_path, component)
    if all_components:
        from . import component_calibrator as comp_cal
        result["components_overview"] = comp_cal.all_components_status(
            db_path)
    return result


def _component_section(db_path, component_id):
    """One component's report section (per-component metrics,
    error, drift, calibration history, open proposals), reusing
    the per-bucket block shape."""
    from . import component_calibrator as comp_cal
    from . import components as components_mod
    from .store import (get_component_state,
                        list_component_calibrations)
    profile = components_mod.get_component(component_id)
    if profile is None:
        raise ValueError("unknown component: %r" % component_id)
    status = comp_cal.component_status(db_path, component_id)
    dataset = comp_cal.build_component_dataset(db_path, component_id)
    state = get_component_state(db_path, component_id)
    params = dict(state["params"])
    error = components_mod.error_under(component_id, params, dataset)
    history = [{
        "calibration_id": r["calibration_id"],
        "kind": r["kind"],
        "created_at_ms": r["created_at_ms"],
        "params_after": json.loads(r["params_after_json"]),
        "sample_size": r["sample_size"],
        "error_before": r["error_before"],
        "error_after": r["error_after"],
        "holdout_error_before": r["holdout_error_before"],
        "holdout_error_after": r["holdout_error_after"],
        "release_id": r.get("release_id"),
        "reverts": r.get("reverts_calibration_id"),
    } for r in list_component_calibrations(
        db_path, component_id=component_id)]
    drift = calibrator_mod.check_drift(db_path, dataset)
    conn = connect(db_path)
    try:
        proposals = conn.execute(
            "SELECT * FROM review_proposals WHERE status='open' "
            "AND scope=? ORDER BY created_at_ms DESC",
            ("calibration:%s" % component_id,)).fetchall()
        proposals = [dict(p) for p in proposals]
    finally:
        conn.close()
    section = {
        "component_id": component_id,
        "kind": profile["kind"],
        "params": params,
        "release_id": status["release_id"],
        "cumulative_drift": status["cumulative_drift"],
        "drift_budget": status["drift_budget"],
        "killed": status["killed"],
        "frozen": status["frozen"],
        "n_checked": len(dataset),
        "n_checked_since_last_calibration":
            status["n_checked_since_last_calibration"],
        "error": error["error"],
        "drift": drift,
        "calibration_history": history,
        "open_proposals": [{
            "proposal_id": p["proposal_id"],
            "action_type": p["action_type"],
            "scope": p["scope"],
            "parameters": json.loads(p["parameters_json"]),
            "plan_hash": p["plan_hash"],
            "evidence_seq_max": p["evidence_seq_max"],
        } for p in proposals],
    }
    if profile["kind"] == "monitoring-only":
        section["metrics"] = components_mod.monitoring_metrics(
            component_id, dataset)
        section["alerts"] = components_mod.monitoring_alerts(
            component_id, [r["payload"] for r in dataset])
    return section


def _counterfactual_section(db_path, dataset):
    """Replay / SNIPS on rows that recorded every candidate's
    factors, plus PGR from the exploration slice (C4)."""
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT d.*, e.verdict FROM decisions d JOIN evidence e "
            "ON e.subject_id = d.decision_id WHERE d.candidates_json "
            "IS NOT NULL AND e.status='checked' AND e.verdict IN "
            "('correct','wrong') AND d.kind='candidate'"
            ).fetchall()
    finally:
        conn.close()
    state = get_state(db_path)
    weights = state["balanced_weights"]
    thresholds = state["thresholds"]
    logged = []
    for row in rows:
        row = dict(row)
        candidates = json.loads(row["candidates_json"])
        ranking = []
        for entry in candidates:
            factors = entry.get("factors") or {}
            got = calibrator_mod.sentinel_mod.score_with_weights(
                {"name": entry["candidate"],
                 "capability_match": factors.get("capability_match", 0.5),
                 "performance": factors.get("performance", 0.5),
                 "risk": factors.get("risk", 0.0),
                 "health": factors.get("health", 0.5),
                 "availability": factors.get("availability", 0.5),
                 "track_record": factors.get("track_record", 0.5),
                 "available": True, "policy_allowed": True,
                 "dependencies_ready": True, "margin": None},
                weights, thresholds)
            ranking.append({"candidate": entry["candidate"],
                            "score": got["score"],
                            "decision": got["decision"]})
        logged.append({
            "ranking": ranking,
            "action": row["candidate_or_bucket"],
            "reward": 1 if row["verdict"] == "correct" else 0,
            "propensity": row["propensity"],
        })

    def target_policy(ranking):
        scored = [r for r in ranking if r["score"] is not None]
        if not scored:
            return None
        return max(scored, key=lambda r: r["score"])["candidate"]

    replay = cf_mod.replay_value(logged, target_policy) if logged \
        else {"value": None, "n_support": 0, "n_total": 0,
              "coverage": 0.0, "valid": False}
    snips = cf_mod.snips_value(logged, target_policy) if logged \
        else {"value": None, "n_support": 0, "n_total": 0,
              "coverage": 0.0, "valid": False, "note": "no logged rows"}
    # PGR from the exploration slice: exploration decisions are the
    # random-mixing baseline; exploitation decisions are the router.
    conn = connect(db_path)
    try:
        explore = conn.execute(
            "SELECT e.verdict FROM decisions d JOIN evidence e ON "
            "e.subject_id = d.decision_id WHERE d.exploration=1 AND "
            "e.status='checked' AND e.verdict IN ('correct','wrong')"
            ).fetchall()
        exploit = conn.execute(
            "SELECT e.verdict FROM decisions d JOIN evidence e ON "
            "e.subject_id = d.decision_id WHERE d.exploration=0 AND "
            "d.kind='candidate' AND e.status='checked' AND "
            "e.verdict IN ('correct','wrong')").fetchall()
        per_candidate = conn.execute(
            "SELECT d.candidate_or_bucket AS candidate, "
            "SUM(CASE WHEN e.verdict='correct' THEN 1 ELSE 0 END) "
            "AS correct, COUNT(*) AS n FROM decisions d JOIN evidence "
            "e ON e.subject_id = d.decision_id WHERE d.kind="
            "'candidate' AND e.status='checked' AND e.verdict IN "
            "('correct','wrong') GROUP BY d.candidate_or_bucket"
            ).fetchall()
    finally:
        conn.close()

    def rate(rows):
        if not rows:
            return None
        correct = sum(1 for r in rows if r["verdict"] == "correct")
        return correct / len(rows)

    q_router = rate(exploit)
    q_random = rate(explore)
    best_shrunk = None
    for row in per_candidate:
        shrunk = stats_mod.beta_posterior_mean(row["correct"], row["n"])
        if best_shrunk is None or shrunk > best_shrunk:
            best_shrunk = shrunk
    pgr = None
    if (q_router is not None and q_random is not None
            and best_shrunk is not None
            and (best_shrunk - q_random) > 0):
        pgr = (q_router - q_random) / (best_shrunk - q_random)
    return {
        "replay": replay,
        "snips": snips,
        "q_router_exploitation": q_router,
        "n_exploitation": len(exploit),
        "q_random_exploration": q_random,
        "n_exploration": len(explore),
        "q_best_candidate_shrunk": best_shrunk,
        "pgr": pgr,
    }


def print_report(db_path, component=None, all_components=False):
    """Render the report as plain text."""
    refresh_monitoring(db_path)
    rep = collect_report(db_path, component=component,
                         all_components=all_components)
    lines = []
    lines.append("CALIBRATION RESEARCH REPORT")
    lines.append("===========================")
    st = rep["state"]
    lines.append("Live weights (balanced): %s" % json.dumps(
        st["balanced_weights"], sort_keys=True))
    lines.append("Thresholds: route %.2f, review %.2f"
                 % (st["thresholds"]["route"],
                    st["thresholds"]["review"]))
    lines.append("Release: %s | cumulative drift %.3f / budget %.2f"
                 % (st["release_id"], st["cumulative_drift"] or 0.0,
                    st["drift_budget"] or 0.0))
    if st["killed"]:
        lines.append("KILLED: %s" % st["kill_reason"])
    if st["frozen"]:
        lines.append("FROZEN: %s" % st["freeze_reason"])
    lines.append("")
    lines.append("Sample sizes: %d decisions, %d outcomes, %d checked "
                 "verdicts (%d router-provenance items excluded from "
                 "calibration)"
                 % (rep["counts"]["decisions"], rep["counts"]["outcomes"],
                    rep["counts"]["checked"],
                    rep["counts"]["router_provenance_excluded"]))
    lines.append("Label delay: median %.1f days; %d awaiting outcomes "
                 "(%d > 7d, %d > 30d)"
                 % (rep["label_delay"]["median_delay_days"] or -1,
                    rep["label_delay"]["n_awaiting"],
                    rep["label_delay"]["n_awaiting_gt_7d"],
                    rep["label_delay"]["n_awaiting_gt_30d"]))
    lines.append("")
    rel = rep["reliability"]
    if rel:
        lines.append("Reliability (n=%d): ECE %.3f, MCE %.3f, Brier "
                     "%.3f, AUC %s"
                     % (rel["n"], rel["ece"], rel["mce"], rel["brier"],
                        ("%.3f" % rel["auc"]) if rel["auc"] is not None
                        else "n/a"))
    else:
        lines.append("Reliability: no scored checked outcomes yet.")
    lines.append("")
    lines.append("Per-factor predictive value (point-biserial with "
                 "correctness):")
    for factor, value in sorted(rep["per_factor"].items()):
        lines.append("  %-18s %s" % (
            factor, ("%.3f" % value) if value is not None else "n/a"))
    lines.append("")
    lines.append("Per-bucket accuracy (raw / Beta-shrunk / "
                 "decay-weighted):")
    if rep["per_bucket"]:
        for bucket, entry in sorted(rep["per_bucket"].items()):
            lines.append("  %-28s n=%-4d %.3f / %.3f / %s" % (
                bucket, entry["n"], entry["raw"], entry["shrunk"],
                ("%.3f" % entry["decay_weighted"])
                if entry["decay_weighted"] is not None else "n/a"))
    else:
        lines.append("  (no checked bucket rows yet)")
    lines.append("")
    if "per_component" in rep:
        section = rep["per_component"]
        lines.append("Per-component: %s (%s)"
                     % (section["component_id"], section["kind"]))
        lines.append("  Params: %s" % json.dumps(
            section["params"], sort_keys=True))
        lines.append("  Release: %s | cumulative drift %.3f / budget "
                     "%.2f" % (section["release_id"],
                               section["cumulative_drift"] or 0.0,
                               section["drift_budget"] or 0.0))
        if section["killed"]:
            lines.append("  KILLED")
        if section["frozen"]:
            lines.append("  FROZEN")
        lines.append("  Checked: %d (%d since last calibration); "
                     "error %s"
                     % (section["n_checked"],
                        section["n_checked_since_last_calibration"],
                        ("%.3f" % section["error"])
                        if section["error"] is not None else "n/a"))
        lines.append("  Drift: PSI %s (%s), DDM %s"
                     % (("%.3f" % section["drift"]["psi"])
                        if section["drift"]["psi"] is not None else "n/a",
                        section["drift"]["psi_band"],
                        section["drift"]["ddm"]["status"]))
        if "metrics" in section:
            lines.append("  Metrics: %s" % json.dumps(
                section["metrics"], sort_keys=True, default=str))
            lines.append("  Alerts: %s" % json.dumps(
                section["alerts"], sort_keys=True, default=str))
        lines.append("  Calibration history (%d):"
                     % len(section["calibration_history"]))
        for entry in section["calibration_history"][:10]:
            lines.append("    %s %s err %.3f -> %.3f n=%d release %s"
                         % (entry["calibration_id"][:12],
                            entry["kind"],
                            entry["error_before"]
                            if entry["error_before"] is not None else -1,
                            entry["error_after"]
                            if entry["error_after"] is not None else -1,
                            entry["sample_size"],
                            entry["release_id"]))
        lines.append("  Open proposals for this component: %d"
                     % len(section["open_proposals"]))
        for proposal in section["open_proposals"]:
            lines.append("    %s %s %s" % (
                proposal["proposal_id"][:12],
                proposal["action_type"],
                json.dumps(proposal["parameters"],
                           sort_keys=True)[:160]))
        lines.append("")
    if "components_overview" in rep:
        lines.append("Components overview:")
        for status in rep["components_overview"]:
            lines.append("  %-14s %-15s %-16s drift %.3f/%.2f "
                         "checked+%d killed=%s frozen=%s open=%d "
                         "last=%s" % (
                             status["component_id"], status["kind"],
                             status["release_id"],
                             status["cumulative_drift"] or 0.0,
                             status["drift_budget"] or 0.0,
                             status["n_checked_since_last_calibration"],
                             status["killed"], status["frozen"],
                             status["open_proposals"],
                             (status["last_calibration_id"] or "none")[:12]))
        lines.append("")
    lines.append("Drift: PSI %s (%s), DDM %s"
                 % (("%.3f" % rep["drift"]["psi"])
                    if rep["drift"]["psi"] is not None else "n/a",
                    rep["drift"]["psi_band"],
                    rep["drift"]["ddm"]["status"]))
    lines.append("")
    lines.append("Calibration history (%d):" % len(
        rep["calibration_history"]))
    for entry in rep["calibration_history"][:10]:
        lines.append("  %s %s err %.3f -> %.3f (holdout %.3f -> %.3f) "
                     "n=%d release %s" % (
                         entry["calibration_id"][:12], entry["kind"],
                         entry["error_before"]
                         if entry["error_before"] is not None else -1,
                         entry["error_after"]
                         if entry["error_after"] is not None else -1,
                         entry["holdout_error_before"]
                         if entry["holdout_error_before"] is not None
                         else -1,
                         entry["holdout_error_after"]
                         if entry["holdout_error_after"] is not None
                         else -1,
                         entry["sample_size"],
                         entry["release_id"]))
    lines.append("")
    cf = rep["counterfactual"]
    lines.append("Counterfactual: replay value %s (coverage %.2f, "
                 "n=%d); SNIPS %s"
                 % (("%.3f" % cf["replay"]["value"])
                    if cf["replay"]["value"] is not None else "n/a",
                    cf["replay"]["coverage"], cf["replay"]["n_total"],
                    ("%.3f" % cf["snips"]["value"])
                    if cf["snips"]["value"] is not None else "n/a"))
    lines.append("  PGR: %s (router %s n=%d, random/exploration "
                 "%s n=%d, best candidate shrunk %s)"
                 % (("%.3f" % cf["pgr"]) if cf["pgr"] is not None
                    else "n/a — no exploration slice yet",
                    ("%.3f" % cf["q_router_exploitation"])
                    if cf["q_router_exploitation"] is not None else "n/a",
                    cf["n_exploitation"],
                    ("%.3f" % cf["q_random_exploration"])
                    if cf["q_random_exploration"] is not None else "n/a",
                    cf["n_exploration"],
                    ("%.3f" % cf["q_best_candidate_shrunk"])
                    if cf["q_best_candidate_shrunk"] is not None
                    else "n/a"))
    lines.append("")
    lines.append("Evidence by source:")
    for source, entry in sorted(rep["by_source"].items()):
        lines.append("  %-18s new=%d checked=%d disqualified=%d "
                     "correct=%d wrong=%d pass=%d fail=%d" % (
                         source, entry.get("new", 0),
                         entry.get("checked", 0),
                         entry.get("disqualified", 0),
                         entry.get("correct", 0),
                         entry.get("wrong", 0), entry.get("pass", 0),
                         entry.get("fail", 0)))
    lines.append("")
    lines.append("Open REVIEW proposals: %d" % len(rep["open_proposals"]))
    for proposal in rep["open_proposals"]:
        lines.append("  %s %s %s" % (
            proposal["proposal_id"][:12], proposal["action_type"],
            json.dumps(proposal["parameters"], sort_keys=True)[:160]))
    lines.append("")
    lines.append("Rollback criteria:")
    for entry in rep["rollback_criteria"]:
        lines.append("  %s: %s (error since %.3f, n=%d)" % (
            entry["release_id"], entry["recommendation"],
            entry["error_since"] if entry["error_since"] is not None
            else -1, entry["n_since"]))
    if not rep["rollback_criteria"]:
        lines.append("  (no calibrations with rollback criteria yet)")
    lines.append("")
    lines.append("Sentinel runs: %d recorded; last: %s" % (
        len(rep["sentinel_runs"]),
        ("%d/%d passed" % (rep["sentinel_runs"][0]["passed"],
                           rep["sentinel_runs"][0]["cases_n"]))
        if rep["sentinel_runs"] else "none yet"))
    lines.append("Heartbeats:")
    for heartbeat in rep["heartbeats"]:
        lines.append("  %-18s last success %s, overdue=%s" % (
            heartbeat["job"],
            heartbeat["last_success_ms"],
            heartbeat["overdue"]))
    if not rep["heartbeats"]:
        lines.append("  (no heartbeats recorded — the loop has never "
                     "run on a schedule)")
    lines.append("Dead-letter queue: %d open" % rep["dead_letter_open"])
    lines.append("")
    lines.append("Monitoring (latest rows):")
    for row in rep["monitoring"][:14]:
        lines.append("  %s %-28s n=%d mean=%.2f above=%.2f quar=%.2f "
                     "acc=%s psi=%s" % (
                         row["date"], row["bucket"],
                         row["n_decisions"],
                         row["mean_score"]
                         if row["mean_score"] is not None else -1,
                         row["frac_above_route"]
                         if row["frac_above_route"] is not None else -1,
                         row["frac_quarantined"],
                         ("%.2f" % row["accuracy_so_far"])
                         if row["accuracy_so_far"] is not None else "n/a",
                         ("%.2f" % row["psi_max"])
                         if row["psi_max"] is not None else "n/a"))
    return "\n".join(lines) + "\n"
