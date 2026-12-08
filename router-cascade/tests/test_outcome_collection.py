#!/usr/bin/env python3
"""Tests for the outcome-collection harness (W3).

Stdlib only. Run from the router-cascade/ directory::

    python3 -m unittest discover -s tests -v

Every test uses fresh temporary files: a cascade ledger and a
calibration DB. Nothing touches the real state, the live Supabase
project, or any weight/threshold. The harness must never move a
weight or a threshold, never apply a calibration, and never invent
an outcome — several tests assert exactly that.
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASCADE_DIR = HERE.parent
APEX_DIR = CASCADE_DIR.parent
sys.path.insert(0, str(CASCADE_DIR))
sys.path.insert(0, str(APEX_DIR / "xovei-router"))
sys.path.insert(0, str(APEX_DIR))

import xovei_scoring as xs  # noqa: E402
import outcome_collection as oc  # noqa: E402
from calibration import store as store_mod  # noqa: E402
from router_cascade import cascade, ledger, verifiers  # noqa: E402


def cand(name, cost=1.0, match=0.9, handler=None, **route_kw):
    route = dict(name=name, capability_match=match, performance=0.8,
                 risk=0.1, health=0.9, availability=0.9, track_record=0.7,
                 available=True, policy_allowed=True,
                 dependencies_ready=True)
    route.update(route_kw)
    return cascade.CascadeCandidate(
        name=name,
        route_candidate=xs.RouteCandidate(**route),
        handler=handler or (lambda task: {"answer": "ok",
                                          "confidence": 0.95}),
        cost=cost)


def conf_verifier(bar=0.7):
    return [verifiers.nonempty_verifier(),
            verifiers.schema_verifier(["answer", "confidence"]),
            verifiers.confidence_verifier(bar)]


def low(task):
    return {"answer": "weak", "confidence": 0.1}


def good(task):
    return {"answer": "checked", "confidence": 0.95}


class HarnessTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.ledger_path = os.path.join(self.tmp, "log.jsonl")
        self.ledger = ledger.Ledger(self.ledger_path)
        self.db = os.path.join(self.tmp, "calibration.db")
        store_mod.initialize(self.db)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _rows(self, table, order="created_at_ms"):
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM %s ORDER BY %s" % (table, order))]
        finally:
            conn.close()

    def _accepted_run(self, tag=""):
        """One cheap-rejected / strong-accepted run; returns
        (result, ranked). Two checked outcomes per run."""
        cands = [cand("cheap" + tag, cost=0.2, handler=low),
                 cand("strong" + tag, cost=1.0, handler=good)]
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     ledger=self.ledger)
        self.assertEqual(result["status"], "accepted")
        ranked, _dropped = cascade._rank_candidates(cands, "balanced")
        return result, ranked

    def _assert_weights_untouched(self):
        state = store_mod.get_state(self.db)
        self.assertEqual(state["balanced_weights"],
                         dict(store_mod.INITIAL_BALANCED_WEIGHTS))
        self.assertEqual(state["thresholds"],
                         dict(store_mod.INITIAL_THRESHOLDS))
        self.assertEqual(self._rows("calibrations"), [])
        self.assertEqual(self._rows("review_proposals"), [])


class TestGateStatus(HarnessTestBase):
    def test_fresh_db_is_zero_of_thirty_and_uncalibrated(self):
        status = oc.gate_status(self.db)
        self.assertEqual(status["calibration_status"], "UNCALIBRATED")
        self.assertFalse(status["calibrated"])
        self.assertFalse(status["gate_met"])
        self.assertEqual(status["checked_calibratable"], 0)
        self.assertEqual(status["checked_since_last_calibration"], 0)
        self.assertEqual(status["gate_minimum"], 30)
        self.assertEqual(status["remaining_to_gate"], 30)
        self.assertEqual(status["outcomes_recorded"], 0)
        self.assertEqual(status["outcomes_unchecked"], 0)
        self.assertEqual(status["live_weights"],
                         dict(store_mod.INITIAL_BALANCED_WEIGHTS))

    def test_gate_minimum_is_the_calibrators_not_a_restatement(self):
        from calibration import calibrator as calibrator_mod
        self.assertEqual(oc.MIN_CHECKED_OUTCOMES,
                         calibrator_mod.MIN_NEW_CHECKED)
        self.assertEqual(oc.MIN_CHECKED_OUTCOMES, 30)


class TestCollectRun(HarnessTestBase):
    def test_collect_run_records_and_checks(self):
        result, ranked = self._accepted_run()
        collected = oc.collect_run(self.db, result, ranked)
        self.assertEqual(len(collected["recorded"]["recorded"]), 2)
        self.assertEqual(collected["check"]["outcomes_checked"], 2)
        self.assertEqual(collected["check"]["correct"], 1)
        self.assertEqual(collected["check"]["wrong"], 1)

        gate = collected["gate"]
        self.assertEqual(gate["decisions"], 2)
        self.assertEqual(gate["outcomes_recorded"], 2)
        self.assertEqual(gate["outcomes_checked"], 2)
        self.assertEqual(gate["outcomes_unchecked"], 0)
        self.assertEqual(gate["checked_calibratable"], 2)
        self.assertEqual(gate["checked_since_last_calibration"], 2)
        self.assertEqual(gate["checked_by_verdict"],
                         {"correct": 1, "wrong": 1})
        self.assertEqual(gate["checked_by_source"],
                         {"routing_outcome": 2})
        self.assertEqual(gate["outcomes_by_value"],
                         {"success": 1, "failure": 1})
        self.assertFalse(gate["gate_met"])
        self.assertEqual(gate["remaining_to_gate"], 28)
        self.assertFalse(gate["calibrated"])
        self._assert_weights_untouched()

    def test_collect_run_is_idempotent(self):
        result, ranked = self._accepted_run()
        first = oc.collect_run(self.db, result, ranked)
        counts_first = (len(self._rows("decisions")),
                        len(self._rows("outcomes")),
                        len(self._rows("evidence")))
        second = oc.collect_run(self.db, result, ranked)
        counts_second = (len(self._rows("decisions")),
                         len(self._rows("outcomes")),
                         len(self._rows("evidence")))
        self.assertEqual(counts_first, (2, 2, 2))
        self.assertEqual(counts_second, counts_first)
        self.assertEqual(second["check"]["outcomes_checked"], 0)
        self.assertEqual(first["gate"]["checked_calibratable"],
                         second["gate"]["checked_calibratable"])

    def test_collect_run_refuses_authorization(self):
        result, ranked = self._accepted_run()
        bad = dict(result, authorization={"approval": "fake"})
        with self.assertRaises(ValueError):
            oc.collect_run(self.db, bad, ranked)
        self.assertEqual(self._rows("decisions"), [])
        self.assertEqual(self._rows("outcomes"), [])
        self.assertEqual(self._rows("evidence"), [])

    def test_no_outcome_never_counts_toward_the_gate(self):
        """Deadline before stage 0: the first candidate gets
        no_outcome, judged unknown — the gate must not move."""
        cands = [cand("cheap", cost=0.2, handler=low),
                 cand("strong", cost=1.0, handler=good)]
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     total_deadline_s=0.0,
                                     ledger=self.ledger)
        self.assertEqual(result["status"], "deadline_exceeded")
        ranked, _dropped = cascade._rank_candidates(cands, "balanced")
        collected = oc.collect_run(self.db, result, ranked)
        self.assertEqual(len(collected["recorded"]["recorded"]), 1)
        self.assertEqual(collected["recorded"]["recorded"][0]["outcome"],
                         "no_outcome")
        self.assertEqual(collected["gate"]["outcomes_recorded"], 1)
        self.assertEqual(collected["gate"]["checked_calibratable"], 0)
        self.assertEqual(collected["gate"]["checked_by_verdict"],
                         {"unknown": 1})
        self._assert_weights_untouched()

    def test_no_eligible_candidates_records_nothing(self):
        cands = [cand("gated", cost=0.2, handler=good,
                      dependencies_ready=False)]
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     ledger=self.ledger)
        ranked, _dropped = cascade._rank_candidates(cands, "balanced")
        collected = oc.collect_run(self.db, result, ranked)
        self.assertEqual(collected["recorded"]["recorded"], [])
        self.assertEqual(collected["gate"]["outcomes_recorded"], 0)
        self.assertEqual(collected["gate"]["checked_calibratable"], 0)


class TestCollectFromLedger(HarnessTestBase):
    def test_collect_from_ledger_replays_and_checks(self):
        for tag in ("a", "b", "c"):
            self._accepted_run(tag)
        collected = oc.collect_from_ledger(self.db, self.ledger_path)
        self.assertEqual(collected["replay"]["runs"], 3)
        self.assertEqual(collected["check"]["outcomes_checked"], 6)
        gate = collected["gate"]
        self.assertEqual(gate["outcomes_recorded"], 6)
        self.assertEqual(gate["checked_calibratable"], 6)
        self.assertEqual(gate["remaining_to_gate"], 24)
        self._assert_weights_untouched()

    def test_collect_from_ledger_twice_changes_nothing(self):
        self._accepted_run()
        first = oc.collect_from_ledger(self.db, self.ledger_path)
        counts_first = (len(self._rows("decisions")),
                        len(self._rows("outcomes")),
                        len(self._rows("evidence")))
        second = oc.collect_from_ledger(self.db, self.ledger_path)
        counts_second = (len(self._rows("decisions")),
                         len(self._rows("outcomes")),
                         len(self._rows("evidence")))
        self.assertEqual(counts_first, (2, 2, 2))
        self.assertEqual(counts_second, counts_first)
        self.assertEqual(second["check"]["outcomes_checked"], 0)
        self.assertEqual(first["gate"], second["gate"])

    def test_collect_from_ledger_refuses_authorized_run(self):
        self._accepted_run()
        tampered = ledger.Ledger(os.path.join(self.tmp, "tampered.jsonl"))
        for event in self.ledger.events():
            payload = dict(event["payload"])
            if event["event_type"] in ("cascade.completed",
                                       "cascade.failed"):
                payload["authorization"] = {"approval": "fake"}
            tampered.append(event["event_type"], event["subject_id"],
                            payload=payload,
                            idempotency_key=event["idempotency_key"])
        collected = oc.collect_from_ledger(self.db, tampered.path)
        self.assertEqual(len(collected["replay"]["refused"]), 1)
        self.assertEqual(self._rows("decisions"), [])
        self.assertEqual(self._rows("outcomes"), [])
        self.assertEqual(collected["gate"]["checked_calibratable"], 0)


class TestGateReached(HarnessTestBase):
    def test_thirty_checked_outcomes_meets_gate_but_not_calibrated(self):
        """15 accepted runs x 2 checked outcomes = 30. The gate is
        met; the harness still applies nothing and still reports the
        router UNCALIBRATED — only the calibrator can calibrate."""
        for i in range(15):
            result, ranked = self._accepted_run(str(i))
            oc.collect_run(self.db, result, ranked)
        gate = oc.gate_status(self.db)
        self.assertEqual(gate["checked_calibratable"], 30)
        self.assertEqual(gate["checked_since_last_calibration"], 30)
        self.assertTrue(gate["gate_met"])
        self.assertEqual(gate["remaining_to_gate"], 0)
        self.assertFalse(gate["calibrated"])
        self.assertEqual(gate["calibration_status"], "UNCALIBRATED")
        self.assertEqual(gate["checked_by_verdict"],
                         {"correct": 15, "wrong": 15})
        self._assert_weights_untouched()
        lines = oc.report(self.db)
        self.assertIn("Gate MET: 30 newly checked outcomes",
                      "\n".join(lines))
        self.assertIn("Router status: UNCALIBRATED", lines)

    def test_router_provenance_outcomes_are_judged_but_excluded(self):
        """A router-provenance outcome is recorded and judged, but
        D5 excludes it from weight calibration — so it must not move
        the gate count."""
        result, ranked = self._accepted_run()
        oc.collect_run(self.db, result, ranked)
        # One extra outcome with router provenance, recorded directly
        # through the store (the bridge never writes router provenance).
        decisions = self._rows("decisions")
        decision_id = decisions[0]["decision_id"]
        store_mod.record_outcome(
            self.db, decision_id, "success", detail={"manual": True},
            source="routing_outcome", actor_id="test",
            idempotency_key="test-router-prov-1", provenance="router")
        from calibration import checker as checker_mod
        checker_mod.check_new(self.db)
        gate = oc.gate_status(self.db)
        self.assertEqual(gate["outcomes_recorded"], 3)
        self.assertEqual(gate["outcomes_checked"], 3)
        # The gate still counts only the 2 checker-provenance verdicts.
        self.assertEqual(gate["checked_calibratable"], 2)
        self.assertEqual(gate["router_provenance_excluded"], 1)


class TestVerifyRuns(HarnessTestBase):
    def test_verify_runs_confirms_stored_runs(self):
        self._accepted_run("a")
        self._accepted_run("b")
        verified = oc.verify_runs(self.db, self.ledger_path)
        self.assertTrue(verified["ledger_chain"]["valid"])
        self.assertEqual(verified["replay"]["runs"], 2)
        self.assertEqual(len(verified["runs"]), 2)
        for run in verified["runs"]:
            self.assertTrue(run["verified"])
            self.assertEqual(len(run["checks"]), 2)
            for check in run["checks"]:
                self.assertTrue(check["decision_found"])
                self.assertTrue(check["outcome_found"])
                self.assertTrue(check["outcome_matches"])
        self.assertTrue(verified["store"]["hashes_ok"])
        self.assertEqual(verified["store"]["quick_check"], "ok")
        self.assertTrue(verified["verified"])
        # Verifying is idempotent: a second verify changes nothing.
        counts_first = (len(self._rows("decisions")),
                        len(self._rows("outcomes")),
                        len(self._rows("evidence")))
        oc.verify_runs(self.db, self.ledger_path)
        counts_second = (len(self._rows("decisions")),
                         len(self._rows("outcomes")),
                         len(self._rows("evidence")))
        self.assertEqual(counts_first, counts_second)

    def test_verify_runs_reports_refused_run_cleanly(self):
        self._accepted_run()
        tampered = ledger.Ledger(os.path.join(self.tmp, "tampered.jsonl"))
        for event in self.ledger.events():
            payload = dict(event["payload"])
            if event["event_type"] in ("cascade.completed",
                                       "cascade.failed"):
                payload["authorization"] = {"approval": "fake"}
            tampered.append(event["event_type"], event["subject_id"],
                            payload=payload,
                            idempotency_key=event["idempotency_key"])
        verified = oc.verify_runs(self.db, tampered.path)
        self.assertEqual(len(verified["replay"]["refused"]), 1)
        self.assertEqual(len(verified["runs"]), 1)
        self.assertEqual(verified["runs"][0]["status"], "refused")
        self.assertTrue(verified["runs"][0]["recorded_nothing"])
        self.assertTrue(verified["runs"][0]["verified"])
        self.assertTrue(verified["verified"])

    def test_verify_store_detects_no_tampering(self):
        self._accepted_run()
        oc.collect_from_ledger(self.db, self.ledger_path)
        check = oc.verify_store(self.db)
        self.assertTrue(check["hashes_ok"])
        self.assertEqual(check["mismatches"], [])
        self.assertEqual(check["quick_check"], "ok")


class TestCli(HarnessTestBase):
    def test_cli_status_reports_gate_as_json(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = oc.main(["status", "--db", self.db])
        self.assertEqual(rc, 0)
        status = json.loads(buf.getvalue())
        self.assertEqual(status["gate_minimum"], 30)
        self.assertEqual(status["remaining_to_gate"], 30)
        self.assertFalse(status["gate_met"])

    def test_cli_collect_then_verify(self):
        self._accepted_run()
        rc = oc.main(["collect", "--ledger", self.ledger_path,
                      "--db", self.db])
        self.assertEqual(rc, 0)
        gate = oc.gate_status(self.db)
        self.assertEqual(gate["checked_calibratable"], 2)
        rc = oc.main(["verify", "--ledger", self.ledger_path,
                      "--db", self.db])
        self.assertEqual(rc, 0)

    def test_cli_collect_refused_returns_nonzero(self):
        self._accepted_run()
        tampered = ledger.Ledger(os.path.join(self.tmp, "tampered.jsonl"))
        for event in self.ledger.events():
            payload = dict(event["payload"])
            if event["event_type"] in ("cascade.completed",
                                       "cascade.failed"):
                payload["authorization"] = {"approval": "fake"}
            tampered.append(event["event_type"], event["subject_id"],
                            payload=payload,
                            idempotency_key=event["idempotency_key"])
        rc = oc.main(["collect", "--ledger", tampered.path,
                      "--db", self.db])
        self.assertEqual(rc, 1)
        self.assertEqual(self._rows("decisions"), [])

    def test_cli_report_states_gate_plainly(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = oc.main(["report", "--db", self.db])
        self.assertEqual(rc, 0)
        text = buf.getvalue()
        self.assertIn("Router status: UNCALIBRATED", text)
        self.assertIn("Gate: 0 / 30 checked outcomes", text)
        self.assertIn("30 more checked outcome(s) needed", text)


if __name__ == "__main__":
    unittest.main()
