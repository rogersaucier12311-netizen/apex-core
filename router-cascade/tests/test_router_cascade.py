#!/usr/bin/env python3
"""Tests for router-cascade (piece A): cascade, BM25 bucketing, reliability.

Stdlib only. Run from the router-cascade/ directory::

    python3 -m unittest discover -s tests -v

Time is controlled via ``now_ms`` injection on the health calls and via
short real sleeps/timeouts on the cascade deadline tests — no test
sleeps longer than ~1 s.
"""

import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASCADE_DIR = HERE.parent
APEX_DIR = CASCADE_DIR.parent
sys.path.insert(0, str(CASCADE_DIR))
sys.path.insert(0, str(APEX_DIR / "xovei-router"))

import xovei_scoring as xs  # noqa: E402
from router_cascade import bucketing, cascade, health, ledger, verifiers  # noqa: E402


def cand(name, cost=1.0, match=0.9, handler=None):
    return cascade.CascadeCandidate(
        name=name,
        route_candidate=xs.RouteCandidate(
            name=name, capability_match=match, performance=0.8,
            risk=0.1, health=0.9, availability=0.9, track_record=0.7,
            available=True, policy_allowed=True, dependencies_ready=True),
        handler=handler or (lambda task: {"answer": "ok", "confidence": 0.95}),
        cost=cost)


def conf_verifier(bar=0.7):
    return [verifiers.nonempty_verifier(),
            verifiers.schema_verifier(["answer", "confidence"]),
            verifiers.confidence_verifier(bar)]


class CascadeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.ledger = ledger.Ledger(os.path.join(self.tmp, "log.jsonl"))
        self.health_db = os.path.join(self.tmp, "health.db")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_escalates_on_rejection_and_stops_at_max_depth(self):
        """All three rejected -> exactly 3 attempts, explicit failure."""
        def low(task):
            return {"answer": "weak", "confidence": 0.1}
        cands = [cand("c1", cost=0.1, handler=low),
                 cand("c2", cost=0.2, handler=low),
                 cand("c3", cost=0.3, handler=low),
                 cand("c4", cost=0.4, handler=low)]
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     max_depth=3, ledger=self.ledger)
        self.assertEqual(result["status"], "failed_explicit")
        self.assertEqual(len(result["attempts"]), 3)
        self.assertEqual([a["candidate"] for a in result["attempts"]],
                         ["c1", "c2", "c3"])  # c4 never tried (depth)
        self.assertIsNone(result["winning_stage"])
        self.assertIn("max depth 3", result["reason"])

    def test_rejected_then_accepted_attributes_to_right_stage(self):
        """Stage 0 rejected, stage 1 accepted -> outcome belongs to stage 1."""
        def low(task):
            return {"answer": "weak", "confidence": 0.1}
        def good(task):
            return {"answer": "checked", "confidence": 0.95}
        cands = [cand("cheap", cost=0.1, handler=low),
                 cand("strong", cost=0.9, handler=good)]
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     ledger=self.ledger)
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["winning_stage"], 1)
        self.assertEqual(result["winning_candidate"], "strong")
        self.assertEqual(result["result"]["answer"], "checked")
        self.assertEqual(len(result["attempts"]), 2)
        self.assertEqual(result["attempts"][0]["outcome"], "rejected")
        self.assertEqual(result["attempts"][1]["outcome"], "accepted")
        # Ledger attributes the same way, and the chain verifies.
        check = self.ledger.verify()
        self.assertTrue(check["valid"], check)
        types = [e["event_type"] for e in self.ledger.events()]
        self.assertEqual(types, ["cascade.started", "cascade.stage_rejected",
                                 "cascade.stage_accepted",
                                 "cascade.completed"])
        accepted = [e for e in self.ledger.events()
                    if e["event_type"] == "cascade.stage_accepted"][0]
        self.assertEqual(accepted["payload"]["stage"], 1)
        self.assertEqual(accepted["payload"]["candidate"], "strong")

    def test_cheapest_first_not_highest_score_first(self):
        """Ordering is cost asc, score desc — cheap+weak beats dear+strong."""
        calls = []

        def good(task):
            calls.append("good")
            return {"answer": "ok", "confidence": 0.95}
        # dear has the higher capability_match (0.95) but costs more.
        cands = [cand("dear", cost=1.0, match=0.95, handler=good),
                 cand("cheap", cost=0.1, match=0.5, handler=good)]
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     ledger=self.ledger)
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["winning_candidate"], "cheap")
        self.assertEqual(calls, ["good"])  # only one attempt needed

    def test_failover_exactly_once_then_explicit_failure(self):
        """Two call failures -> explicit failure; the 3rd candidate is
        never attempted."""
        calls = []

        def boom(task):
            calls.append("boom")
            raise RuntimeError("candidate down")

        def good(task):
            calls.append("good")
            return {"answer": "ok", "confidence": 0.95}
        cands = [cand("down1", cost=0.1, handler=boom),
                 cand("down2", cost=0.2, handler=boom),
                 cand("good", cost=0.3, handler=good)]
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     health_db=self.health_db,
                                     ledger=self.ledger)
        self.assertEqual(result["status"], "failed_explicit")
        self.assertEqual(len(result["attempts"]), 2)
        self.assertTrue(all(a["outcome"] == "call_failed"
                            for a in result["attempts"]))
        self.assertEqual(calls, ["boom", "boom"])  # good never called
        self.assertIn("failed twice", result["reason"])

    def test_deadline_stops_cascade(self):
        """A handler slower than the total deadline ends the run."""
        def slow(task):
            time.sleep(2.0)
            return {"answer": "late", "confidence": 0.95}
        cands = [cand("slow", cost=0.1, handler=slow),
                 cand("fast", cost=0.2,
                      handler=lambda t: {"answer": "ok", "confidence": 0.95})]
        started = time.monotonic()
        result = cascade.run_cascade(
            {}, cands, conf_verifier(), total_deadline_s=0.3,
            per_attempt_timeout_s=5.0, ledger=self.ledger)
        elapsed = time.monotonic() - started
        self.assertEqual(result["status"], "deadline_exceeded")
        self.assertEqual(len(result["attempts"]), 1)  # slow timed out once
        self.assertLess(elapsed, 1.5)  # bounded by the deadline, not the handler

    def test_no_eligible_candidates_fails_explicitly(self):
        """Every candidate gated -> explicit failure, zero attempts."""
        gated = cascade.CascadeCandidate(
            name="gated",
            route_candidate=xs.RouteCandidate(
                name="gated", capability_match=0.9, performance=0.8,
                risk=0.1, dependencies_ready=False),  # gate fails
            handler=lambda t: {"answer": "ok", "confidence": 0.95})
        result = cascade.run_cascade({}, [gated], conf_verifier(),
                                     ledger=self.ledger)
        self.assertEqual(result["status"], "failed_explicit")
        self.assertEqual(result["attempts"], [])
        self.assertIn("no_eligible_candidates", result["reason"])


class HealthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "health.db")
        self.now = 1_800_000_000_000  # fixed ms epoch for time control

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_circuit_opens_after_five_failures(self):
        for _ in range(4):
            health.record_failure(self.db, "sick", now_ms=self.now)
        healthy, _ = health.is_healthy(self.db, "sick", now_ms=self.now)
        self.assertTrue(healthy)  # 4 failures: still closed
        health.record_failure(self.db, "sick", now_ms=self.now)
        healthy, reason = health.is_healthy(self.db, "sick", now_ms=self.now)
        self.assertFalse(healthy)
        self.assertEqual(reason, "circuit open")
        row = health.get_health(self.db, "sick")
        self.assertEqual(row["consecutive_failures"], 5)
        self.assertEqual(row["circuit_state"], "open")

    def test_half_open_probe_after_cooldown_then_close_on_success(self):
        for _ in range(5):
            health.record_failure(self.db, "sick", now_ms=self.now)
        later = self.now + (health.OPEN_COOLDOWN_S + 1) * 1000
        healthy, reason = health.is_healthy(self.db, "sick", now_ms=later)
        self.assertTrue(healthy)
        self.assertEqual(reason, "half-open probe")
        health.record_success(self.db, "sick", now_ms=later)
        row = health.get_health(self.db, "sick")
        self.assertEqual(row["circuit_state"], "closed")
        self.assertEqual(row["consecutive_failures"], 0)

    def test_stale_with_failures_excluded_stale_clean_eligible(self):
        health.record_success(self.db, "flaky", now_ms=self.now)
        health.record_failure(self.db, "flaky", now_ms=self.now + 1000)
        health.record_success(self.db, "clean", now_ms=self.now)
        stale = self.now + (health.STALE_AFTER_S + 1) * 1000
        healthy, reason = health.is_healthy(self.db, "flaky", now_ms=stale)
        self.assertFalse(healthy)
        self.assertEqual(reason, "stale with failures")
        healthy, reason = health.is_healthy(self.db, "clean", now_ms=stale)
        self.assertTrue(healthy)
        self.assertEqual(reason, "stale (clean record)")

    def test_unknown_candidate_is_eligible(self):
        healthy, reason = health.is_healthy(self.db, "never-seen",
                                            now_ms=self.now)
        self.assertTrue(healthy)
        self.assertIn("never observed", reason)

    def test_reliability_filter_excludes_unhealthy_before_scoring(self):
        """The sick candidate (best score, cheapest) is filtered out
        BEFORE scoring, so the cascade never attempts it."""
        for _ in range(5):
            health.record_failure(self.db, "sick", now_ms=self.now)
        eligible, excluded = health.filter_healthy(
            self.db, ["sick", "ok"], now_ms=self.now)
        self.assertEqual([e["candidate"] for e in eligible], ["ok"])
        self.assertEqual(excluded[0]["candidate"], "sick")
        self.assertEqual(excluded[0]["reason"], "circuit open")
        calls = []
        cands = [cand("sick", cost=0.1, match=0.99,
                      handler=lambda t: calls.append("sick")),
                 cand("ok", cost=0.5, match=0.5,
                      handler=lambda t: {"answer": "ok", "confidence": 0.95})]
        log = ledger.Ledger(os.path.join(self.tmp, "log.jsonl"))
        result = cascade.run_cascade({}, cands, conf_verifier(),
                                     health_db=self.db, ledger=log)
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["winning_candidate"], "ok")
        self.assertEqual(calls, [])  # sick never attempted
        started = [e for e in log.events()
                   if e["event_type"] == "cascade.started"][0]
        self.assertEqual(started["payload"]["excluded"][0]["candidate"],
                         "sick")


class BucketingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "buckets.db")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_bm25_picks_right_bucket_on_seeded_exemplars(self):
        inserted, skipped = bucketing.seed_exemplars(self.db)
        self.assertEqual(inserted, 170)  # 17 buckets x 10 phrases
        self.assertEqual(skipped, 0)
        record = bucketing.route_atom("ingest and normalize files", self.db)
        self.assertEqual(record["bucket"], "INTAKE_REFINERY")
        self.assertEqual(record["bucketing_path"], "bm25")
        # 2 keyword hits (ingest, normalize) + best BM25 -> combined
        # 0.9 -> bucket score 0.64, one keyword short of the 0.65
        # ROUTE threshold: the right bucket, held at REVIEW.
        self.assertEqual(record["decision"], "REVIEW")
        record = bucketing.route_atom(
            "architecture specification document", self.db)
        self.assertEqual(record["bucket"], "DOCS")
        self.assertEqual(record["bucketing_path"], "bm25")
        self.assertEqual(record["decision"], "REVIEW")  # 2 keyword hits
        # 3 keyword hits (sqlite, database, schema) -> combined 1.0 ->
        # 0.675 ROUTE_PROPOSAL.
        record = bucketing.route_atom("sqlite database schema design", self.db)
        self.assertEqual(record["bucket"], "DATABASE")
        self.assertEqual(record["bucketing_path"], "bm25")
        self.assertEqual(record["decision"], "ROUTE_PROPOSAL")

    def test_bm25_paraphrase_without_keyword_hit(self):
        """No exact bucket keyword, but a stemmed exemplar term matches:
        BM25 fires, right bucket, held at REVIEW (semantic-only)."""
        bucketing.seed_exemplars(self.db)
        record = bucketing.route_atom(
            "rows in the store and how they link together", self.db)
        self.assertEqual(record["bucket"], "DATABASE")
        self.assertEqual(record["bucketing_path"], "bm25")
        self.assertEqual(record["decision"], "REVIEW")
        top = record["ranking"][0]
        self.assertEqual(top["keyword_hit"], 0.0)
        self.assertGreater(top["bm25_norm"], 0.0)

    def test_keyword_fallback_when_bm25_has_no_match(self):
        """Store seeded with DOCS exemplars only: a DATABASE-keyword
        query has no BM25 match, yet the keyword path still routes."""
        bucketing.seed_exemplars(
            self.db, exemplars={"DOCS": bucketing.SEED_EXEMPLARS["DOCS"]})
        record = bucketing.route_atom("sqlite database schema", self.db)
        self.assertEqual(record["bucket"], "DATABASE")
        self.assertEqual(record["bucketing_path"], "keyword")
        self.assertEqual(record["decision"], "ROUTE_PROPOSAL")

    def test_fallback_when_nothing_matches(self):
        bucketing.seed_exemplars(self.db)
        record = bucketing.route_atom("zebra xylophone quantum banana",
                                      self.db)
        self.assertEqual(record["bucket"], "UNCLASSIFIED_BUT_INDEXED")
        self.assertEqual(record["bucketing_path"], "fallback")
        self.assertEqual(record["decision"], "ABSTAIN")

    def test_seed_is_idempotent(self):
        first = bucketing.seed_exemplars(self.db)
        second = bucketing.seed_exemplars(self.db)
        self.assertEqual(first, (170, 0))
        self.assertEqual(second, (0, 170))
        counts = bucketing.exemplar_counts(self.db)
        self.assertEqual(len(counts), 17)
        self.assertTrue(all(n == 10 for n in counts.values()))


class VerifierTests(unittest.TestCase):
    def test_schema_verifier(self):
        check = verifiers.schema_verifier(["a", "b"])
        self.assertTrue(check({"a": 1, "b": 2})[0])
        accepted, reason = check({"a": 1})
        self.assertFalse(accepted)
        self.assertIn("missing key 'b'", reason)
        accepted, _ = check("not a dict")
        self.assertFalse(accepted)

    def test_confidence_verifier(self):
        check = verifiers.confidence_verifier(0.7)
        self.assertTrue(check({"confidence": 0.7})[0])
        self.assertFalse(check({"confidence": 0.69})[0])
        self.assertFalse(check({})[0])
        self.assertFalse(check({"confidence": "high"})[0])

    def test_forbidden_pattern_and_combination(self):
        check = verifiers.all_of(
            verifiers.nonempty_verifier(),
            verifiers.forbidden_pattern_verifier([r"password\s*="]))
        self.assertTrue(check({"answer": "ok"})[0])
        self.assertFalse(check({"answer": "password= hunter2"})[0])
        self.assertFalse(check({})[0])

    def test_broken_verifier_rejects_not_passes(self):
        def boom(result):
            raise RuntimeError("broken check")
        accepted, reason = verifiers.verify_all([boom], {"a": 1})
        self.assertFalse(accepted)
        self.assertIn("raised RuntimeError", reason)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "log.jsonl")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_chain_verifies_and_tamper_fails(self):
        log = ledger.Ledger(self.path)
        log.append("test.one", "s1", payload={"n": 1})
        log.append("test.two", "s1", payload={"n": 2})
        check = log.verify()
        self.assertTrue(check["valid"], check)
        self.assertEqual(check["events"], 2)
        # Tamper with the first line's payload: chain must fail.
        # (canonical JSON has no spaces: {"n":1}, not {"n": 1}.)
        with open(self.path, encoding="utf-8") as fh:
            lines = fh.readlines()
        tampered = lines[0].replace('{"n":1}', '{"n":99}')
        self.assertNotEqual(tampered, lines[0])  # the edit must land
        lines[0] = tampered
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.writelines(lines)
        check = ledger.Ledger(self.path).verify()
        self.assertFalse(check["valid"])

    def test_idempotent_replay(self):
        log = ledger.Ledger(self.path)
        first = log.append("test.one", "s1", payload={"n": 1},
                           idempotency_key="k1")
        second = log.append("test.one", "s1", payload={"n": 1},
                            idempotency_key="k1")
        self.assertTrue(second["replayed"])
        self.assertEqual(first["event_id"], second["event_id"])
        self.assertEqual(len(log.events()), 1)


if __name__ == "__main__":
    unittest.main()
