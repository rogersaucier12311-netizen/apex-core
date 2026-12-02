"""Tests for resilience/ (G2). Run from the apex-core repo root:

    python3 -m unittest resilience.tests.test_resilience -v
"""

import random
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from resilience import resilience as R
from resilience.store import SqliteBreakerStore, log_event, list_events


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def collect_events():
    events = []
    return events, events.append


class BackoffTests(unittest.TestCase):
    def test_bounds_hold_for_every_attempt(self):
        rng = random.Random(7)
        for attempt in range(8):
            bound = min(R.DEFAULT_BACKOFF_CAP_S,
                        R.DEFAULT_BACKOFF_BASE_S * (2 ** attempt))
            for _ in range(200):
                d = R.backoff_delay(attempt, rng=rng)
                self.assertGreaterEqual(d, 0.0)
                self.assertLessEqual(d, bound)

    def test_bound_grows_exponentially_then_caps(self):
        rng = random.Random(7)
        # attempt 0 bound is 1 s; attempt 5 bound is 30 s (capped).
        self.assertLessEqual(
            max(R.backoff_delay(0, rng=rng) for _ in range(500)), 1.0)
        draws = [R.backoff_delay(5, rng=rng) for _ in range(500)]
        self.assertLessEqual(max(draws), 30.0)
        self.assertGreater(max(draws), 1.0)  # bound really grew
        self.assertGreater(
            max(R.backoff_delay(10, rng=rng) for _ in range(500)), 29.0)

    def test_negative_attempt_rejected(self):
        with self.assertRaises(ValueError):
            R.backoff_delay(-1)


class TokenBucketTests(unittest.TestCase):
    def test_exhausts_then_refuses(self):
        clock = FakeClock()
        bucket = R.TokenBucket(capacity=2, refill_per_s=0.0, clock=clock)
        self.assertTrue(bucket.try_consume())
        self.assertTrue(bucket.try_consume())
        self.assertFalse(bucket.try_consume())
        self.assertEqual(bucket.tokens, 0.0)

    def test_refill_over_time(self):
        clock = FakeClock()
        bucket = R.TokenBucket(capacity=2, refill_per_s=1.0, clock=clock)
        bucket.try_consume()
        bucket.try_consume()
        self.assertFalse(bucket.try_consume())
        clock.advance(1.5)
        self.assertTrue(bucket.try_consume())
        self.assertFalse(bucket.try_consume())

    def test_success_refunds_up_to_capacity(self):
        clock = FakeClock()
        bucket = R.TokenBucket(capacity=2, refill_per_s=0.0, clock=clock)
        bucket.try_consume()
        bucket.refund()
        self.assertEqual(bucket.tokens, 2.0)
        bucket.refund()  # never exceeds capacity
        self.assertEqual(bucket.tokens, 2.0)


class CircuitBreakerTests(unittest.TestCase):
    def test_opens_after_n_failures(self):
        clock = FakeClock()
        breaker = R.CircuitBreaker("cand", failure_threshold=3,
                                   probe_interval_s=60.0, clock=clock)
        for _ in range(2):
            breaker.record_failure()
            self.assertEqual(breaker.state, R.CLOSED)
        breaker.record_failure()
        self.assertEqual(breaker.state, R.OPEN)
        self.assertFalse(breaker.allow())

    def test_half_opens_after_probe_interval(self):
        clock = FakeClock()
        breaker = R.CircuitBreaker("cand", failure_threshold=2,
                                   probe_interval_s=60.0, clock=clock)
        breaker.record_failure()
        breaker.record_failure()
        self.assertEqual(breaker.state, R.OPEN)
        clock.advance(59.0)
        self.assertFalse(breaker.allow())  # not yet
        clock.advance(2.0)
        self.assertTrue(breaker.allow())   # half-open probe
        self.assertFalse(breaker.allow())  # only one probe at a time
        self.assertEqual(breaker.state, R.HALF_OPEN)

    def test_closes_on_probe_success(self):
        clock = FakeClock()
        breaker = R.CircuitBreaker("cand", failure_threshold=1,
                                   probe_interval_s=10.0, clock=clock)
        breaker.record_failure()
        clock.advance(11.0)
        self.assertTrue(breaker.allow())
        breaker.record_success()
        self.assertEqual(breaker.state, R.CLOSED)
        self.assertEqual(breaker.consecutive_failures, 0)
        self.assertTrue(breaker.allow())

    def test_reopens_on_probe_failure(self):
        clock = FakeClock()
        breaker = R.CircuitBreaker("cand", failure_threshold=1,
                                   probe_interval_s=10.0, clock=clock)
        breaker.record_failure()
        clock.advance(11.0)
        self.assertTrue(breaker.allow())
        breaker.record_failure()
        self.assertEqual(breaker.state, R.OPEN)
        self.assertFalse(breaker.allow())
        clock.advance(11.0)
        self.assertTrue(breaker.allow())  # probe again after interval

    def test_success_resets_failure_count(self):
        breaker = R.CircuitBreaker("cand", failure_threshold=3)
        breaker.record_failure()
        breaker.record_failure()
        breaker.record_success()
        self.assertEqual(breaker.consecutive_failures, 0)
        self.assertEqual(breaker.state, R.CLOSED)


class BulkheadTests(unittest.TestCase):
    def test_caps_concurrent_work(self):
        bulkhead = R.Bulkhead("pool", size=2)
        active = {"n": 0, "max": 0}
        lock = threading.Lock()
        started = threading.Barrier(4)

        def work():
            started.wait(timeout=5)
            with bulkhead:
                with lock:
                    active["n"] += 1
                    active["max"] = max(active["max"], active["n"])
                time.sleep(0.15)
                with lock:
                    active["n"] -= 1
            return "ok"

        threads = [threading.Thread(target=work) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        self.assertEqual(active["max"], 2)

    def test_acquire_timeout_returns_false(self):
        bulkhead = R.Bulkhead("pool", size=1)
        self.assertTrue(bulkhead.acquire(timeout_s=0))
        self.assertFalse(bulkhead.acquire(timeout_s=0.05))
        bulkhead.release()


class RunnerTests(unittest.TestCase):
    def test_timeout_fires_per_attempt(self):
        events, emit = collect_events()
        op = R.Operation("slow", lambda: time.sleep(5), idempotent=True)
        start = time.monotonic()
        res = R.run_candidate(
            op, emit=emit, per_attempt_timeout_s=0.05,
            overall_deadline_s=5.0, max_attempts=1)
        elapsed = time.monotonic() - start
        self.assertEqual(res["status"], "timeout")
        self.assertEqual(res["attempts"], 1)
        self.assertEqual(res["terminal_outcome"], "hard_error")
        self.assertLess(elapsed, 2.0)  # did not wait 5 s for the call
        kinds = [e["event"] for e in events]
        self.assertIn("attempt_start", kinds)
        self.assertIn("attempt_timeout", kinds)

    def test_overall_deadline_caps_the_whole_run(self):
        op = R.Operation("slow", lambda: time.sleep(0.3),
                         idempotent=True)
        start = time.monotonic()
        res = R.run_candidate(
            op, per_attempt_timeout_s=0.2, overall_deadline_s=0.35,
            max_attempts=5, backoff_base_s=0.01, backoff_cap_s=0.05)
        elapsed = time.monotonic() - start
        self.assertIn(res["status"], ("timeout", "deadline_exceeded"))
        self.assertLessEqual(res["attempts"], 2)
        self.assertLess(elapsed, 1.0)
        self.assertEqual(res["terminal_outcome"] in
                         ("hard_error", "budget_exhausted"), True)

    def test_non_idempotent_never_retried(self):
        # PROOF: the callable counts its own invocations; a failing
        # non-idempotent operation must be invoked exactly once even
        # with attempts and budget available.
        calls = {"n": 0}
        events, emit = collect_events()

        def flaky():
            calls["n"] += 1
            raise RuntimeError("boom")

        op = R.Operation("send", flaky, idempotent=False)
        res = R.run_candidate(
            op, emit=emit, max_attempts=5,
            bucket=R.TokenBucket(capacity=10, refill_per_s=0.0))
        self.assertEqual(calls["n"], 1)
        self.assertEqual(res["attempts"], 1)
        self.assertEqual(res["status"], "failed")
        kinds = [e["event"] for e in events]
        self.assertIn("retry_refused_non_idempotent", kinds)
        self.assertNotIn("retry_scheduled", kinds)

    def test_idempotent_retries_then_succeeds(self):
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise RuntimeError("boom")
            return "done"

        op = R.Operation("read", flaky, idempotent=True)
        res = R.run_candidate(
            op, max_attempts=5, backoff_base_s=0.01, backoff_cap_s=0.02,
            sleep=lambda s: None)
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["result"], "done")
        self.assertEqual(calls["n"], 3)

    def test_retry_budget_exhausts(self):
        events, emit = collect_events()

        def always_fail():
            raise RuntimeError("boom")

        op = R.Operation("read", always_fail, idempotent=True)
        bucket = R.TokenBucket(capacity=1, refill_per_s=0.0)
        res = R.run_candidate(
            op, emit=emit, max_attempts=5, bucket=bucket,
            backoff_base_s=0.01, backoff_cap_s=0.02,
            sleep=lambda s: None)
        # 1 initial attempt + 1 retry (1 token), then budget refuses.
        self.assertEqual(res["attempts"], 2)
        kinds = [e["event"] for e in events]
        self.assertIn("retry_budget_exhausted", kinds)

    def test_breaker_open_refuses_without_attempt(self):
        events, emit = collect_events()
        clock = FakeClock()
        breaker = R.CircuitBreaker("cand", failure_threshold=1,
                                   probe_interval_s=60.0, clock=clock)
        breaker.record_failure()
        calls = {"n": 0}
        op = R.Operation("x", lambda: calls.__setitem__("n", 1),
                         idempotent=True, candidate="cand")
        res = R.run_candidate(op, emit=emit, breaker=breaker)
        self.assertEqual(res["status"], "breaker_open")
        self.assertEqual(res["terminal_outcome"], "gave_up")
        self.assertEqual(calls["n"], 0)
        self.assertEqual(res["attempts"], 0)

    def test_breaker_opens_mid_run_after_failures(self):
        clock = FakeClock()
        breaker = R.CircuitBreaker("cand", failure_threshold=2,
                                   probe_interval_s=60.0, clock=clock)

        def always_fail():
            raise RuntimeError("boom")

        op = R.Operation("x", always_fail, idempotent=True,
                         candidate="cand")
        R.run_candidate(op, breaker=breaker, max_attempts=2,
                        backoff_base_s=0.01, backoff_cap_s=0.02,
                        sleep=lambda s: None)
        self.assertEqual(breaker.state, R.OPEN)

    def test_bulkhead_rejected_when_full(self):
        bulkhead = R.Bulkhead("pool", size=1)
        bulkhead.acquire()  # hold the only slot
        op = R.Operation("x", lambda: "ok", idempotent=True)
        res = R.run_candidate(op, bulkhead=bulkhead,
                              overall_deadline_s=0.1)
        self.assertEqual(res["status"], "bulkhead_rejected")
        self.assertEqual(res["terminal_outcome"], "budget_exhausted")
        bulkhead.release()

    def test_success_refunds_retry_token(self):
        bucket = R.TokenBucket(capacity=1, refill_per_s=0.0)
        bucket.try_consume()
        self.assertEqual(bucket.tokens, 0.0)
        op = R.Operation("x", lambda: "ok", idempotent=True)
        res = R.run_candidate(op, bucket=bucket)
        self.assertEqual(res["status"], "success")
        self.assertEqual(bucket.tokens, 1.0)

    def test_events_have_required_fields(self):
        events, emit = collect_events()
        op = R.Operation("x", lambda: "ok", idempotent=True)
        R.run_candidate(op, emit=emit)
        self.assertGreater(len(events), 0)
        for e in events:
            for key in ("timestamp", "component", "level", "event",
                        "fields"):
                self.assertIn(key, e)
            self.assertEqual(e["component"], "resilience")
            self.assertIsInstance(e["fields"], dict)

    def test_idempotency_must_be_declared(self):
        with self.assertRaises(ValueError):
            R.Operation("x", lambda: None, idempotent=None)


class StoreTests(unittest.TestCase):
    def test_breaker_state_round_trips(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "res.db")
            store = SqliteBreakerStore(db)
            store.save("cand", {"state": "open",
                                "consecutive_failures": 5,
                                "opened_at": 1234.0})
            loaded = SqliteBreakerStore(db).load("cand")
            self.assertEqual(loaded["state"], "open")
            self.assertEqual(loaded["consecutive_failures"], 5)
            self.assertIsNone(SqliteBreakerStore(db).load("nobody"))

    def test_event_mirror_round_trips(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "res.db")
            event = R._event("info", "attempt_succeeded",
                             {"candidate": "c", "operation": "o",
                              "attempt": 1})
            log_event(db, event)
            rows = list_events(db)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["event"], "attempt_succeeded")
            self.assertEqual(rows[0]["candidate"], "c")


if __name__ == "__main__":
    unittest.main()
