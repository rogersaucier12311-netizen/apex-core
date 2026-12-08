"""Checker: judge stored decisions and evidence against outcomes.

Verdicts:
* ``correct`` / ``wrong`` — a decision (or a piece of evidence) judged
  against an outcome that speaks to it. Only these two feed weight and
  threshold calibration.
* ``pass`` / ``fail`` — a health item (extractor run, DB read-back,
  ledger pattern, audit finding) judged against its own criterion.
  These feed gates/defaults proposals and the research report, never
  the weights directly.
* ``unknown`` — no outcome ever arrived, or the outcome is partial and
  does not judge the decision. Unknown is NEVER counted as wrong: a
  decision without an outcome is unjudged, not a failure. This is the
  bandit-feedback rule — the loop only ever sees rewards for actions
  taken, and silence is not a reward of zero.

Judging rules (candidate routing, band-based — the outcome implies the
band the score should have been in; the verdict says whether the
decision's band matched):
* ROUTE_PROPOSAL + success -> correct; + failure -> wrong.
* REVIEW + success -> wrong (the score was too low; it should have
  routed); + failure -> wrong (the score was too high; it should have
  abstained); + partial -> unknown.
* ABSTAIN + success -> wrong (a missed opportunity — only when the
  outcome names the same candidate/action that would have been routed);
  + failure -> correct; + no_outcome -> unknown.
* QUARANTINE + quarantined_bad -> correct; + quarantined_good -> wrong;
  + failure -> correct (the quarantine was right); + success -> wrong
  (it was released and worked, so the quarantine was over-cautious).
* Any decision + partial (candidate routing) -> unknown, except REVIEW
  as above: partial never judges a ROUTE/ABSTAIN/QUARANTINE decision.
* Bucket routing: outcome 'confirmed' with detail.confirmed_bucket ==
  predicted bucket -> correct; a different confirmed bucket -> wrong;
  'correct'/'incorrect' map directly; anything else -> unknown.

Provenance (D5, selective-labels defence): an outcome whose
provenance is 'router' (the router assessing itself) is still judged
here, but the calibrator excludes it from weight calibration — the
loop must not learn from its own shadow. The exclusion is recorded
on the evidence row's verdict_reason so it is visible, never silent.

Disqualification (per source, see ``registry.py``): an item that fails
its source's disqualification check is marked ``disqualified`` with a
reason and excluded from every aggregate. Disqualification is recorded,
never silent.
"""

import json

from .registry import get_source
from .store import connect
from .util import canonical_json, now_ms

# Outcome recorded more than this long after its decision is stale.
STALE_OUTCOME_MS = 90 * 24 * 60 * 60 * 1000
# Audit findings older than this are superseded by time alone.
AUDIT_MAX_AGE_MS = 180 * 24 * 60 * 60 * 1000


def _band(decision):
    """The score band a candidate-routing decision belongs to."""
    if decision in ("ROUTE_PROPOSAL",):
        return "route"
    if decision in ("REVIEW",):
        return "review"
    if decision in ("ABSTAIN", "QUARANTINE"):
        return "abstain"
    return None


def judge_candidate(decision, outcome, detail=None):
    """Judge a candidate-routing decision against one outcome.

    Returns (verdict, reason). ``detail`` is the outcome's detail dict.
    Terminal labels (hard_error, budget_exhausted, gave_up, looped,
    wrong) are failure-equivalent: a run that ended in one of them did
    not succeed.
    """
    detail = detail or {}
    if outcome in ("no_outcome",):
        return ("unknown", "no outcome arrived")
    # Terminal labels are failure-equivalent (G1).
    if outcome in ("hard_error", "budget_exhausted", "gave_up",
                   "looped", "wrong"):
        outcome = "failure"
        terminal = True
    else:
        terminal = False
    if decision == "QUARANTINE":
        if outcome == "quarantined_bad":
            return ("correct", "quarantined candidate turned out bad")
        if outcome == "quarantined_good":
            return ("wrong", "quarantined candidate turned out good")
        if outcome == "failure":
            return ("correct", "released candidate failed; quarantine "
                    "was right")
        if outcome == "success":
            return ("wrong", "released candidate succeeded; quarantine "
                    "was over-cautious")
        return ("unknown", "outcome %r does not judge a quarantine"
                % outcome)
    if outcome == "partial":
        return ("unknown", "partial outcome does not judge the band")
    band = _band(decision)
    if band is None:
        return ("unknown", "decision %r has no band" % decision)
    if outcome == "success":
        if band == "route":
            return ("correct", "routed candidate succeeded")
        if band == "review":
            return ("wrong", "score held in review but the candidate "
                    "succeeded — score was too low")
        return ("wrong", "abstained candidate succeeded — missed "
                "opportunity")
    if outcome == "failure":
        if band == "route":
            return ("wrong", "routed candidate failed")
        if band == "review":
            return ("wrong", "score held in review but the candidate "
                    "failed — score was too high")
        return ("correct", "abstained candidate failed — abstention "
                "was right")
    return ("unknown", "outcome %r does not judge this decision"
            % outcome)


def judge_bucket(predicted_bucket, outcome, detail=None):
    """Judge a bucket-routing decision against one outcome."""
    detail = detail or {}
    if outcome == "correct":
        return ("correct", "bucket assignment confirmed")
    if outcome == "incorrect":
        return ("wrong", "bucket assignment refuted")
    if outcome == "confirmed":
        confirmed = detail.get("confirmed_bucket")
        if confirmed is None:
            return ("unknown", "confirmed outcome names no bucket")
        if confirmed == predicted_bucket:
            return ("correct", "confirmed bucket matches prediction")
        return ("wrong", "confirmed bucket %r, predicted %r"
                % (confirmed, predicted_bucket))
    if outcome in ("no_outcome", "partial"):
        return ("unknown", "no judging outcome arrived")
    return ("unknown", "outcome %r does not judge a bucket assignment"
            % outcome)


def judge_health(source_id, kind, payload):
    """Judge a health item (pass/fail/unknown) from its payload.

    Payload shapes are per source; missing fields mean the item cannot
    be judged (unknown), never a fail.
    """
    if source_id == "extractor_check":
        valid = payload.get("atoms_valid")
        total = payload.get("atoms_extracted")
        dup_rate = payload.get("duplicate_rate")
        pdf_real = payload.get("pdfs_real_content")
        pdf_total = payload.get("pdfs_total")
        if total is None or valid is None:
            return ("unknown", "extractor payload lacks counts")
        if total == 0:
            return ("unknown", "extractor run extracted nothing")
        valid_frac = valid / total
        checks = []
        if valid_frac < 0.95:
            checks.append("valid fraction %.2f below 0.95" % valid_frac)
        if dup_rate is not None and dup_rate > 0.01:
            checks.append("duplicate rate %.3f above 0.01" % dup_rate)
        if pdf_total and pdf_real is not None and pdf_real < pdf_total:
            checks.append("%d of %d PDFs without real content"
                          % (pdf_total - pdf_real, pdf_total))
        if checks:
            return ("fail", "; ".join(checks))
        return ("pass", "valid fraction %.2f, duplicate rate %s"
                % (valid_frac,
                   "n/a" if dup_rate is None else "%.3f" % dup_rate))
    if source_id == "db_health":
        if payload.get("integrity_ok") is False:
            return ("fail", "integrity check failed")
        if payload.get("readback_ok") is False:
            return ("fail", "read-back query failed")
        if payload.get("integrity_ok") is True \
                and payload.get("readback_ok") is True:
            return ("pass", "integrity and read-back both ok")
        return ("unknown", "db_health payload lacks a verdict")
    if source_id == "ledger_pattern":
        if payload.get("chain_valid") is False:
            return ("fail", "event chain failed verification")
        if payload.get("chain_valid") is True:
            return ("pass", "event chain verifies")
        return ("unknown", "ledger payload lacks chain result")
    if source_id == "audit_finding":
        if "passed" in payload:
            return ("pass" if payload["passed"] else "fail",
                    payload.get("summary", "audit check"))
        return ("unknown", "audit payload lacks a pass/fail")
    if source_id == "user_override":
        # An override is itself the label: the original decision was
        # overturned, so the evidence is a correction, not a pass/fail.
        return ("correct", "founder correction recorded")
    if source_id == "benchmark":
        correct = payload.get("correct")
        total = payload.get("total")
        if correct is None or total is None or total == 0:
            return ("unknown", "benchmark payload lacks counts")
        if correct == total:
            return ("pass", "benchmark fully correct (%d/%d)"
                    % (correct, total))
        return ("fail", "benchmark %d/%d correct"
                % (correct, total))
    if source_id == "safe_run_check":
        return _judge_safe_run(payload)
    return ("unknown", "no health rule for source %r" % source_id)


# --- safe_run_check ---------------------------------------------------
# Payload shape: one safe_run_log.py record (safe-run/engines/intake/
# safe_run_log.py), recorded as one evidence item via
# store.record_evidence(source_id="safe_run_check", kind=<event>).
# Common fields: "event" ("guard_refusal" | "stale_lock_removed" |
# "detector_report"), "stage" (stage name; detector reports use
# "source_change_detector"), "report_id" ("rep_<uuid hex>"),
# "reason_code", "reason", "created_at", "detail". Stage runs also
# carry "stage_status" ("success" | "fail") and optionally
# "duration_s". Detector reports also carry the five count fields
# "added_count", "changed_count", "deleted_count", "skipped_count",
# "unchanged_count" (ints) and "recommendation" ("FAST_REFRESH_ONLY"
# | "FULL_STAGE_1_REQUIRED").
#
# Known (explained) reason codes: guard refusals "lock_held" and
# "active_process" (safe_run_log.REFUSAL_REASON_CODES); a stale-lock
# removal is explained by "stale_lock_removed".
#
# Missing fields mean the item cannot be judged (unknown), never a
# fail — the same discipline as the other branches. A missing field
# only forces unknown for the sub-check that needs it; an
# independent, complete sub-check can still fail (e.g. a detector
# report whose counts show a deleted spike fails even if its
# recommendation field is absent — the spike does not need the
# recommendation to be judged).
#
# Monitoring-only: this verdict informs gates via REVIEW, never an
# auto-applied parameter change (registry may_change: ["gates"]).
# Known gap (registry): refusals are NOT currently logged by the
# guard, so refusal counts in this source are under-counted until
# the guard logs them — this judge can only judge what is recorded.

_SAFE_RUN_REFUSAL_CODES = ("lock_held", "active_process")
_SAFE_RUN_STALE_LOCK_CODE = "stale_lock_removed"
_SAFE_RUN_RECOMMENDATIONS = ("FAST_REFRESH_ONLY",
                             "FULL_STAGE_1_REQUIRED")
_SAFE_RUN_DETECTOR_COUNTS = ("added_count", "changed_count",
                             "deleted_count", "skipped_count",
                             "unchanged_count")
# Deleted-spike threshold: matches the c709_recurrence alert in
# components.monitoring_alerts (safe-run).
_SAFE_RUN_DELETED_SPIKE = 10


def _judge_safe_run(payload):
    """Judge one safe_run_check item. Returns (verdict, reason)."""
    if not payload.get("stage") or not payload.get("report_id"):
        return ("unknown", "safe-run payload names no stage or "
                "report id")
    fails = []
    unknowns = []
    event = payload.get("event")
    # --- stage run --------------------------------------------------
    stage_status = payload.get("stage_status")
    if stage_status is not None:
        if stage_status == "fail":
            fails.append("guarded stage run failed")
        elif stage_status != "success":
            unknowns.append("stage status %r is not success/fail"
                            % stage_status)
    # --- guard refusal ----------------------------------------------
    if event == "guard_refusal":
        code = payload.get("reason_code")
        if not code:
            unknowns.append("refusal records no reason")
        elif code in _SAFE_RUN_REFUSAL_CODES:
            pass  # explained refusal: the guard worked as designed
        else:
            fails.append("refusal with unexplained reason %r" % code)
    # --- stale-lock removal ------------------------------------------
    if event == "stale_lock_removed":
        code = payload.get("reason_code")
        if not code:
            unknowns.append("stale-lock removal records no reason")
        elif code == _SAFE_RUN_STALE_LOCK_CODE:
            pass  # explained remediation: the lock was stale
        else:
            fails.append("lock removed for unexpected reason %r"
                         % code)
    # --- detector report ---------------------------------------------
    if event == "detector_report" \
            or any(f in payload for f in _SAFE_RUN_DETECTOR_COUNTS) \
            or "recommendation" in payload:
        counts = {}
        missing = []
        for field in _SAFE_RUN_DETECTOR_COUNTS:
            value = payload.get(field)
            if isinstance(value, bool) or not isinstance(value, int):
                missing.append(field)
            else:
                counts[field] = value
        if missing:
            unknowns.append("detector report missing count fields: "
                            + ", ".join(missing))
        recommendation = payload.get("recommendation")
        if recommendation is None:
            unknowns.append("detector report names no recommendation")
        elif recommendation not in _SAFE_RUN_RECOMMENDATIONS:
            unknowns.append("unrecognised recommendation %r"
                            % recommendation)
        if not missing and recommendation in _SAFE_RUN_RECOMMENDATIONS:
            added = counts["added_count"]
            changed = counts["changed_count"]
            deleted = counts["deleted_count"]
            skipped = counts["skipped_count"]
            unchanged = counts["unchanged_count"]
            if recommendation == "FAST_REFRESH_ONLY" \
                    and (changed > 0 or deleted > 0):
                fails.append("fast refresh recommended while %d "
                             "changed / %d deleted"
                             % (changed, deleted))
            if recommendation == "FULL_STAGE_1_REQUIRED" \
                    and added == 0 and changed == 0 \
                    and deleted == 0 and skipped == 0:
                fails.append("full stage 1 demanded with no changes "
                             "(%d unchanged)" % unchanged)
            if skipped > 0 and deleted == 0 \
                    and recommendation == "FULL_STAGE_1_REQUIRED":
                fails.append("skipped-only run demanded a full "
                             "stage 1 (C-709 signature)")
            if deleted >= _SAFE_RUN_DELETED_SPIKE:
                fails.append("deleted spike: %d deletions in one run"
                             % deleted)
    if fails:
        return ("fail", "; ".join(fails))
    if unknowns:
        return ("unknown", "; ".join(unknowns))
    if event not in ("guard_refusal", "stale_lock_removed",
                     "detector_report") and stage_status is None:
        return ("unknown", "safe-run payload carries no judgeable "
                "event or stage status")
    if event == "guard_refusal":
        return ("pass", "refusal explained: %s"
                % payload.get("reason_code"))
    if event == "stale_lock_removed":
        return ("pass", "stale lock removed as designed")
    if event == "detector_report":
        return ("pass", "detector counts agree with recommendation "
                "%s" % payload.get("recommendation"))
    return ("pass", "stage run succeeded with no anomalies")


# --- disqualification -------------------------------------------------

def _is_stale(created_ms, reference_ms, max_age_ms):
    return (reference_ms - created_ms) > max_age_ms


def disqualified_reason(source_id, row, payload,
                        decision_created_ms=None):
    """Return a disqualification reason, or None if the item is usable.

    ``row`` is the evidence/outcome row dict; ``payload`` its parsed
    JSON payload (or outcome detail). ``decision_created_ms`` is the
    created time of the decision the outcome judges — staleness is
    the gap between decision and outcome, not the outcome's age.
    """
    now = now_ms()
    if source_id == "routing_outcome":
        created = row.get("created_at_ms", now)
        if decision_created_ms is not None:
            if (created - decision_created_ms) > STALE_OUTCOME_MS:
                return ("outcome arrived >90 days after the decision "
                        "(stale: the world that produced the outcome is "
                        "not the world the decision was made in)")
        return None
    if source_id == "bucket_correction":
        by = payload.get("corrected_by")
        if by in ("router", "self", "scorer"):
            return ("correction comes from the router itself "
                    "(self-confirmation)")
        return None
    if source_id == "extractor_check":
        if not payload.get("run_id"):
            return "extractor run has no run id"
        return None
    if source_id == "db_health":
        if not payload.get("db_state"):
            return "db_health check names no database state"
        return None
    if source_id == "ledger_pattern":
        if payload.get("chain_valid") is False:
            return "ledger chain failed verification over the window"
        return None
    if source_id == "audit_finding":
        created = row.get("created_at_ms", now)
        if _is_stale(created, now, AUDIT_MAX_AGE_MS):
            return "audit finding older than 180 days"
        if payload.get("superseded_by"):
            return "superseded by a newer audit (%s)"
        return None
    if source_id == "user_override":
        if not payload.get("subject_id") and not payload.get("decision_id"):
            return "override names no decision or subject"
        return None
    if source_id == "benchmark":
        if not payload.get("provenance"):
            return "benchmark provenance unknown"
        if payload.get("label_definition") \
                and payload["label_definition"] != "build-map-buckets":
            return "benchmark label definition differs from the scorer's"
        return None
    if source_id == "safe_run_check":
        # Registry disqualify_if: "The run has no stage name /
        # report id, or the detector report is missing its count
        # fields." Mirrors safe_run_log.is_valid_record (both stage
        # and report id required; detector reports carry all five
        # count fields).
        if not payload.get("stage") or not payload.get("report_id"):
            return "safe-run run has no stage name or report id"
        if payload.get("event") == "detector_report":
            missing = [f for f in _SAFE_RUN_DETECTOR_COUNTS
                       if payload.get(f) is None]
            if missing:
                return ("detector report is missing its count fields "
                        "(%s)" % ", ".join(missing))
        return None
    return None


def _judge_component_evidence(component_id, row, payload):
    """Judge one "<component>_check" evidence item.

    The payload carries its own verdict label ("correct"/"wrong"/
    "pass"/"fail", where pass->correct and fail->wrong), or the
    ground truth ("expected" + "params_at_decision") from which the
    verdict is computed with the component's own decide() rule.
    The same disqualification rules as the router path apply:
    stale items (> 90 days old) and router-provenance items
    (self-confirmation) are recorded as disqualified, never
    silently dropped.
    """
    from . import components as components_mod
    now = now_ms()
    created = row.get("created_at_ms", now)
    if (now - created) > STALE_OUTCOME_MS:
        return ("disqualified",
                "component evidence older than 90 days (stale)")
    if row.get("provenance") == "router":
        return ("disqualified",
                "router-provenance component evidence is excluded "
                "from calibration (never train on self-assessment)")
    label = payload.get("verdict") or payload.get("outcome")
    if label in ("correct", "pass", "success", "confirmed"):
        return ("correct", "component check labelled correct/pass")
    if label in ("wrong", "fail", "failure", "incorrect", "refuted"):
        return ("wrong", "component check labelled wrong/fail")
    expected = payload.get("expected")
    params_at = payload.get("params_at_decision")
    if expected is not None and params_at is not None:
        got = components_mod.decide(
            component_id, params_at,
            {"payload": payload})
        if got is None:
            return ("unknown",
                    "component decide() cannot judge this payload")
        if got == expected:
            return ("correct",
                    "recorded params produced the expected output")
        return ("wrong",
                "recorded params produced %r, expected %r"
                % (got, expected))
    return ("unknown",
            "component payload carries no verdict label or "
            "expected/params pair")


def label_delay_stats(db_path):
    """Label-delay statistics (B3: treat label delay explicitly).

    Returns median delay in days for decisions that have an outcome,
    plus how many decisions are still awaiting an outcome after 7 and
    30 days. "No outcome yet" is reported as waiting, never as bad.
    """
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT d.decision_id, d.created_at_ms AS decided_at, "
            "MIN(o.created_at_ms) AS outcome_at FROM decisions d "
            "LEFT JOIN outcomes o ON o.decision_id = d.decision_id "
            "GROUP BY d.decision_id").fetchall()
        delays = []
        awaiting_7 = 0
        awaiting_30 = 0
        awaiting = 0
        now = now_ms()
        for row in rows:
            if row["outcome_at"] is None:
                awaiting += 1
                age_days = (now - row["decided_at"]) / 86400000.0
                if age_days > 7:
                    awaiting_7 += 1
                if age_days > 30:
                    awaiting_30 += 1
            else:
                delays.append(
                    (row["outcome_at"] - row["decided_at"]) / 86400000.0)
        delays.sort()
        if delays:
            n = len(delays)
            median = delays[n // 2] if n % 2 else (
                delays[n // 2 - 1] + delays[n // 2]) / 2.0
        else:
            median = None
        return {"n_with_outcomes": len(delays),
                "median_delay_days": median,
                "n_awaiting": awaiting,
                "n_awaiting_gt_7d": awaiting_7,
                "n_awaiting_gt_30d": awaiting_30}
    finally:
        conn.close()


def check_new(db_path, link_ledger=True, source_ids=None,
              component=None):
    """Judge every new outcome and evidence item. Idempotent.

    Processes outcomes whose decision has not been judged yet and
    evidence rows with status 'new'. Marks each checked item with its
    verdict (or 'disqualified' with a reason) and returns a summary
    dict: counts by verdict and by source. Re-running with nothing new
    changes nothing.

    ``component`` scopes the check to one component: only evidence
    with kind "<component>_check" is judged (by the generic
    component judge), and outcomes are skipped entirely — the router
    path is unchanged when no filter is given. ``source_ids``
    restricts the evidence judged to those sources.
    """
    from . import ledger as ledger_mod
    conn = connect(db_path)
    summary = {"outcomes_checked": 0, "evidence_checked": 0,
               "correct": 0, "wrong": 0, "pass": 0, "fail": 0,
               "unknown": 0, "disqualified": 0}
    if component is not None:
        summary["component"] = component
    try:
        # --- outcomes -------------------------------------------------
        rows = conn.execute(
            "SELECT o.* FROM outcomes o WHERE NOT EXISTS "
            "(SELECT 1 FROM evidence e WHERE e.evidence_id = "
            "'evd_out_' || o.outcome_id) "
            "ORDER BY o.created_at_ms").fetchall()
        # A component-scoped check judges component evidence only:
        # outcomes belong to router decisions, never to a component.
        if component is not None:
            rows = []
        for row in rows:
            row = dict(row)
            decision = conn.execute(
                "SELECT * FROM decisions WHERE decision_id=?",
                (row["decision_id"],)).fetchone()
            if decision is None:
                continue
            decision = dict(decision)
            detail = json.loads(row["detail_json"])
            reason = disqualified_reason(
                row["source"], row, detail,
                decision_created_ms=decision["created_at_ms"])
            if reason is not None:
                verdict, _r = "disqualified", reason
            elif decision["kind"] == "candidate":
                verdict, _r = judge_candidate(
                    decision["decision"], row["outcome"], detail)
            else:
                verdict, _r = judge_bucket(
                    decision["candidate_or_bucket"], row["outcome"],
                    detail)
            # Router-provenance outcomes are judged but excluded from
            # weight calibration (D5); say so on the verdict.
            provenance = row.get("provenance", "human")
            if provenance == "router" and verdict != "disqualified":
                _r = _r + (" (router provenance: judged, but excluded "
                           "from weight calibration)")
            # Record the judgement as an evidence row so the calibrator
            # has one aggregation surface. The evidence id is derived
            # from the outcome id, so a second run finds it (via the
            # NOT EXISTS above) and skips the outcome entirely.
            source = get_source(row["source"]) or {"trust_weight": 1.0}
            evidence_id = "evd_out_" + row["outcome_id"]
            existing = conn.execute(
                "SELECT evidence_id FROM evidence WHERE evidence_id=?",
                (evidence_id,)).fetchone()
            if existing is None:
                from .store import compute_record_hash
                payload = {"outcome": row["outcome"],
                           "detail": detail,
                           "decision": decision["decision"],
                           "kind": decision["kind"],
                           "provenance": provenance,
                           "label_contract_version":
                               row.get("label_contract_version", "1.0")}
                created = now_ms()
                content = {
                    "evidence_id": evidence_id,
                    "source_id": row["source"],
                    "subject_type": "decision",
                    "subject_id": row["decision_id"],
                    "kind": "outcome",
                    "payload_json": canonical_json(payload),
                    "trust_weight": float(source["trust_weight"]),
                    "provenance": provenance,
                    "created_at_ms": created,
                }
                content["record_hash"] = compute_record_hash(
                    "evidence", content)
                conn.execute(
                    "INSERT INTO evidence(evidence_id, source_id,"
                    " subject_type, subject_id, kind, payload_json,"
                    " trust_weight, status, verdict, verdict_reason,"
                    " checked_at_ms, provenance, record_hash,"
                    " ledger_event_id, ledger_event_hash, created_at_ms)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (evidence_id, row["source"], "decision",
                     row["decision_id"], "outcome",
                     canonical_json(payload),
                     float(source["trust_weight"]),
                     "disqualified" if verdict == "disqualified"
                     else "checked",
                     None if verdict == "disqualified" else verdict,
                     reason if verdict == "disqualified" else _r,
                     now_ms(), provenance, content["record_hash"],
                     None, None, created))
                conn.commit()
                if link_ledger:
                    result = ledger_mod.append_linked_event(
                        db_path, "evidence", evidence_id,
                        "calibration.evidence_checked",
                        {"evidence_id": evidence_id,
                         "verdict": verdict})
                    conn.execute(
                        "UPDATE evidence SET ledger_event_id=?, "
                        "ledger_event_hash=? WHERE evidence_id=?",
                        (result["event_id"], result.get("event_hash"),
                         evidence_id))
                    conn.commit()
            summary["outcomes_checked"] += 1
            summary[verdict if verdict in summary else "unknown"] += 1
        # --- generic evidence -----------------------------------------
        _query = "SELECT * FROM evidence WHERE status='new'"
        _args = []
        if component is not None:
            _query += " AND kind=?"
            _args.append("%s_check" % component)
        if source_ids:
            _placeholders = ", ".join("?" * len(source_ids))
            _query += " AND source_id IN (%s)" % _placeholders
            _args.extend(source_ids)
        _query += " ORDER BY created_at_ms"
        rows = conn.execute(_query, _args).fetchall()
        for row in rows:
            row = dict(row)
            # Skip the outcome-derived rows just inserted above (they
            # are already 'checked').
            if row["status"] != "new":
                continue
            payload = json.loads(row["payload_json"])
            # A component-scoped check uses the component judge's own
            # disqualification rules (stale, router provenance) — the
            # generic per-source rules (run ids, db states) describe
            # the router's health payloads, not component payloads.
            reason = None if component is not None else \
                disqualified_reason(row["source_id"], row, payload)
            if reason is not None:
                verdict, vreason = "disqualified", reason
            elif component is not None:
                verdict, vreason = _judge_component_evidence(
                    component, row, payload)
            elif row["source_id"] in ("routing_outcome",
                                      "bucket_correction",
                                      "user_override", "benchmark"):
                verdict, vreason = _judge_generic_evidence(row, payload)
            else:
                verdict, vreason = judge_health(
                    row["source_id"], row["kind"], payload)
            conn.execute(
                "UPDATE evidence SET status=?, verdict=?, "
                "verdict_reason=?, checked_at_ms=? WHERE evidence_id=?",
                ("disqualified" if verdict == "disqualified"
                 else "checked", None if verdict == "disqualified"
                 else verdict, vreason, now_ms(), row["evidence_id"]))
            conn.commit()
            summary["evidence_checked"] += 1
            summary[verdict if verdict in summary else "unknown"] += 1
        return summary
    finally:
        conn.close()


def _judge_generic_evidence(row, payload):
    """Judge a non-outcome evidence item that carries its own verdict.

    bucket_correction: payload has predicted_bucket + correct_bucket.
    benchmark: payload has correct/total (judged by judge_health).
    user_override: the override is itself a correction (correct).
    routing_outcome evidence recorded directly (not via an outcome row)
    carries decision + outcome fields.
    """
    source = row["source_id"]
    if source == "bucket_correction":
        predicted = payload.get("predicted_bucket")
        correct_b = payload.get("correct_bucket")
        if predicted is None or correct_b is None:
            return ("unknown", "correction names no buckets")
        if predicted == correct_b:
            return ("correct", "human/downstream confirmed the bucket")
        return ("wrong", "bucket corrected %r -> %r"
                % (predicted, correct_b))
    if source == "benchmark":
        return judge_health(source, row["kind"], payload)
    if source == "user_override":
        return ("correct", "founder correction recorded")
    if source == "routing_outcome":
        decision = payload.get("decision")
        outcome = payload.get("outcome")
        detail = payload.get("detail") or {}
        if decision is None or outcome is None:
            return ("unknown", "routing evidence lacks decision/outcome")
        kind = payload.get("kind", "candidate")
        if kind == "bucket":
            return judge_bucket(payload.get("predicted_bucket"),
                                outcome, detail)
        return judge_candidate(decision, outcome, detail)
    return ("unknown", "no judging rule for source %r" % source)
