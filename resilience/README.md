# Resilience per candidate — G2 (Step 6 follow-on)

**Status: STAGED, NOT pushed. 26/26 tests pass.**
`python3 -m unittest resilience.tests.test_resilience -v` from the repo root.

Every outbound call to a candidate (a router target, a worker, an
external tool) goes through `run_candidate()`. Without this layer a
slow candidate holds the pipeline — and the safe-run lock —
indefinitely, and a retried handoff executes twice.

## What it does

| Mechanism | Behaviour |
|---|---|
| Per-attempt timeout | Each attempt gets `min(per_attempt_timeout, time_left)`. Default **30 s**. |
| Overall deadline | The whole run (attempts + backoff) is capped. Default **120 s**. The deadline, not the attempt count, is the binding cap. |
| Retry budget | Exponential backoff with **full jitter** (`uniform(0, min(cap, base·2**attempt))`), governed by a **token-bucket** budget. Failures cost a token, successes refund one. Empty bucket → give up, never blind-retry. |
| Idempotency discipline | An operation must DECLARE `idempotent=True/False` — there is no default. **Non-idempotent operations are attempted exactly once and never retried.** |
| Circuit breaker | closed → open after **N = 5** consecutive failures → half-open probe after **60 s** → closed on probe success, open again on probe failure. Per candidate; persistable in SQLite (`store.SqliteBreakerStore`). |
| Bulkhead | Bounded concurrency per pool (default **4**). A full pool fails fast instead of queueing unboundedly. |

Every attempt, timeout, retry, and breaker transition is emitted as a
structured event dict (`timestamp, component, level, event, fields`).
Pass an observability `JsonLogger` as `emit` to land the events in
the JSON log the daily digest reads.

## Defaults and why

| Default | Value | Why |
|---|---|---|
| Per-attempt timeout | 30 s | Long enough for a local model call or slow disk read; short enough a hung candidate cannot hold the safe-run lock. Matches the 30 s precedents in the corpus (agios_router.py heartbeat, handoff-core DB busy timeout). |
| Overall deadline | 120 s | 3 attempts × 30 s + backoff headroom. The deadline is the cap that matters: a slow first attempt eats the budget for the rest. |
| Max attempts | 3 | Same as the moto extractor (3 attempts) and the CryptoNexus Task default (`max_retries: 3`). More attempts mostly re-pay the same failure; the token bucket is the real budget. |
| Backoff base / cap | 1 s / 30 s | First retry fast (transient blips clear in ~1 s); worst wait bounded below one attempt timeout. Full jitter so simultaneous retries do not synchronise. |
| Breaker failures (N) | 5 | The corpus precedent: the Circuit Breaker atom specifies "after 5 failures → open circuit". Five consecutive failures is a pattern, not a blip, at this scale. |
| Breaker probe interval | 60 s | Long enough for a restart or a lock to clear, short enough a recovered candidate is not left idle for an hour. |
| Bulkhead size | 4 | Enough for the router's ranked candidates to be tried in parallel, small enough one pool cannot exhaust a laptop/phone. |
| Token bucket | 10 tokens, refill 1/min | A burst of failures may retry ~10 times across candidates, then retries stop until the bucket refills. A success refunds 1 token (up to capacity), so a healthy candidate never starves its own retries. |

Every default is overridable per call to `run_candidate()`.

## Usage

```python
from resilience.resilience import (run_candidate, Operation,
                                   CircuitBreaker, TokenBucket)
from resilience.store import SqliteBreakerStore
from observability.jsonlog import JsonLogger

logger = JsonLogger("logs/agios.jsonl", "resilience")
breaker = CircuitBreaker("candidate-a", store=SqliteBreakerStore("state/resilience.db"))
bucket = TokenBucket()  # shared retry budget

result = run_candidate(
    Operation("fetch", fetch_fn, idempotent=True, candidate="candidate-a"),
    emit=logger.emit, breaker=breaker, bucket=bucket)
# {"status": "success"|"failed"|"timeout"|"breaker_open"|
#            "bulkhead_rejected"|"deadline_exceeded",
#  "terminal_outcome": <G1 label>, "attempts": n,
#  "result": ..., "error": ..., "candidate": ...}
```

Terminal outcomes use the G1 taxonomy: `success`, `hard_error`
(final attempt raised), `budget_exhausted` (deadline ran out, or no
bulkhead slot within the deadline), `gave_up` (breaker open — refused
without attempting — or retries refused by an empty budget). `wrong`
is never assigned here: only the checker/human may call a result
wrong.

## Files

| File | What it is |
|---|---|
| `resilience.py` | `backoff_delay`, `TokenBucket`, `CircuitBreaker`, `Bulkhead`/`BulkheadPool`, `Operation`, `run_candidate`. |
| `store.py` | SQLite persistence: `circuit_breakers` (state survives restarts) + `resilience_events` (append-only mirror of runner events, read by the digest). WAL, `synchronous=NORMAL`, 30 s busy timeout. Default file `state/resilience.db` — separate from the ledger, so a resilience write can never block a ledger write. |
| `tests/test_resilience.py` | 26 tests. |

## Honest limits

* **Python cannot kill a thread.** A per-attempt timeout ABANDONS
  the attempt and reports `timeout`; the abandoned thread may keep
  running until the underlying call returns. (The runner uses
  `shutdown(wait=False)` — a `with ThreadPoolExecutor` block would
  have waited for the hung call and defeated the timeout.) For calls
  that must be truly killed on timeout, run them in a subprocess
  (`subprocess.run(timeout=...)`) and wrap the subprocess call.
* A timeout counts as a failure for the breaker and costs a retry
  token, exactly like an exception — a candidate that hangs is a
  candidate that failed.
* The bulkhead semaphore is in-process only. Two processes on two
  devices do not share it; the per-device bound still holds, which
  is the bound that matters for the safe-run lock.
* A restarted process loads an `open` breaker as still open (its
  probe interval restarts from boot time) — a restart never
  silently closes a breaker. Monotonic timestamps do not survive a
  reboot, so this is the conservative reading.
* There is currently no caller to harden — V1 calls no candidates
  yet. This layer is built alongside the first caller (the router
  cascade, C1), not before it. Until then it is tested, not proven
  in production.
