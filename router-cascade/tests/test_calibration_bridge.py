#!/usr/bin/env python3
"""Tests for the router-cascade -> calibration bridge (W2).

Stdlib only. Run from the router-cascade/ directory::

    python3 -m unittest discover -s tests -v

Every test uses fresh temporary files: a cascade ledger and a
calibration DB. Nothing touches the real state, the live Supabase
project, or any weight/threshold.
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
from calibration import checker as checker_mod  # noqa: E402
from calibration import store as store_mod  # noqa: E402
from router_cascade import calibration_bridge as bridge_mod  # noqa: E402
from router_cascade import cascade, ledger, verifiers  # noqa: E402
from router_cascade import cli as cli_mod  # noqa: E402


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


def boom(task):
    raise RuntimeError("handler exploded")


class BridgeTestBase(unittest.TestCase):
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

    def _outcome_for(self, candidate_name):
        decisions = {r["candidate_or_bucket"]: r
                     for r in self._rows("decisions")}
        row = decisions[candidate_name]
        outs = [o for o in self._rows("outcomes")
                if o["decision_id"] == row["decision_id"]]
        assert len(outs) == 1, outs
        return row, outs[0]

    def _ranked(self, candidates, profile="balanced"):
        ranked, _dropped = cascade._rank_candidates(candidates, profile)
        return ranked


class TestAcceptedRun(BridgeTestBase):
    def test_accepted_records_decision_and_outcome_judged_correct(self):
        """Cheap rejected, strong accepted: winner success, loser failure,
        and the real checker judges the winner correct."""
        cands = [cand("cheap", cost=0.2, handler=low),
                 cand("strong", cost=1.0, handler=good)]
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     ledger=self.ledger)
        self.assertEqual(result["status"], "accepted")
        summary = bridge_mod.record_cascade_result(
            self.db, result, self._ranked(cands))
        self.assertEqual(summary["status"], "accepted")
        self.assertEqual(len(summary["recorded"]), 2)

        decisions = self._rows("decisions")
        self.assertEqual(len(decisions), 2)
        # The recorded decision is the real scorer output, re-scored.
        for row in decisions:
            name = row["candidate_or_bucket"]
            expected = xs.score(
                next(c for c in cands if c.name == name).route_candidate,
                "balanced")
            self.assertEqual(row["score"], expected["score"])
            self.assertEqual(row["decision"], expected["decision"])
            self.assertEqual(row["decision"], "ROUTE_PROPOSAL")
            self.assertEqual(row["kind"], "candidate")
            raw = json.loads(row["raw_json"])
            self.assertIsNone(raw["authorization"])

        winner_row, winner_out = self._outcome_for("strong")
        self.assertEqual(winner_out["outcome"], "success")
        self.assertEqual(winner_out["source"], "routing_outcome")
        self.assertEqual(winner_out["provenance"], "checker")
        detail = json.loads(winner_out["detail_json"])
        self.assertEqual(detail["winning_candidate"], "strong")
        self.assertEqual(detail["winning_stage"], 1)
        self.assertEqual(detail["attempts"], 2)
        self.assertIn("elapsed_ms", detail)
        self.assertFalse(detail["replayed_from_ledger"])

        loser_row, loser_out = self._outcome_for("cheap")
        self.assertEqual(loser_out["outcome"], "failure")
        loser_detail = json.loads(loser_out["detail_json"])
        self.assertIn("verifier_rejection", loser_detail)
        self.assertIn("confidence", loser_detail["verifier_rejection"])

        # The real checker judges the pair: winner correct, loser wrong.
        checker_mod.check_new(self.db)
        evidence = {r["subject_id"]: r for r in self._rows("evidence")}
        self.assertEqual(
            evidence[winner_row["decision_id"]]["verdict"], "correct")
        self.assertEqual(
            evidence[loser_row["decision_id"]]["verdict"], "wrong")

    def test_call_failed_attempt_records_failure(self):
        """Handler explosion is real evidence against that candidate."""
        cands = [cand("boom", cost=0.2, handler=boom),
                 cand("strong", cost=1.0, handler=good)]
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     ledger=self.ledger)
        self.assertEqual(result["status"], "accepted")
        bridge_mod.record_cascade_result(
            self.db, result, self._ranked(cands))
        _row, out = self._outcome_for("boom")
        self.assertEqual(out["outcome"], "failure")
        detail = json.loads(out["detail_json"])
        self.assertIn("handler_failure", detail)
        self.assertIn("handler exploded", detail["handler_failure"])
        _row, out = self._outcome_for("strong")
        self.assertEqual(out["outcome"], "success")


class TestFailedRuns(BridgeTestBase):
    def test_all_rejected_records_failure_for_each_attempt(self):
        cands = [cand("c1", cost=0.1, handler=low),
                 cand("c2", cost=0.2, handler=low),
                 cand("c3", cost=0.3, handler=low),
                 cand("c4", cost=0.4, handler=low)]
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     max_depth=3, ledger=self.ledger)
        self.assertEqual(result["status"], "failed_explicit")
        summary = bridge_mod.record_cascade_result(
            self.db, result, self._ranked(cands))
        # c1-c3 attempted and rejected -> failure each; c4 never
        # attempted -> skipped, never labelled a failure.
        self.assertEqual(
            sorted(r["candidate"] for r in summary["recorded"]),
            ["c1", "c2", "c3"])
        self.assertTrue(all(r["outcome"] == "failure"
                            for r in summary["recorded"]))
        self.assertEqual(
            [s["candidate"] for s in summary["skipped"]], ["c4"])
        for name in ("c1", "c2", "c3"):
            _row, out = self._outcome_for(name)
            detail = json.loads(out["detail_json"])
            self.assertIn("verifier_rejection", detail)

    def test_no_attempt_run_records_no_outcome(self):
        """Deadline hit before stage 0: no candidate ran, so no failure
        is invented — the would-be-first candidate gets no_outcome."""
        cands = [cand("cheap", cost=0.2, handler=low),
                 cand("strong", cost=1.0, handler=good)]
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     total_deadline_s=0.0,
                                     ledger=self.ledger)
        self.assertEqual(result["status"], "deadline_exceeded")
        self.assertEqual(result["attempts"], [])
        summary = bridge_mod.record_cascade_result(
            self.db, result, self._ranked(cands))
        self.assertEqual(len(summary["recorded"]), 1)
        self.assertEqual(summary["recorded"][0]["outcome"], "no_outcome")
        self.assertEqual(summary["recorded"][0]["candidate"], "cheap")
        _row, out = self._outcome_for("cheap")
        self.assertEqual(out["outcome"], "no_outcome")
        # The real checker leaves a no_outcome unjudged, never wrong.
        verdict, _reason = checker_mod.judge_candidate(
            "ROUTE_PROPOSAL", "no_outcome")
        self.assertEqual(verdict, "unknown")

    def test_no_eligible_candidates_records_nothing(self):
        """All candidates gated: there is no candidate decision to
        record an outcome against, so nothing is recorded."""
        cands = [cand("gated", cost=0.2, handler=good,
                      dependencies_ready=False)]
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     ledger=self.ledger)
        self.assertEqual(result["status"], "failed_explicit")
        self.assertIn("no_eligible_candidates", result["reason"])
        summary = bridge_mod.record_cascade_result(
            self.db, result, self._ranked(cands))
        self.assertEqual(summary["recorded"], [])
        self.assertIn("note", summary)
        self.assertEqual(self._rows("decisions"), [])
        self.assertEqual(self._rows("outcomes"), [])


class TestIdempotencyAndRefusal(BridgeTestBase):
    def test_record_twice_changes_nothing(self):
        cands = [cand("cheap", cost=0.2, handler=low),
                 cand("strong", cost=1.0, handler=good)]
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     ledger=self.ledger)
        ranked = self._ranked(cands)
        first = bridge_mod.record_cascade_result(self.db, result, ranked)
        counts_first = (len(self._rows("decisions")),
                        len(self._rows("outcomes")))
        second = bridge_mod.record_cascade_result(self.db, result, ranked)
        counts_second = (len(self._rows("decisions")),
                         len(self._rows("outcomes")))
        self.assertEqual(counts_first, (2, 2))
        self.assertEqual(counts_second, counts_first)
        self.assertEqual(first["recorded"], second["recorded"])

    def test_replay_ledger_twice_changes_nothing(self):
        cands = [cand("cheap", cost=0.2, handler=low),
                 cand("strong", cost=1.0, handler=good)]
        cascade.run_cascade({}, cands, conf_verifier(), ledger=self.ledger)
        first = bridge_mod.replay_ledger_file(self.db, self.ledger_path)
        counts_first = (len(self._rows("decisions")),
                        len(self._rows("outcomes")))
        self.assertEqual(first["runs"], 1)
        self.assertEqual(len(first["recorded"]), 1)
        second = bridge_mod.replay_ledger_file(self.db, self.ledger_path)
        counts_second = (len(self._rows("decisions")),
                         len(self._rows("outcomes")))
        self.assertEqual(counts_second, counts_first)
        self.assertEqual(second["refused"], [])
        # Replayed decisions are marked as replays in the detail.
        _row, out = self._outcome_for("strong")
        self.assertTrue(json.loads(out["detail_json"])
                        ["replayed_from_ledger"])

    def test_authorization_carrying_result_refused(self):
        cands = [cand("strong", cost=1.0, handler=good)]
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     ledger=self.ledger)
        bad = dict(result, authorization={"approval": "fake"})
        with self.assertRaises(ValueError):
            bridge_mod.record_cascade_result(
                self.db, bad, self._ranked(cands))
        self.assertEqual(self._rows("decisions"), [])
        self.assertEqual(self._rows("outcomes"), [])

    def test_bridge_never_writes_cascade_ledger(self):
        """The bridge writes only to the calibration DB; the cascade
        ledger file is byte-identical afterwards, chain still valid."""
        cands = [cand("cheap", cost=0.2, handler=low),
                 cand("strong", cost=1.0, handler=good)]
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     ledger=self.ledger)
        with open(self.ledger_path, "rb") as fh:
            before = fh.read()
        self.assertTrue(self.ledger.verify()["valid"])
        bridge_mod.record_cascade_result(
            self.db, result, self._ranked(cands))
        bridge_mod.replay_ledger_file(self.db, self.ledger_path)
        with open(self.ledger_path, "rb") as fh:
            after = fh.read()
        self.assertEqual(after, before)
        self.assertTrue(self.ledger.verify()["valid"])


class TestCliRecord(BridgeTestBase):
    def test_cli_record_replays_ledger_idempotently(self):
        cands = [cand("cheap", cost=0.2, handler=low),
                 cand("strong", cost=1.0, handler=good)]
        cascade.run_cascade({}, cands, conf_verifier(), ledger=self.ledger)
        rc = cli_mod.main(["record", "--ledger", self.ledger_path,
                           "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertEqual(len(self._rows("decisions")), 2)
        self.assertEqual(len(self._rows("outcomes")), 2)
        counts = (len(self._rows("decisions")),
                  len(self._rows("outcomes")))
        rc = cli_mod.main(["record", "--ledger", self.ledger_path,
                           "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertEqual((len(self._rows("decisions")),
                          len(self._rows("outcomes"))), counts)

    def test_cli_record_refuses_authorized_run(self):
        """A terminal event carrying an authorization is refused and
        the CLI exits non-zero; nothing is recorded for that run."""
        cands = [cand("strong", cost=1.0, handler=good)]
        cascade.run_cascade({}, cands, conf_verifier(), ledger=self.ledger)
        # Tamper the terminal payload to carry an authorization: build
        # a second ledger file with the authorization injected. (The
        # chain is rebuilt by appending fresh events, so it stays
        # valid — this simulates a future ledger that recorded one.)
        tampered = ledger.Ledger(os.path.join(self.tmp, "tampered.jsonl"))
        for event in self.ledger.events():
            payload = dict(event["payload"])
            if event["event_type"] in ("cascade.completed",
                                       "cascade.failed"):
                payload["authorization"] = {"approval": "fake"}
            tampered.append(event["event_type"], event["subject_id"],
                            payload=payload,
                            idempotency_key=event["idempotency_key"])
        rc = cli_mod.main(["record", "--ledger", tampered.path,
                           "--db", self.db])
        self.assertEqual(rc, 1)
        self.assertEqual(self._rows("decisions"), [])
        self.assertEqual(self._rows("outcomes"), [])


if __name__ == "__main__":
    unittest.main()
