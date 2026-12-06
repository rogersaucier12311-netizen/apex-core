"""Tests for the calibration loop.

Run from the apex-core repo root::

    python3 -m unittest calibration.tests.test_calibration -v

Or::

    python3 -m calibration.tests.test_calibration

All tests use a fresh temporary database; nothing touches the real
state. Synthetic labelled data is built with the REAL scorer
(``xovei_scoring``) so the decisions under test are genuine scorer
output, not hand-made records.
"""

import json
import os
import random
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

APEX_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(APEX_DIR))
sys.path.insert(0, str(APEX_DIR / "xovei-router"))

import xovei_scoring as xs  # noqa: E402
from calibration import calibrator as cal  # noqa: E402
from calibration import checker as checker_mod  # noqa: E402
from calibration import counterfactual as cf_mod  # noqa: E402
from calibration import registry as registry_mod  # noqa: E402
from calibration import report as report_mod  # noqa: E402
from calibration import sentinel as sentinel_mod  # noqa: E402
from calibration import stats as stats_mod  # noqa: E402
from calibration import store as store_mod  # noqa: E402


def _candidate(name, cap, perf, health, avail, track, risk):
    return xs.RouteCandidate(
        name=name, capability_match=cap, performance=perf, risk=risk,
        health=health, availability=avail, track_record=track,
        available=True, policy_allowed=True, dependencies_ready=True,
        margin=None)


def _seed_decision_outcome(db_path, candidate, outcome, detail=None):
    """Score a candidate with the real scorer, record the decision
    and its outcome. Returns (decision_id, outcome_id)."""
    record = xs.score(candidate, "balanced")
    row = store_mod.record_decision(
        db_path, record, "candidate", subject_id=candidate.name,
        link_ledger=True)
    out = store_mod.record_outcome(
        db_path, row["decision_id"], outcome, detail=detail or {},
        source="routing_outcome", actor_id="tester")
    return row["decision_id"], out["outcome_id"]


class CalibrationTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "test.db")
        store_mod.initialize(self.db)

    def tearDown(self):
        for name in os.listdir(self.tmp):
            path = os.path.join(self.tmp, name)
            if os.path.isfile(path):
                os.unlink(path)
        os.rmdir(self.tmp)


class TestStoreCheckRoundTrip(CalibrationTestBase):
    def test_round_trip(self):
        """(a) store/check round-trips."""
        dec_id, _ = _seed_decision_outcome(
            self.db, _candidate("a", 0.9, 0.9, 0.9, 0.9, 0.9, 0.1),
            "success")
        summary = checker_mod.check_new(self.db)
        self.assertEqual(summary["outcomes_checked"], 1)
        self.assertEqual(summary["correct"], 1)
        evidence = store_mod.list_evidence(self.db, status="checked")
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]["verdict"], "correct")
        # Idempotent: a second check changes nothing.
        summary2 = checker_mod.check_new(self.db)
        self.assertEqual(summary2["outcomes_checked"], 0)
        self.assertEqual(summary2["evidence_checked"], 0)

    def test_registry_rejects_unknown_source(self):
        with self.assertRaises(ValueError):
            store_mod.record_evidence(
                self.db, "not_a_source", "decision", "x", "y", {})

    def test_partial_outcome_is_unknown_not_wrong(self):
        dec_id, _ = _seed_decision_outcome(
            self.db, _candidate("a", 0.9, 0.9, 0.9, 0.9, 0.9, 0.1),
            "partial")
        summary = checker_mod.check_new(self.db)
        self.assertEqual(summary["unknown"], 1)
        self.assertEqual(summary["wrong"], 0)

    def test_terminal_outcomes_are_failure_equivalent(self):
        """G1: hard_error / budget_exhausted / gave_up / looped /
        wrong all judge like failure."""
        for outcome in ("hard_error", "budget_exhausted", "gave_up",
                        "looped", "wrong"):
            verdict, _ = checker_mod.judge_candidate(
                "ROUTE_PROPOSAL", outcome)
            self.assertEqual(verdict, "wrong", outcome)
            verdict, _ = checker_mod.judge_candidate(
                "ABSTAIN", outcome)
            self.assertEqual(verdict, "correct", outcome)

    def test_disqualification(self):
        # Self-confirmation: a bucket correction from the router.
        reason = checker_mod.disqualified_reason(
            "bucket_correction", {"created_at_ms": 0},
            {"corrected_by": "router"})
        self.assertIsNotNone(reason)
        # Stale outcome: arrived > 90 days after the decision.
        reason = checker_mod.disqualified_reason(
            "routing_outcome", {"created_at_ms": 100 * 86400 * 1000},
            {}, decision_created_ms=0)
        self.assertIsNotNone(reason)
        # Fresh outcome: usable.
        reason = checker_mod.disqualified_reason(
            "routing_outcome", {"created_at_ms": 10 * 86400 * 1000},
            {}, decision_created_ms=0)
        self.assertIsNone(reason)


class TestLedgerAndAppendOnly(CalibrationTestBase):
    def test_ledger_linkage_and_chain(self):
        dec_id, _ = _seed_decision_outcome(
            self.db, _candidate("a", 0.9, 0.9, 0.9, 0.9, 0.9, 0.1),
            "success")
        row = store_mod.list_decisions(self.db)[0]
        self.assertIsNotNone(row["ledger_event_id"])
        self.assertIsNotNone(row["ledger_event_hash"])
        chain = store_mod.verify_store(self.db)
        self.assertTrue(chain["hashes_ok"])
        self.assertEqual(chain["quick_check"], "ok")
        from calibration import ledger as ledger_mod
        verified = ledger_mod.verify_chain(self.db)
        self.assertTrue(verified["valid"])
        self.assertGreater(verified["events"], 0)

    def test_append_only_triggers(self):
        """E2: content columns refuse UPDATE; DELETE refused;
        bookkeeping columns (ledger ids) still update."""
        dec_id, _ = _seed_decision_outcome(
            self.db, _candidate("a", 0.9, 0.9, 0.9, 0.9, 0.9, 0.1),
            "success")
        conn = store_mod.connect(self.db)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "UPDATE decisions SET score=0.1 WHERE "
                    "decision_id=?", (dec_id,))
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "DELETE FROM decisions WHERE decision_id=?",
                    (dec_id,))
            # Bookkeeping update is allowed.
            conn.execute(
                "UPDATE decisions SET ledger_event_id='evt_test' "
                "WHERE decision_id=?", (dec_id,))
            conn.commit()
        finally:
            conn.close()

    def test_record_hash_detects_tampering(self):
        dec_id, _ = _seed_decision_outcome(
            self.db, _candidate("a", 0.9, 0.9, 0.9, 0.9, 0.9, 0.1),
            "success")
        self.assertTrue(store_mod.verify_store(self.db)["hashes_ok"])
        # Tamper by dropping the trigger (simulating direct file
        # editing, which bypasses the trigger) and changing a value.
        conn = store_mod.connect(self.db)
        try:
            conn.execute("DROP TRIGGER trg_decisions_no_update")
            conn.execute(
                "UPDATE decisions SET score=0.1 WHERE decision_id=?",
                (dec_id,))
            conn.commit()
        finally:
            conn.close()
        result = store_mod.verify_store(self.db)
        self.assertFalse(result["hashes_ok"])
        self.assertEqual(len(result["mismatches"]), 1)

    def test_outcome_idempotency_key(self):
        dec_id, _ = _seed_decision_outcome(
            self.db, _candidate("a", 0.9, 0.9, 0.9, 0.9, 0.9, 0.1),
            "success")
        first = store_mod.record_outcome(
            self.db, dec_id, "success", idempotency_key="k1")
        second = store_mod.record_outcome(
            self.db, dec_id, "success", idempotency_key="k1")
        self.assertEqual(first["outcome_id"], second["outcome_id"])
        self.assertEqual(len(store_mod.list_outcomes(self.db)), 2)


class TestAuthorizationNeverGranted(CalibrationTestBase):
    def test_scores_never_grant_permission(self):
        """(f) authorization stays None on every stored decision."""
        dec_id, _ = _seed_decision_outcome(
            self.db, _candidate("a", 0.9, 0.9, 0.9, 0.9, 0.9, 0.1),
            "success")
        row = store_mod.list_decisions(self.db)[0]
        self.assertIsNone(row["authorization"])
        # A record carrying an authorization is refused outright.
        record = xs.score(
            _candidate("b", 0.9, 0.9, 0.9, 0.9, 0.9, 0.1), "balanced")
        record = dict(record)
        record["authorization"] = "granted"
        with self.assertRaises(ValueError):
            store_mod.record_decision(
                self.db, record, "candidate", subject_id="b")


class TestStats(CalibrationTestBase):
    def test_platt_fit_and_brier(self):
        # Miscalibrated scores: positives cluster at 0.6, negatives
        # at 0.4 — the raw Brier is poor and a Platt map fixes it.
        scores = [0.62, 0.60, 0.58, 0.65, 0.38, 0.40, 0.42, 0.35,
                  0.61, 0.59, 0.41, 0.39]
        labels = [1, 1, 1, 1, 0, 0, 0, 0, 1, 1, 0, 0]
        platt = stats_mod.fit_platt(scores, labels)
        self.assertIsNotNone(platt)
        self.assertGreater(platt[0], 0.0)
        probs = [stats_mod.platt_probability(s, platt) for s in scores]
        self.assertLess(
            stats_mod.brier_score(probs, labels),
            stats_mod.brier_score(scores, labels))
        # Degenerate fits return None.
        self.assertIsNone(stats_mod.fit_platt([0.5] * 5, [1] * 5))
        self.assertIsNone(stats_mod.fit_platt([0.5] * 5, [1, 0, 1, 0, 1]))

    def test_ece(self):
        result = stats_mod.expected_calibration_error(
            [0.9, 0.8, 0.2, 0.1], [1, 1, 0, 0])
        self.assertAlmostEqual(result["ece"], 0.15)
        self.assertAlmostEqual(result["mce"], 0.2)

    def test_beta_shrinkage(self):
        """A 1/1 bucket reports 0.60, not 1.00; a 40/50 bucket is
        barely moved."""
        self.assertAlmostEqual(
            stats_mod.beta_posterior_mean(1, 1), 0.6)
        self.assertAlmostEqual(
            stats_mod.beta_posterior_mean(40, 50), 42 / 54, places=3)

    def test_decay(self):
        self.assertAlmostEqual(
            stats_mod.decay_weight(90 * 86400 * 1000), 0.5)
        self.assertAlmostEqual(
            stats_mod.decay_weight(0), 1.0)


class TestCounterfactual(CalibrationTestBase):
    def test_replay_and_snips(self):
        logged = [
            {"ranking": [{"candidate": "a", "score": 0.9,
                          "decision": "ROUTE_PROPOSAL"},
                         {"candidate": "b", "score": 0.5,
                          "decision": "REVIEW"}],
             "action": "a", "reward": 1, "propensity": 1.0},
            {"ranking": [{"candidate": "a", "score": 0.4,
                          "decision": "ABSTAIN"},
                         {"candidate": "b", "score": 0.8,
                          "decision": "ROUTE_PROPOSAL"}],
             "action": "b", "reward": 0, "propensity": 1.0},
        ]

        def target_policy(ranking):
            best = max((r for r in ranking if r["score"] is not None),
                       key=lambda r: r["score"])
            return best["candidate"]

        replay = cf_mod.replay_value(logged, target_policy)
        self.assertEqual(replay["coverage"], 1.0)
        self.assertAlmostEqual(replay["value"], 0.5)
        snips = cf_mod.snips_value(logged, target_policy)
        self.assertEqual(snips["value"], replay["value"])
        self.assertIn("deterministic", snips["note"])

    def test_thompson_sampling(self):
        rng = random.Random(7)
        posteriors = {"a": (51.0, 2.0), "b": (2.0, 51.0)}
        wins = {"a": 0, "b": 0}
        for _ in range(200):
            action, _ = cf_mod.thompson_choice(
                ["a", "b"], posteriors, rng)
            wins[action] += 1
        self.assertGreater(wins["a"], 190)
        self.assertEqual(
            cf_mod.posteriors_from_checked([
                {"candidate": "a", "verdict": "correct"},
                {"candidate": "a", "verdict": "wrong"},
                {"candidate": "b", "verdict": "correct"}]),
            {"a": (2.0, 2.0), "b": (2.0, 1.0)})


class TestSentinel(CalibrationTestBase):
    def test_golden_passes_v1(self):
        state = store_mod.get_state(self.db)
        result = sentinel_mod.check_sentinel(
            self.db, state["balanced_weights"], state["thresholds"])
        self.assertTrue(result["hash_ok"])
        self.assertTrue(result["gate_passed"])
        self.assertEqual(result["passed"], result["cases_n"])

    def test_mirror_matches_real_scorer(self):
        rng = random.Random(3)
        weights = dict(xs.PROFILES["balanced"])
        thresholds = {"route": 0.65, "review": 0.45}
        for i in range(300):
            cand = _candidate(
                "c%d" % i, round(rng.random(), 2),
                round(rng.random(), 2), round(rng.random(), 2),
                round(rng.random(), 2), round(rng.random(), 2),
                round(rng.random(), 2))
            cand = xs.RouteCandidate(
                name=cand.name, capability_match=cand.capability_match,
                performance=cand.performance, risk=cand.risk,
                health=cand.health, availability=cand.availability,
                track_record=cand.track_record,
                available=rng.random() > 0.2,
                policy_allowed=rng.random() > 0.2,
                dependencies_ready=rng.random() > 0.3,
                margin=None if rng.random() > 0.3 else -1.0)
            real = xs.score(cand, "balanced")
            mine = sentinel_mod.score_with_weights(
                {"name": cand.name,
                 "capability_match": cand.capability_match,
                 "performance": cand.performance, "risk": cand.risk,
                 "health": cand.health,
                 "availability": cand.availability,
                 "track_record": cand.track_record,
                 "available": cand.available,
                 "policy_allowed": cand.policy_allowed,
                 "dependencies_ready": cand.dependencies_ready,
                 "margin": cand.margin},
                weights, thresholds)
            self.assertEqual(real["decision"], mine["decision"])
            self.assertEqual(real["score"], mine["score"])

    def test_mirror_agrees_on_every_gate_individually(self):
        """One candidate per hard gate, both scorers, same verdict.

        The random grid above mostly exercises the score band; a gate
        added to xovei_scoring and forgotten in the mirror could pass
        it and still diverge in production. This pins each gate by
        name (audit finding 2.3).
        """
        weights = dict(xs.PROFILES["balanced"])
        thresholds = {"route": xs.THRESHOLD_ROUTE, "review": xs.THRESHOLD_REVIEW}
        base = dict(name="g", capability_match=0.9, performance=0.9,
                    risk=0.1, health=1.0, availability=None,
                    track_record=None, available=True, policy_allowed=True,
                    dependencies_ready=True, margin=None)
        cases = {
            "risk-above-quarantine": dict(risk=xs.RISK_QUARANTINE + 0.01),
            "risk-at-quarantine": dict(risk=xs.RISK_QUARANTINE),
            "unavailable": dict(available=False),
            "policy-blocked": dict(policy_allowed=False),
            "deps-not-ready": dict(dependencies_ready=False),
            "negative-margin": dict(margin=-0.01),
            "zero-margin": dict(margin=0.0),
            "risk-out-of-range": dict(risk=1.5),
        }
        for label, override in cases.items():
            payload = dict(base)
            payload.update(override)
            cand = xs.RouteCandidate(**payload)
            real = xs.score(cand, "balanced")
            mine = sentinel_mod.score_with_weights(payload, weights, thresholds)
            self.assertEqual(real["decision"], mine["decision"],
                             "mirror diverges on gate %r" % label)
            self.assertEqual(real["score"], mine["score"],
                             "mirror score diverges on gate %r" % label)

    def test_wild_weights_fail_the_gate(self):
        data, _sha = sentinel_mod.load_golden()
        wild = {"capability_match": 0.05, "performance": 0.85,
                "health": 0.02, "availability": 0.03,
                "track_record": 0.05, "risk": -0.02}
        result = sentinel_mod.eval_golden(
            wild, {"route": 0.65, "review": 0.45}, data["cases"])
        self.assertFalse(result["gate_passed"])
        self.assertEqual(result["safety_failed"], 0)
        self.assertGreater(result["failed"], 2)


def _seed_direction_data(db_path, n_pairs=40):
    """Trap rows (high capability, low health, REVIEW, fail) and
    good rows (low capability, high health, REVIEW, succeed),
    interleaved. Under v1.0 both groups sit in REVIEW and are
    judged wrong; one bounded step should flip both groups to
    their implied bands."""
    for _ in range(n_pairs):
        _seed_decision_outcome(
            db_path,
            _candidate("trap", 0.9, 0.5, 0.1, 0.3, 0.2, 0.2),
            "failure")
        _seed_decision_outcome(
            db_path,
            _candidate("good", 0.5, 0.9, 0.9, 0.9, 0.9, 0.1),
            "success")


class TestCalibrate(CalibrationTestBase):
    def test_below_minimum_goes_to_review(self):
        """(d) fewer than 30 newly checked outcomes -> REVIEW."""
        for i in range(10):
            _seed_decision_outcome(
                self.db,
                _candidate("a", 0.9, 0.9, 0.9, 0.9, 0.9, 0.1),
                "success")
        result = cal.calibrate(self.db)
        self.assertEqual(result["status"], "review")
        self.assertIn("below minimum sample", result["reasons"][0])
        self.assertIsNotNone(result["proposal_id"])
        state = store_mod.get_state(self.db)
        self.assertEqual(state["balanced_weights"],
                         store_mod.INITIAL_BALANCED_WEIGHTS)
        self.assertEqual(len(store_mod.list_calibrations(self.db)), 0)

    def test_direction_and_apply(self):
        """(b) calibration moves weights in the right direction and
        applies when every gate passes."""
        _seed_direction_data(self.db)
        result = cal.calibrate(self.db)
        self.assertEqual(result["status"], "applied", result)
        after = result["weights_after"]
        before = store_mod.INITIAL_BALANCED_WEIGHTS
        # Health (the factor that separated correct from wrong) gains
        # weight; capability (which misled the router) loses weight.
        self.assertGreater(after["health"], before["health"])
        self.assertLess(after["capability_match"],
                        before["capability_match"])
        # |risk| does not decrease (tightening).
        self.assertGreaterEqual(abs(after["risk"]), abs(before["risk"]))
        # Bounds hold.
        for factor in cal.FACTORS:
            self.assertLessEqual(
                abs(after[factor] - before[factor]), 0.05)
        self.assertEqual(result["evidence"]["error_before"], 0.5)
        self.assertEqual(result["evidence"]["error_after"], 0.0)
        state = store_mod.get_state(self.db)
        self.assertEqual(state["balanced_weights"], after)
        self.assertEqual(state["release_id"], result["release_id"])

    def test_noop_on_rerun(self):
        """(g) re-running with no new data is a no-op."""
        _seed_direction_data(self.db)
        first = cal.calibrate(self.db)
        self.assertEqual(first["status"], "applied")
        second = cal.calibrate(self.db)
        self.assertEqual(second["status"], "no-op")
        self.assertEqual(len(store_mod.list_calibrations(self.db)), 1)

    def test_wild_swing_not_applied(self):
        """(c) a wild weight swing goes to REVIEW, never applied."""
        _seed_direction_data(self.db)
        wild = {"capability_match": 0.05, "performance": 0.85,
                "health": 0.02, "availability": 0.03,
                "track_record": 0.05, "risk": -0.02}
        with mock.patch.object(
                cal, "propose_weights",
                return_value=(wild, {"r_pb": {}, "notes": []})):
            result = cal.calibrate(self.db)
        self.assertEqual(result["status"], "review")
        self.assertTrue(any("more than" in r or "movement" in r
                            for r in result["reasons"]))
        state = store_mod.get_state(self.db)
        self.assertEqual(state["balanced_weights"],
                         store_mod.INITIAL_BALANCED_WEIGHTS)

    def test_tightening_rule(self):
        """A loosening proposal (route threshold down) goes to
        REVIEW even if the error improves."""
        _seed_direction_data(self.db)
        with mock.patch.object(
                cal, "propose_thresholds",
                return_value=({"route": 0.60, "review": 0.45},
                              {"cost_before": 10.0, "cost_after": 0.0,
                               "best_unbounded": {"route": 0.60,
                                                  "review": 0.45},
                               "notes": []})):
            result = cal.calibrate(self.db)
        self.assertEqual(result["status"], "review")
        self.assertTrue(any("loosening" in r for r in result["reasons"]))

    def test_kill_switch(self):
        _seed_direction_data(self.db)
        cal.kill(self.db, "test kill")
        result = cal.calibrate(self.db)
        self.assertEqual(result["status"], "killed")
        self.assertEqual(len(store_mod.list_calibrations(self.db)), 0)
        cal.unkill(self.db, "test unkill", actor_id="tester")
        result = cal.calibrate(self.db)
        self.assertEqual(result["status"], "applied")

    def test_deadman_switch(self):
        _seed_direction_data(self.db)
        store_mod.update_state(
            self.db,
            last_heartbeat_ms=store_mod.now_ms()
            - 10 * 24 * 60 * 60 * 1000)
        result = cal.calibrate(self.db)
        self.assertEqual(result["status"], "stale")
        self.assertIsNotNone(result["proposal_id"])
        self.assertEqual(len(store_mod.list_calibrations(self.db)), 0)

    def test_freeze_on_drift(self):
        _seed_direction_data(self.db)
        with mock.patch.object(
                cal, "check_drift",
                return_value={"psi": 0.5, "psi_band": "significant drift",
                              "ddm": {"status": "stable"},
                              "n_reference": 40, "n_current": 40}):
            result = cal.calibrate(self.db)
        self.assertEqual(result["status"], "frozen")
        state = store_mod.get_state(self.db)
        self.assertTrue(state["frozen"])
        # A frozen loop refuses to calibrate again.
        result2 = cal.calibrate(self.db)
        self.assertEqual(result2["status"], "frozen")

    def test_rollback_restores_previous_weights(self):
        """(e) rollback restores the weights from before the update."""
        _seed_direction_data(self.db)
        applied = cal.calibrate(self.db)
        self.assertEqual(applied["status"], "applied")
        plan = cal.rollback(self.db, dry_run=True)
        self.assertEqual(plan["plan"]["weights"],
                         store_mod.INITIAL_BALANCED_WEIGHTS)
        # Issue the exact approval the plan requires, then roll back.
        core_dir = APEX_DIR / "handoff-core"
        sys.path.insert(0, str(core_dir))
        from agios.approvals import issue_approval
        approval = issue_approval(
            self.db, "tester", "calibration.rollback", "calibration",
            plan["plan"], ttl_seconds=900)
        row = cal.rollback(self.db, approval_id=approval["approval_id"],
                           actor_id="tester")
        self.assertEqual(row["kind"], "rollback")
        self.assertEqual(row["reverts_calibration_id"],
                         applied["calibration_id"])
        state = store_mod.get_state(self.db)
        self.assertEqual(state["balanced_weights"],
                         store_mod.INITIAL_BALANCED_WEIGHTS)

    def test_guard_mining(self):
        rows = []
        for i in range(5):
            rows.append({"kind": "candidate", "verdict": "wrong",
                         "factors": {"capability_match": 0.9,
                                     "performance": 0.9, "health": 0.9,
                                     "availability": 0.9,
                                     "track_record": 0.9, "risk": 0.95},
                         "candidate_or_bucket": "x",
                         "evidence_id": "e%d" % i})
        for i in range(5):
            rows.append({"kind": "candidate", "verdict": "correct",
                         "factors": {"capability_match": 0.5,
                                     "performance": 0.5, "health": 0.5,
                                     "availability": 0.5,
                                     "track_record": 0.5, "risk": 0.1},
                         "candidate_or_bucket": "y",
                         "evidence_id": "g%d" % i})
        guards = cal.mine_guards(rows)
        self.assertTrue(any("risk > " in g["condition"]
                            for g in guards))

    def test_cost_weighted_thresholds(self):
        # Rows: implied-route scores 0.55-0.64, implied-abstain
        # scores 0.50-0.68 (overlapping, so the optimum trades false
        # routes against false abstains). Every positive factor equals
        # the score and risk is 0, so re-scoring under any weights
        # whose positives sum to 1.00 reproduces the score. With
        # false-route cost 10x false-abstain, the unbounded optimum
        # route threshold should sit higher than with equal costs.
        def row(score, outcome):
            factors = {"capability_match": score, "performance": score,
                       "health": score, "availability": score,
                       "track_record": score, "risk": 0.0}
            return {"kind": "candidate", "verdict": "correct",
                    "decision": "REVIEW", "score": score,
                    "factors": factors, "ranking": [],
                    "candidate_or_bucket": "a",
                    "payload": {"outcome": outcome}}

        rows = []
        for i in range(10):
            rows.append(row(0.55 + i * 0.01, "success"))
            rows.append(row(0.50 + i * 0.02, "failure"))
        weights = dict(store_mod.INITIAL_BALANCED_WEIGHTS)
        _eq, eq_info = cal.propose_thresholds(
            rows, {"route": 0.65, "review": 0.45}, weights,
            costs={"false_route": 1.0, "false_abstain": 1.0,
                   "review": 0.3})
        _pr, pr_info = cal.propose_thresholds(
            rows, {"route": 0.65, "review": 0.45}, weights,
            costs={"false_route": 10.0, "false_abstain": 1.0,
                   "review": 0.3})
        self.assertGreaterEqual(
            pr_info["best_unbounded"]["route"],
            eq_info["best_unbounded"]["route"])
        # And the clamped (returned) thresholds stay within bounds.
        for thresholds in (_eq, _pr):
            self.assertLessEqual(
                abs(thresholds["route"] - 0.65), 0.05)
            self.assertLessEqual(
                abs(thresholds["review"] - 0.45), 0.05)

    def test_shadow_eval(self):
        _seed_direction_data(self.db, n_pairs=20)
        checker_mod.check_new(self.db)
        dataset = cal.build_checked_dataset(self.db)
        state = store_mod.get_state(self.db)
        shadow = cal.shadow_eval(
            {"capability_match": 0.30, "performance": 0.25,
             "health": 0.20, "availability": 0.15,
             "track_record": 0.10, "risk": -0.20},
            {"route": 0.65, "review": 0.45}, dataset,
            state["balanced_weights"], state["thresholds"])
        self.assertLess(shadow["error_proposed"], shadow["error_live"])
        self.assertLess(shadow["agreement"], 1.0)

    def test_apply_review_flow(self):
        _seed_direction_data(self.db, n_pairs=5)
        result = cal.calibrate(self.db)
        self.assertEqual(result["status"], "review")
        proposal_id = result["proposal_id"]
        conn = store_mod.connect(self.db)
        proposal = dict(conn.execute(
            "SELECT * FROM review_proposals WHERE proposal_id=?",
            (proposal_id,)).fetchone())
        conn.close()
        parameters = json.loads(proposal["parameters_json"])
        core_dir = APEX_DIR / "handoff-core"
        sys.path.insert(0, str(core_dir))
        from agios.approvals import issue_approval
        approval = issue_approval(
            self.db, "tester", proposal["action_type"],
            proposal["scope"], parameters, ttl_seconds=900)
        row = cal.apply_review(self.db, proposal_id,
                               approval["approval_id"], "tester")
        self.assertEqual(row["kind"], "review")
        self.assertEqual(row["approval_id"], approval["approval_id"])


class TestReport(CalibrationTestBase):
    def test_report_sections(self):
        _seed_direction_data(self.db, n_pairs=20)
        checker_mod.check_new(self.db)
        rep = report_mod.collect_report(self.db)
        self.assertIn("reliability", rep)
        self.assertIn("per_factor", rep)
        self.assertIn("calibration_history", rep)
        self.assertIn("counterfactual", rep)
        self.assertIn("label_delay", rep)
        self.assertEqual(rep["counts"]["decisions"], 40)
        text = report_mod.print_report(self.db)
        self.assertIn("CALIBRATION RESEARCH REPORT", text)
        self.assertIn("Per-factor predictive value", text)

    def test_pgr_from_exploration_slice(self):
        # Exploration decisions (random slice) succeed at chance;
        # exploitation decisions succeed more often.
        for i in range(10):
            record = xs.score(
                _candidate("exp", 0.5, 0.5, 0.5, 0.5, 0.5, 0.5),
                "balanced")
            row = store_mod.record_decision(
                self.db, record, "candidate", subject_id="exp",
                exploration=True)
            store_mod.record_outcome(
                self.db, row["decision_id"],
                "success" if i < 5 else "failure")
        for i in range(10):
            record = xs.score(
                _candidate("live", 0.9, 0.9, 0.9, 0.9, 0.9, 0.1),
                "balanced")
            row = store_mod.record_decision(
                self.db, record, "candidate", subject_id="live")
            store_mod.record_outcome(
                self.db, row["decision_id"],
                "success" if i < 9 else "failure")
        checker_mod.check_new(self.db)
        rep = report_mod.collect_report(self.db)
        cf = rep["counterfactual"]
        self.assertEqual(cf["n_exploration"], 10)
        self.assertEqual(cf["n_exploitation"], 10)
        self.assertAlmostEqual(cf["q_random_exploration"], 0.5)
        self.assertAlmostEqual(cf["q_router_exploitation"], 0.9)


class TestCLI(CalibrationTestBase):
    def test_cli_end_to_end(self):
        from calibration import cli as cli_mod
        self.assertEqual(cli_mod.main(["init", "--db", self.db]), 0)
        candidates = [{
            "name": "a", "capability_match": 0.9, "performance": 0.9,
            "risk": 0.1, "health": 0.9, "availability": 0.9,
            "track_record": 0.9, "dependencies_ready": True}]
        path = os.path.join(self.tmp, "cands.json")
        with open(path, "w") as fh:
            json.dump(candidates, fh)
        self.assertEqual(cli_mod.main(
            ["route", "--db", self.db, "--candidates", path]), 0)
        decision = store_mod.list_decisions(self.db)[0]
        self.assertEqual(
            cli_mod.main(["record-outcome", "--db", self.db,
                          "--decision-id", decision["decision_id"],
                          "--outcome", "success"]), 0)
        self.assertEqual(cli_mod.main(["check", "--db", self.db]), 0)
        self.assertEqual(cli_mod.main(["status", "--db", self.db]), 0)
        self.assertEqual(cli_mod.main(["report", "--db", self.db]), 0)
        self.assertEqual(
            cli_mod.main(["heartbeat-check", "--db", self.db]), 0)
        self.assertEqual(
            cli_mod.main(["golden", "--db", self.db, "list"]), 0)


class TestDDMBurnIn(unittest.TestCase):
    """Regression: DDM must not fire drift on a cold start (Dec 2026).

    The run-#2 error stream (40 outcomes, first two correct, 13 wrong
    total) froze the loop because the running minimum was tracked from
    t = 1: an error-free start pinned p_min = s_min = 0, so the drift
    threshold was 0 and any later error rate read as drift.
    """

    def test_cold_start_stream_is_stable(self):
        seq = "1101101010111011110100001001011111111111"
        errors = [0 if c == "1" else 1 for c in seq]
        result = stats_mod.ddm_status(errors)
        self.assertEqual(result["status"], "stable")
        self.assertGreater(result["p_min"], 0.0)

    def test_genuine_rise_still_fires(self):
        # 30 correct, then 30 wrong: a real rise must still trip drift.
        errors = [0] * 30 + [1] * 30
        result = stats_mod.ddm_status(errors)
        self.assertEqual(result["status"], "drift")

    def test_error_free_stream_is_stable(self):
        result = stats_mod.ddm_status([0] * 40)
        self.assertEqual(result["status"], "stable")


if __name__ == "__main__":
    unittest.main()
