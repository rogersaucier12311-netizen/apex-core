"""Resilience per candidate (research report G2, V1 plan Step 6 follow-on).

Every outbound call to a candidate (a router target, a worker, an
external tool) goes through :func:`run_candidate`, which layers:

* **per-attempt timeout** and an **overall deadline** (inner < outer;
  the deadline shrinks as it propagates — each attempt gets
  ``min(per_attempt_timeout, time_left)``);
* **retry budget** — exponential backoff with FULL jitter, governed by
  a token-bucket budget, so retries cannot amplify load without bound
  (5 layers x 3 blind retries = 243x load is the failure mode this
  stops);
* **idempotency discipline** — an operation must DECLARE whether it is
  idempotent. A non-idempotent operation is attempted exactly once and
  NEVER retried, whatever failed. There is no default: the caller must
  say so, because guessing wrong executes a handoff twice;
* **circuit breaker** — closed -> open after N consecutive failures ->
  half-open probe after the probe interval -> closed on probe success,
  open again on probe failure. State is per candidate and can be
  persisted in SQLite (see ``store.py``);
* **bulkhead** — bounded concurrency per candidate/pool, so one slow
  candidate cannot starve the rest.

Every attempt, timeout, retry, and breaker transition is emitted as a
structured event dict (``timestamp, component, level, event, fields``)
through the ``emit`` callback. Pass an observability ``JsonLogger`` as
``emit`` to land the events in the JSON log the daily digest reads.

Stdlib only. No network, no threads are created by this module except
the single worker thread per attempt used to enforce the timeout.

Honest limits (read before relying on the timeout):
* Python cannot kill a thread. A per-attempt timeout ABANDONS the
  attempt and reports ``timeout``; the abandoned thread may keep
  running in the background until the underlying call returns. For
  calls that must be truly killed on timeout, run them in a subprocess
  (``subprocess.run(timeout=...)``) and wrap the subprocess call.
* A timeout counts as a failure for the breaker and costs a retry
  token, exactly like an exception — a candidate that hangs is a
  candidate that failed.
* The bulkhead semaphore is in-process only. Two processes on two
  devices do not share it; the per-device bound still holds, which is
  the bound that matters for the safe-run lock (one slow candidate
  holding the pipeline lock indefinitely).

Terminal outcomes use the G1 taxonomy: ``success``,
``hard_error`` (final attempt raised), ``budget_exhausted`` (overall
deadline ran out, or no bulkhead slot within the deadline),
``gave_up`` (breaker open — refused without attempting, or retries
refused by an empty budget). ``wrong`` is never assigned here: only
the checker/human may call a result wrong.
"""

import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

# ---------------------------------------------------------------- defaults
# Chosen for a solo laptop/phone build where the cost is time, battery
# and a held safe-run lock — not API dollars. Rationale per default is
# in README.md; every value is overridable per call.

DEFAULT_PER_ATTEMPT_TIMEOUT_S = 30.0
# One attempt gets 30 s: long enough for a local model call or a slow
# disk read, short enough that a hung candidate cannot hold the
# pipeline (and the safe-run lock) indefinitely. Matches the 30 s
# heartbeat/timeout precedents in the corpus (agios_router.py,
# handoff-core db busy timeout).
DEFAULT_OVERALL_DEADLINE_S = 120.0
# 120 s = 3 attempts x 30 s + backoff headroom (max first backoff
# ~2 s, second ~4 s). The deadline, not the attempt count, is the
# binding cap: a slow first attempt eats the budget for the rest.
DEFAULT_MAX_ATTEMPTS = 3
# Same as the moto extractor (3 attempts) and the CryptoNexus Task
# default (max_retries 3). More attempts mostly re-pay the same
# failure; the token bucket is the real budget.
DEFAULT_BACKOFF_BASE_S = 1.0
DEFAULT_BACKOFF_CAP_S = 30.0
# Full jitter: delay = uniform(0, min(cap, base * 2**attempt)).
# Base 1 s keeps the first retry fast (transient blips clear in ~1 s);
# cap 30 s bounds the worst wait below one attempt timeout.
DEFAULT_BREAKER_FAILURE_THRESHOLD = 5
# The corpus precedent: the Circuit Breaker atom specifies "after 5
# failures -> open circuit". Five consecutive failures is a pattern,
# not a blip, at this scale.
DEFAULT_BREAKER_PROBE_INTERVAL_S = 60.0
# One minute closed for a local candidate: long enough for a restart
# or a lock to clear, short enough that a recovered candidate is not
# left idle for an hour.
DEFAULT_BULKHEAD_SIZE = 4
# Four concurrent calls per pool on a laptop/phone: enough for the
# router's ranked candidates to be tried in parallel, small enough
# that one pool cannot exhaust the machine.
DEFAULT_BUCKET_CAPACITY = 10
DEFAULT_BUCKET_REFILL_PER_S = 1.0 / 60.0
# Retry budget: 10 tokens, refilling 1 per minute. A burst of failures
# may retry ~10 times across candidates, then retries stop until the
# bucket refills — the budget, not hope, caps retry amplification.
# A success refunds 1 token (up to capacity), so a healthy candidate
# never starves its own retries.

COMPONENT = "resilience"


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _event(level, event, fields):
    return {
        "timestamp": _now_iso(),
        "component": COMPONENT,
        "level": level,
        "event": event,
        "fields": dict(fields),
    }


# ---------------------------------------------------------------- backoff
def backoff_delay(attempt, base_s=DEFAULT_BACKOFF_BASE_S,
                  cap_s=DEFAULT_BACKOFF_CAP_S, rng=None):
    """Full-jitter exponential backoff for retry number ``attempt``.

    ``attempt`` is 0-based (0 = delay before the 2nd try). Returns
    ``uniform(0, min(cap, base * 2**attempt))``. The *bound* grows
    exponentially; the *draw* is uniform inside it, so simultaneous
    retries do not synchronise into a thundering herd.
    """
    if attempt < 0:
        raise ValueError("attempt must be >= 0")
    bound = min(cap_s, base_s * (2 ** attempt))
    return (rng or random).uniform(0.0, bound)


# ------------------------------------------------------------- token bucket
class TokenBucket:
    """Retry budget (gRPC-style token bucket).

    Failures cost a token; successes refund one (up to capacity).
    Tokens also refill slowly with wall-clock time. When the bucket
    is empty, no further retry is granted — the run gives up instead
    of retrying blindly.
    """

    def __init__(self, capacity=DEFAULT_BUCKET_CAPACITY,
                 refill_per_s=DEFAULT_BUCKET_REFILL_PER_S,
                 clock=None):
        if capacity <= 0:
            raise ValueError("capacity must be > 0")
        if refill_per_s < 0:
            raise ValueError("refill_per_s must be >= 0")
        self.capacity = float(capacity)
        self.refill_per_s = float(refill_per_s)
        self._clock = clock or time.monotonic
        self._tokens = float(capacity)
        self._last_refill = self._clock()
        self._lock = threading.Lock()

    def _refill_locked(self):
        now = self._clock()
        elapsed = now - self._last_refill
        if elapsed > 0 and self.refill_per_s > 0:
            self._tokens = min(
                self.capacity,
                self._tokens + elapsed * self.refill_per_s)
        self._last_refill = now

    def try_consume(self, n=1):
        """Take ``n`` tokens for a retry. True if granted, else False."""
        with self._lock:
            self._refill_locked()
            if self._tokens >= n:
                self._tokens -= n
                return True
            return False

    def refund(self, n=1):
        """Return ``n`` tokens after a success (capped at capacity)."""
        with self._lock:
            self._refill_locked()
            self._tokens = min(self.capacity, self._tokens + n)

    @property
    def tokens(self):
        with self._lock:
            self._refill_locked()
            return self._tokens


# ------------------------------------------------------------ circuit breaker
CLOSED = "closed"
OPEN = "open"
HALF_OPEN = "half-open"


class CircuitBreaker:
    """Per-candidate circuit breaker.

    closed -> open after ``failure_threshold`` consecutive failures.
    open -> half-open after ``probe_interval_s``; a single probe call
    is allowed through. Probe success -> closed (failure count reset);
    probe failure -> open again (interval restarts). A breaker that
    has never failed is closed.

    ``clock`` is injectable (monotonic seconds) for tests. Pass a
    ``store`` (see ``store.SqliteBreakerStore``) to persist state
    across processes; without one the state is in-memory only.
    """

    def __init__(self, candidate,
                 failure_threshold=DEFAULT_BREAKER_FAILURE_THRESHOLD,
                 probe_interval_s=DEFAULT_BREAKER_PROBE_INTERVAL_S,
                 clock=None, store=None):
        self.candidate = candidate
        self.failure_threshold = int(failure_threshold)
        self.probe_interval_s = float(probe_interval_s)
        self._clock = clock or time.monotonic
        self._store = store
        self._lock = threading.Lock()
        self.state = CLOSED
        self.consecutive_failures = 0
        self.opened_at = None  # monotonic seconds, or None
        self._probe_in_flight = False
        if store is not None:
            saved = store.load(candidate)
            if saved is not None:
                self.state = saved["state"]
                self.consecutive_failures = saved["consecutive_failures"]
                self.opened_at = saved["opened_at"]

    def _persist_locked(self):
        if self._store is not None:
            self._store.save(self.candidate, {
                "state": self.state,
                "consecutive_failures": self.consecutive_failures,
                "opened_at": self.opened_at,
            })

    def allow(self):
        """True if a call may proceed. In half-open, only one probe."""
        with self._lock:
            if self.state == CLOSED:
                return True
            if self.state == OPEN:
                if self.opened_at is not None and (
                        self._clock() - self.opened_at
                        >= self.probe_interval_s):
                    self.state = HALF_OPEN
                    self._probe_in_flight = False
                    self._persist_locked()
                    return self._allow_probe_locked()
                return False
            return self._allow_probe_locked()

    def _allow_probe_locked(self):
        if self._probe_in_flight:
            return False
        self._probe_in_flight = True
        return True

    def record_success(self):
        """A call succeeded. In half-open this closes the breaker."""
        with self._lock:
            was = self.state
            self.state = CLOSED
            self.consecutive_failures = 0
            self.opened_at = None
            self._probe_in_flight = False
            self._persist_locked()
            return was

    def record_failure(self):
        """A call failed. Returns the new state."""
        with self._lock:
            self._probe_in_flight = False
            if self.state == HALF_OPEN:
                self.state = OPEN
                self.opened_at = self._clock()
                self._persist_locked()
                return self.state
            self.consecutive_failures += 1
            if self.consecutive_failures >= self.failure_threshold:
                self.state = OPEN
                self.opened_at = self._clock()
            self._persist_locked()
            return self.state


# ----------------------------------------------------------------- bulkhead
class Bulkhead:
    """Bounded concurrency for one pool (one candidate, or one class
    of work). ``acquire`` blocks up to ``timeout_s``; False means the
    pool is full — the caller fails fast instead of queueing
    unboundedly (load shedding, G7-adjacent)."""

    def __init__(self, name, size=DEFAULT_BULKHEAD_SIZE):
        if size <= 0:
            raise ValueError("size must be > 0")
        self.name = name
        self.size = int(size)
        self._sem = threading.Semaphore(size)

    def acquire(self, timeout_s=None):
        return self._sem.acquire(timeout=timeout_s)

    def release(self):
        self._sem.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False


class BulkheadPool:
    """Registry of named bulkheads; one pool per candidate name."""

    def __init__(self, default_size=DEFAULT_BULKHEAD_SIZE):
        self.default_size = default_size
        self._pools = {}
        self._lock = threading.Lock()

    def get(self, name, size=None):
        with self._lock:
            pool = self._pools.get(name)
            if pool is None:
                pool = Bulkhead(name, size or self.default_size)
                self._pools[name] = pool
            return pool


# --------------------------------------------------------------- operations
class Operation:
    """A callable unit of work with its idempotency DECLARED.

    ``idempotent`` has no default on purpose: the caller must state
    it. Idempotent = safe to run twice with the same inputs and get
    the same effect (read, pure compute, upsert by stable id,
    handoff creation with an idempotency key). Non-idempotent =
    executing twice is a second real effect (send, charge, append
    without a key) — such an operation is attempted exactly once.
    """

    def __init__(self, name, fn, idempotent, candidate=None):
        if idempotent is None:
            raise ValueError(
                "idempotent must be declared True/False for %r — "
                "never guess; non-idempotent operations are never retried"
                % name)
        self.name = name
        self.fn = fn
        self.idempotent = bool(idempotent)
        self.candidate = candidate or name


# ------------------------------------------------------------------- runner
def run_candidate(operation, *, emit=None,
                  per_attempt_timeout_s=DEFAULT_PER_ATTEMPT_TIMEOUT_S,
                  overall_deadline_s=DEFAULT_OVERALL_DEADLINE_S,
                  max_attempts=DEFAULT_MAX_ATTEMPTS,
                  backoff_base_s=DEFAULT_BACKOFF_BASE_S,
                  backoff_cap_s=DEFAULT_BACKOFF_CAP_S,
                  breaker=None, bulkhead=None, bucket=None,
                  rng=None, clock=None, sleep=None):
    """Run ``operation`` under timeout, deadline, retry budget,
    breaker and bulkhead. Returns a result dict::

        {"status": "success" | "failed" | "timeout" | "breaker_open"
                   | "bulkhead_rejected" | "deadline_exceeded",
         "terminal_outcome": <G1 label>,
         "attempts": <int>, "result": <fn return or None>,
         "error": <str or None>, "candidate": <name>}

    ``emit`` receives one structured event dict per attempt, timeout,
    retry, and breaker transition (see module docstring). ``clock``
    and ``sleep`` are injectable for tests (monotonic seconds).
    """
    clock = clock or time.monotonic
    sleep = sleep or time.sleep
    rng = rng or random
    events = emit or (lambda e: None)

    def log(level, event, **fields):
        events(_event(level, event, {
            "candidate": operation.candidate,
            "operation": operation.name,
            **fields}))

    deadline = clock() + float(overall_deadline_s)
    attempts = 0
    last_error = None

    if breaker is not None and not breaker.allow():
        log("warning", "breaker_open_refused",
            breaker_state=breaker.state)
        return {"status": "breaker_open", "terminal_outcome": "gave_up",
                "attempts": 0, "result": None,
                "error": "circuit breaker open for %s"
                % operation.candidate,
                "candidate": operation.candidate}

    while attempts < max_attempts:
        remaining = deadline - clock()
        if remaining <= 0:
            log("error", "deadline_exceeded", attempts=attempts)
            return {"status": "deadline_exceeded",
                    "terminal_outcome": "budget_exhausted",
                    "attempts": attempts, "result": None,
                    "error": "overall deadline %.1fs exceeded"
                    % overall_deadline_s,
                    "candidate": operation.candidate}
        attempt_timeout = min(float(per_attempt_timeout_s), remaining)
        attempts += 1

        acquired = True
        if bulkhead is not None:
            acquired = bulkhead.acquire(timeout_s=remaining)
        if not acquired:
            log("warning", "bulkhead_rejected", attempts=attempts,
                pool=bulkhead.name, pool_size=bulkhead.size)
            return {"status": "bulkhead_rejected",
                    "terminal_outcome": "budget_exhausted",
                    "attempts": attempts, "result": None,
                    "error": "bulkhead %s full for %.1fs"
                    % (bulkhead.name, remaining),
                    "candidate": operation.candidate}

        log("info", "attempt_start", attempt=attempts,
            timeout_s=round(attempt_timeout, 3))
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            future = pool.submit(operation.fn)
            result = future.result(timeout=attempt_timeout)
        except Exception as exc:  # noqa: BLE001 — timeout or fn error
            # Do NOT wait for the abandoned thread: shutdown(wait=False)
            # lets it finish in the background. (A `with` block here
            # would block until the hung call returned, defeating the
            # timeout entirely.)
            pool.shutdown(wait=False, cancel_futures=True)
            timed_out = type(exc).__name__ == "TimeoutError"
            last_error = ("attempt timed out after %.3fs"
                          % attempt_timeout) if timed_out else str(exc)
            log("warning" if timed_out else "error",
                "attempt_timeout" if timed_out else "attempt_failed",
                attempt=attempts, error=last_error)
            if bulkhead is not None:
                bulkhead.release()
            if breaker is not None:
                new_state = breaker.record_failure()
                if new_state == OPEN:
                    log("error", "breaker_opened", attempt=attempts,
                        consecutive_failures=breaker.consecutive_failures)
            if not _may_retry(operation, attempts, max_attempts,
                              bucket, clock, deadline, log, timed_out):
                return {"status": "timeout" if timed_out else "failed",
                        "terminal_outcome": "hard_error",
                        "attempts": attempts, "result": None,
                        "error": last_error,
                        "candidate": operation.candidate}
            delay = backoff_delay(attempts - 1, backoff_base_s,
                                  backoff_cap_s, rng=rng)
            delay = min(delay, max(0.0, deadline - clock()))
            log("info", "retry_scheduled", attempt=attempts,
                next_attempt=attempts + 1,
                backoff_s=round(delay, 3))
            sleep(delay)
            continue
        else:
            pool.shutdown(wait=True)
            if bulkhead is not None:
                bulkhead.release()
            if breaker is not None:
                was = breaker.record_success()
                if was in (OPEN, HALF_OPEN):
                    log("info", "breaker_closed", attempt=attempts)
            if bucket is not None:
                bucket.refund()
            log("info", "attempt_succeeded", attempt=attempts)
            return {"status": "success", "terminal_outcome": "success",
                    "attempts": attempts, "result": result,
                    "error": None, "candidate": operation.candidate}

    return {"status": "failed", "terminal_outcome": "hard_error",
            "attempts": attempts, "result": None,
            "error": last_error, "candidate": operation.candidate}


def _may_retry(operation, attempts, max_attempts, bucket, clock,
               deadline, log, timed_out):
    """The retry gate, in order. The first failing check decides."""
    if attempts >= max_attempts:
        log("info", "retries_exhausted", attempts=attempts)
        return False
    if not operation.idempotent:
        # Never blind-retry a non-idempotent operation. This is the
        # rule the whole retry budget exists to protect.
        log("warning", "retry_refused_non_idempotent",
            attempts=attempts)
        return False
    if bucket is not None and not bucket.try_consume():
        log("warning", "retry_budget_exhausted",
            attempts=attempts, tokens=bucket.tokens)
        return False
    if clock() >= deadline:
        log("error", "deadline_exceeded", attempts=attempts)
        return False
    return True
