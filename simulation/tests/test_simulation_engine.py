"""Tests for simulation engine v1.

Worked example (hand-computed, RSE FILE 38 section 3 formula):
  SCORE = 0.30*Performance + 0.25*Stability + 0.20*Efficiency
        + 0.15*Scalability + 0.10*Risk
  Branch A (80, 70, 60, 90, 20):
    24.0 + 17.5 + 12.0 + 13.5 + 2.0 = 69.0
  Branch B (90, 90, 90, 90, 10):
    27.0 + 22.5 + 18.0 + 13.5 + 1.0 = 82.0
  Branch C (50, 60, 70, 40, 80):
    15.0 + 15.0 + 14.0 + 6.0 + 8.0 = 58.0
  Ranking: B (82.0) > A (69.0) > C (58.0).

Confidence (hand-computed, RSE FILE 38 section 6):
  CONFIDENCE = 0.40*Accuracy + 0.25*Consistency
             + 0.20*Completeness + 0.15*Novelty
  Evidence (80, 60, 70, 40):
    32.0 + 15.0 + 14.0 + 6.0 = 67.0 -> band medium (50-69).

Scenario (hand-computed): branch A with performance +0.03 (relative):
  performance 80 -> 80 * 1.03 = 82.4
  score 0.30*82.4 + 17.5 + 12.0 + 13.5 + 2.0 = 24.72 + 45.0 = 69.72.
"""

import json
import os
import sys
import unittest
from pathlib import Path

# Allow running from the repo root (like every other module's suite):
# the engine lives in this test file's parent directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from simulation_engine import (
    AnomalyRecord,
    Branch,
    BranchFactors,
    ConfidenceEvidence,
    ExecutionRefusedError,
    PlanCandidate,
    Scenario,
    SimulationRun,
    apply_scenario,
    assert_plan_candidate_only,
    attach_execution_command,
    branch_score,
    confidence_band,
    confidence_score,
    rank_branches,
    validate_backend,
)

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE_PATH = os.path.join(HERE, "..", "simulation_engine.py")

EVIDENCE_MID = ConfidenceEvidence(
    accuracy=80, consistency=60, completeness=70, novelty=40)
EVIDENCE_HIGH = ConfidenceEvidence(
    accuracy=90, consistency=90, completeness=90, novelty=90)
EVIDENCE_LOW = ConfidenceEvidence(
    accuracy=50, consistency=50, completeness=50, novelty=50)

FACTORS_A = BranchFactors(
    performance=80, stability=70, efficiency=60, scalability=90, risk=20)
FACTORS_B = BranchFactors(
    performance=90, stability=90, efficiency=90, scalability=90, risk=10)
FACTORS_C = BranchFactors(
    performance=50, stability=60, efficiency=70, scalability=40, risk=80)


def make_branch(branch_id, factors=FACTORS_A, evidence=EVIDENCE_MID,
                parent=None, delta=0.0, risk_level="low", depth=0):
    return Branch(
        branch_id=branch_id,
        parent_branch_id=parent,
        parameter_delta=delta,
        factors=factors,
        evidence=evidence,
        assumptions=("assumption one", "assumption two"),
        risk_level=risk_level,
        depth=depth,
    )


class TestBranchScore(unittest.TestCase):
    def test_worked_example_hand_computed(self):
        self.assertEqual(branch_score(FACTORS_A), 69.0)
        self.assertEqual(branch_score(FACTORS_B), 82.0)
        self.assertEqual(branch_score(FACTORS_C), 58.0)

    def test_score_from_dict(self):
        self.assertEqual(branch_score({
            "performance": 80, "stability": 70, "efficiency": 60,
            "scalability": 90, "risk": 20}), 69.0)

    def test_score_bounds(self):
        self.assertEqual(branch_score(BranchFactors(
            performance=0, stability=0, efficiency=0, scalability=0,
            risk=0)), 0.0)
        self.assertEqual(branch_score(BranchFactors(
            performance=100, stability=100, efficiency=100,
            scalability=100, risk=100)), 100.0)

    def test_factor_out_of_range_rejected(self):
        with self.assertRaises(ValueError):
            BranchFactors(performance=101, stability=50, efficiency=50,
                          scalability=50, risk=50)
        with self.assertRaises(ValueError):
            BranchFactors(performance=50, stability=-1, efficiency=50,
                          scalability=50, risk=50)

    def test_risk_term_verbatim(self):
        # The RSE formula as written ADDS 0.10*Risk. Two branches
        # identical except risk 20 vs 30 therefore differ by exactly
        # +1.0. This is the verbatim spec behaviour, not a design
        # choice — the sign convention is the open question C-742
        # (candidate) in the README. The test pins the verbatim
        # behaviour so any future ruling changes it deliberately.
        low = BranchFactors(performance=80, stability=70, efficiency=60,
                            scalability=90, risk=20)
        high = BranchFactors(performance=80, stability=70, efficiency=60,
                             scalability=90, risk=30)
        self.assertEqual(branch_score(high) - branch_score(low), 1.0)


class TestConfidence(unittest.TestCase):
    def test_worked_example_hand_computed(self):
        self.assertEqual(confidence_score(EVIDENCE_MID), 67.0)

    def test_higher_evidence_higher_confidence(self):
        # The direction the test must prove: more evidence -> higher
        # confidence, on every axis and in aggregate.
        self.assertEqual(confidence_score(EVIDENCE_HIGH), 90.0)
        self.assertEqual(confidence_score(EVIDENCE_LOW), 50.0)
        self.assertGreater(confidence_score(EVIDENCE_HIGH),
                           confidence_score(EVIDENCE_MID))
        self.assertGreater(confidence_score(EVIDENCE_MID),
                           confidence_score(EVIDENCE_LOW))
        # Single-axis improvement raises confidence by weight * delta.
        better_accuracy = ConfidenceEvidence(
            accuracy=90, consistency=60, completeness=70, novelty=40)
        self.assertEqual(
            confidence_score(better_accuracy)
            - confidence_score(EVIDENCE_MID), 4.0)  # 0.40 * 10
        better_novelty = ConfidenceEvidence(
            accuracy=80, consistency=60, completeness=70, novelty=50)
        self.assertEqual(
            confidence_score(better_novelty)
            - confidence_score(EVIDENCE_MID), 1.5)  # 0.15 * 10

    def test_confidence_bounds(self):
        self.assertEqual(confidence_score(ConfidenceEvidence(
            accuracy=100, consistency=100, completeness=100,
            novelty=100)), 100.0)
        self.assertEqual(confidence_score(ConfidenceEvidence(
            accuracy=0, consistency=0, completeness=0, novelty=0)), 0.0)

    def test_bands(self):
        self.assertEqual(confidence_band(100.0)[0], "very_high")
        self.assertEqual(confidence_band(90.0)[0], "very_high")
        self.assertEqual(confidence_band(89.0)[0], "high")
        self.assertEqual(confidence_band(70.0)[0], "high")
        self.assertEqual(confidence_band(69.0)[0], "medium")
        self.assertEqual(confidence_band(67.0)[0], "medium")
        self.assertEqual(confidence_band(50.0)[0], "medium")
        self.assertEqual(confidence_band(49.0)[0], "low")
        self.assertEqual(confidence_band(30.0)[0], "low")
        self.assertEqual(confidence_band(29.0)[0], "very_low")
        self.assertEqual(confidence_band(0.0)[0], "very_low")
        self.assertEqual(confidence_band(67.0)[1], "review required")
        self.assertEqual(confidence_band(95.0)[1], "proceed immediately")


class TestRanking(unittest.TestCase):
    def test_ranking_order_hand_computed(self):
        rows = rank_branches([
            make_branch("a", FACTORS_A),
            make_branch("b", FACTORS_B),
            make_branch("c", FACTORS_C),
        ])
        self.assertEqual(
            [r["branch"].branch_id for r in rows], ["b", "a", "c"])
        self.assertEqual([r["score"] for r in rows], [82.0, 69.0, 58.0])
        self.assertTrue(all(r["eligible"] for r in rows))

    def test_ranking_tie_break_confidence_then_id(self):
        same_score = BranchFactors(
            performance=80, stability=70, efficiency=60, scalability=90,
            risk=20)
        high_conf = make_branch("b1", same_score, EVIDENCE_HIGH)
        low_conf = make_branch("b2", same_score, EVIDENCE_LOW)
        rows = rank_branches([low_conf, high_conf])
        self.assertEqual(rows[0]["branch"].branch_id, "b1")
        # Equal score AND confidence: deterministic by branch_id.
        twin1 = make_branch("a-twin", same_score, EVIDENCE_MID)
        twin2 = make_branch("b-twin", same_score, EVIDENCE_MID)
        rows = rank_branches([twin2, twin1])
        self.assertEqual(
            [r["branch"].branch_id for r in rows],
            ["a-twin", "b-twin"])

    def test_critical_risk_ineligible_but_present(self):
        rows = rank_branches([
            make_branch("safe", FACTORS_B, risk_level="low"),
            make_branch("danger", FACTORS_B, risk_level="critical"),
        ])
        self.assertEqual(rows[0]["branch"].branch_id, "danger")
        self.assertFalse(rows[0]["eligible"])
        self.assertIn("STOP", rows[0]["ineligibility_reason"])
        self.assertTrue(rows[1]["eligible"])
        # Ineligible branch stays in the ranking with its reason:
        # no failed branch silently disappears (R-08 PART 16).


class TestBranchModelLimits(unittest.TestCase):
    def test_parameter_delta_limit(self):
        run = SimulationRun(seed=7)
        run.add_branch(make_branch("root", delta=0.0))
        with self.assertRaises(ValueError):
            run.add_branch(make_branch("over", parent="root", delta=0.031,
                                       depth=1))
        ok = run.add_branch(make_branch("edge", parent="root", delta=0.03,
                                        depth=1))
        self.assertEqual(ok.branch_id, "edge")

    def test_parent_must_exist(self):
        run = SimulationRun(seed=7)
        with self.assertRaises(ValueError):
            run.add_branch(make_branch("orphan", parent="missing",
                                       depth=1))

    def test_max_depth_10(self):
        run = SimulationRun(seed=7)
        run.add_branch(make_branch("d0", delta=0.0))
        parent = "d0"
        for depth in range(1, 11):
            run.child_branch(parent, "d%d" % depth, 0.01,
                             FACTORS_A, EVIDENCE_MID)
            parent = "d%d" % depth
        self.assertEqual(run.branches["d10"].depth, 10)
        with self.assertRaises(ValueError):
            run.child_branch("d10", "d11", 0.01, FACTORS_A, EVIDENCE_MID)

    def test_max_branching_factor_4(self):
        run = SimulationRun(seed=7)
        run.add_branch(make_branch("root", delta=0.0))
        for i in range(4):
            run.child_branch("root", "kid%d" % i, 0.01,
                             FACTORS_A, EVIDENCE_MID)
        with self.assertRaises(ValueError):
            run.child_branch("root", "kid4", 0.01,
                             FACTORS_A, EVIDENCE_MID)

    def test_duplicate_branch_id_rejected(self):
        run = SimulationRun(seed=7)
        run.add_branch(make_branch("root", delta=0.0))
        with self.assertRaises(ValueError):
            run.add_branch(make_branch("root", delta=0.0))

    def test_unknown_risk_level_rejected(self):
        with self.assertRaises(ValueError):
            make_branch("x", risk_level="extreme")

    def test_run_id_deterministic(self):
        a = SimulationRun(seed=7, name="demo")
        b = SimulationRun(seed=7, name="demo")
        c = SimulationRun(seed=8, name="demo")
        self.assertEqual(a.run_id, b.run_id)
        self.assertNotEqual(a.run_id, c.run_id)
        self.assertTrue(a.run_id.startswith("sim_"))


class TestScenarios(unittest.TestCase):
    def test_scenario_hand_computed(self):
        run = SimulationRun(seed=7)
        run.add_branch(make_branch("a", FACTORS_A, delta=0.0))
        scenario = Scenario("perf_up", (("performance", 0.03),))
        result = run.run_scenario("a", scenario)
        self.assertEqual(result["base_score"], 69.0)
        self.assertEqual(result["scenario_score"], 69.72)
        self.assertEqual(result["scenario_factors"]["performance"], 82.4)

    def test_scenario_delta_over_limit_rejected(self):
        run = SimulationRun(seed=7)
        run.add_branch(make_branch("a", FACTORS_A, delta=0.0))
        scenario = Scenario("too_big", (("performance", 0.04),))
        with self.assertRaises(ValueError):
            run.run_scenario("a", scenario)
        with self.assertRaises(ValueError):
            run.add_scenario(scenario)

    def test_apply_scenario_clamps_to_100(self):
        factors = BranchFactors(performance=99, stability=70,
                                efficiency=60, scalability=90, risk=20)
        out = apply_scenario(
            factors, Scenario("push", (("performance", 0.03),)))
        self.assertEqual(out.performance, 100.0)

    def test_monte_carlo_deterministic_same_seed(self):
        run1 = SimulationRun(seed=42)
        run1.add_branch(make_branch("a", FACTORS_A, delta=0.0))
        run2 = SimulationRun(seed=42)
        run2.add_branch(make_branch("a", FACTORS_A, delta=0.0))
        r1 = run1.run_monte_carlo("a", samples=100)
        r2 = run2.run_monte_carlo("a", samples=100)
        self.assertEqual(r1, r2)
        self.assertEqual(r1["seed"], 42)
        self.assertEqual(r1["samples"], 100)
        self.assertEqual(r1["base_score"], 69.0)
        self.assertLessEqual(r1["min_score"], r1["mean_score"])
        self.assertLessEqual(r1["mean_score"], r1["max_score"])

    def test_monte_carlo_different_seed_differs(self):
        run1 = SimulationRun(seed=42)
        run1.add_branch(make_branch("a", FACTORS_A, delta=0.0))
        run2 = SimulationRun(seed=43)
        run2.add_branch(make_branch("a", FACTORS_A, delta=0.0))
        self.assertNotEqual(run1.run_monte_carlo("a", samples=100),
                            run2.run_monte_carlo("a", samples=100))

    def test_plan_candidates_carry_scenario_summary(self):
        run = SimulationRun(seed=7)
        run.add_branch(make_branch("a", FACTORS_A, delta=0.0))
        run.add_scenario(Scenario("perf_up", (("performance", 0.03),)))
        run.run_all_scenarios()
        candidates = run.plan_candidates()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(
            candidates[0].scenario_summary, {"perf_up": 69.72})


class TestAnomalyAndReversion(unittest.TestCase):
    def test_hallucination_retracts_branch(self):
        run = SimulationRun(seed=7)
        run.add_branch(make_branch("root", FACTORS_B, delta=0.0))
        run.child_branch("root", "kid", 0.01, FACTORS_A, EVIDENCE_MID)
        record = run.record_anomaly(
            "kid", "hallucination", "low",
            "impossible result: score outside [0, 100]")
        self.assertEqual(record.action.split(";")[0], "retract branch")
        self.assertEqual(record.reverted_to, "root")
        branch = run.branches["kid"]
        self.assertEqual(branch.anomaly_state, "RETRACTED")
        self.assertEqual(branch.termination_state, "RETRACTED")
        # Retracted branch is excluded from candidates but stays ranked.
        self.assertEqual(
            [c.branch_id for c in run.plan_candidates()], ["root"])
        self.assertEqual(
            [r["branch"].branch_id for r in run.ranking()],
            ["root", "kid"])

    def test_critical_severity_retracts(self):
        run = SimulationRun(seed=7)
        run.add_branch(make_branch("a", FACTORS_A, delta=0.0))
        run.record_anomaly("a", "resource_exhaustion", "critical",
                           "out of memory in scenario run")
        self.assertEqual(run.branches["a"].termination_state, "RETRACTED")

    def test_low_severity_detected_not_retracted(self):
        run = SimulationRun(seed=7)
        run.add_branch(make_branch("a", FACTORS_A, delta=0.0))
        run.record_anomaly("a", "unexpected_outcome", "low",
                           "score 2 points below expectation")
        branch = run.branches["a"]
        self.assertEqual(branch.anomaly_state, "DETECTED")
        self.assertEqual(branch.termination_state, "RUNNING")
        self.assertEqual(len(run.plan_candidates()), 1)

    def test_failed_branch_stays_in_ranking(self):
        run = SimulationRun(seed=7)
        run.add_branch(make_branch("a", FACTORS_A, delta=0.0))
        run.fail_branch("a", "simulated data source missing")
        rows = run.ranking()
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["eligible"])
        self.assertEqual(run.plan_candidates(), [])

    def test_unknown_anomaly_type_rejected(self):
        run = SimulationRun(seed=7)
        run.add_branch(make_branch("a", FACTORS_A, delta=0.0))
        with self.assertRaises(ValueError):
            run.record_anomaly("a", "gremlins", "low", "n/a")


class TestHardPolicy(unittest.TestCase):
    def _run_with_candidates(self):
        run = SimulationRun(seed=7)
        run.add_branch(make_branch("a", FACTORS_A, delta=0.0))
        run.add_branch(make_branch("b", FACTORS_B, delta=0.0))
        run.complete_branch("a", {"note": "plan text only"})
        run.complete_branch("b", {"note": "plan text only"})
        return run

    def test_attach_execution_command_refused(self):
        run = self._run_with_candidates()
        candidate = run.plan_candidates()[0]
        with self.assertRaises(ExecutionRefusedError):
            attach_execution_command(candidate, "rm -rf /tmp/x")
        with self.assertRaises(ExecutionRefusedError):
            run.attach_execution_command("curl https://example.invalid/x")

    def test_refusal_logged_without_command_text(self):
        run = self._run_with_candidates()
        secret_command = "rm -rf /tmp/very-secret-path-12345"
        with self.assertRaises(ExecutionRefusedError):
            run.attach_execution_command(secret_command)
        self.assertEqual(len(run.refusals), 1)
        refusal = run.refusals[0]
        self.assertTrue(refusal["refused"])
        # The command text itself is never stored — only a hash prefix.
        self.assertNotIn("very-secret-path-12345", json.dumps(refusal))
        self.assertIn("attempt_sha256_prefix", refusal)

    def test_plan_candidates_only_no_execution_shaped_output(self):
        run = self._run_with_candidates()
        data = run.to_dict()
        # The engine's own output passes its own guard.
        self.assertTrue(assert_plan_candidate_only(data))
        self.assertEqual(
            [c["branch_id"] for c in data["plan_candidates"]],
            ["b", "a"])
        self.assertEqual(
            [c["type"] for c in data["plan_candidates"]],
            ["plan_candidate", "plan_candidate"])
        # No execution-shaped key anywhere in the result objects.
        forbidden = {"execution_command", "command", "shell_command",
                     "shell", "subprocess", "run_command", "exec",
                     "connector_call", "listing", "purchase", "transfer",
                     "send_message", "external_state_change", "execute"}
        def walk(obj):
            if isinstance(obj, dict):
                for key, value in obj.items():
                    self.assertNotIn(key, forbidden)
                    walk(value)
            elif isinstance(obj, (list, tuple)):
                for value in obj:
                    walk(value)
        walk(data)
        walk([c.to_dict() for c in run.plan_candidates()])

    def test_scanner_rejects_forbidden_key(self):
        with self.assertRaises(ExecutionRefusedError):
            assert_plan_candidate_only(
                {"branch_id": "a", "execution_command": "do it"})
        with self.assertRaises(ExecutionRefusedError):
            assert_plan_candidate_only({"command": "ls"})
        with self.assertRaises(ExecutionRefusedError):
            assert_plan_candidate_only({"nested": [{"shell": "bash"}]})

    def test_scanner_rejects_command_like_string(self):
        with self.assertRaises(ExecutionRefusedError):
            assert_plan_candidate_only({"note": "rm -rf /tmp/x"})
        with self.assertRaises(ExecutionRefusedError):
            assert_plan_candidate_only({"note": "curl https://x.invalid"})

    def test_plan_candidate_is_frozen(self):
        candidate = PlanCandidate(
            branch_id="a", score=69.0, confidence=67.0,
            confidence_band="medium", risk_level="low",
            recommendation="candidate plan",
            assumptions=("one",), scenario_summary={},
            rationale="ranked by RSE branch score")
        with self.assertRaises(Exception):
            candidate.score = 100.0  # frozen dataclass: no mutation
        with self.assertRaises(Exception):
            candidate.execution_command = "do it"  # no such field

    def test_no_execution_path_in_module_source(self):
        # Structural check: the engine module must contain no execution
        # primitive at all — no subprocess use, no shell call, no eval.
        # (The bare words appear in docstrings explaining the ban, so
        # the check is for actual usage forms, not mentions.)
        with open(ENGINE_PATH, "r", encoding="utf-8") as handle:
            source = handle.read()
        for token in ("import subprocess", "subprocess.", "os.system",
                      "os.popen", "Popen(", "eval(", "exec(", "import os",
                      "__import__", "commands.getoutput"):
            self.assertNotIn(token, source,
                             "execution primitive %r in engine source"
                             % token)


class TestBackends(unittest.TestCase):
    def test_classical_default(self):
        record = validate_backend("classical")
        self.assertEqual(record["backend"],
                         "deterministic_scenario_analysis")
        self.assertEqual(record["label"],
                         "quantum-inspired parallel simulation")
        self.assertEqual(record["status"],
                         "approved_for_local_prototyping")

    def test_classical_monte_carlo(self):
        record = validate_backend("classical", "monte_carlo")
        self.assertEqual(record["backend"], "monte_carlo")

    def test_unknown_classical_backend_rejected(self):
        with self.assertRaises(ValueError):
            validate_backend("classical", "teleportation")

    def test_quantum_inspired_experimental(self):
        record = validate_backend("quantum-inspired")
        self.assertEqual(record["status"], "experimental")
        self.assertEqual(record["label"],
                         "quantum_inspired_classical_computation")

    def test_actual_quantum_refused_in_v1(self):
        with self.assertRaises(ValueError):
            validate_backend("quantum")
        with self.assertRaises(ValueError):
            SimulationRun(seed=1, backend_kind="quantum")


if __name__ == "__main__":
    unittest.main()
