#!/usr/bin/env python3
"""Cascade routing with a verifier (C1).

The router (``xovei_scoring.route``) returns a ranked list of eligible
candidates. The cascade tries the CHEAPEST eligible candidate first
(cost is a relative 0-1+ number — time/battery/compute on a laptop or
phone, not API dollars; ties break by score, highest first), verifies
the output, and escalates to the next candidate ONLY on rejection.

Escalation rules (all explicit, all ledgered):
  * Verifier rejection -> escalate to the next candidate while attempts
    remain (``max_depth``, default 3, recommended range 2-3).
  * Call-time failure (exception, or per-attempt timeout) -> fail over
    to candidate #2 ONCE (C3), then fail explicitly. A second call
    failure in the same run ends the run immediately — never silent,
    never infinite retry.
  * Total deadline (default 30 s) bounds the WHOLE cascade. Each
    attempt also has a per-attempt timeout (default 10 s, inner <
    outer per G2). The deadline is checked before every attempt; a run
    that hits it ends as ``deadline_exceeded``.
  * A run with no eligible candidates (all unhealthy / all gated)
    ends as ``failed_explicit`` with reason ``no_eligible_candidates``.

Every stage is a ledger event (``ledger.py``, Handoff Core event
shape) so the outcome store can attribute success to the stage that
produced it: ``cascade.started`` (ranked list + exclusions),
``cascade.stage_accepted`` / ``cascade.stage_rejected`` /
``cascade.stage_call_failed`` (one per attempt, with stage index,
candidate, score, reason, elapsed), and one terminal event
(``cascade.completed`` or ``cascade.failed``). The returned result
carries the same ``attempts`` list and ``winning_stage`` so attribution
never depends on re-reading the log.

Health (``health.py``) is consulted BEFORE scoring: unhealthy
candidates are filtered out and never scored. After every attempt the
outcome is recorded (``record_success`` / ``record_failure``) so the
next run's health is live, not stale.

Timeout honesty: a per-attempt timeout is enforced with a worker
thread (``concurrent.futures``). The cascade stops waiting and
escalates, but the thread itself cannot be killed — a hung handler
may linger in the background. That is the stdlib limit; the run is
still bounded because the deadline governs the cascade, not the
handler. Handlers must be idempotent or guarded by the caller: a
retried call after a timeout may execute twice (see G2 — never blind
retry a non-idempotent operation).

A score never grants permission: a ``ROUTE_PROPOSAL`` from the scorer
is a proposal, and an accepted cascade result is a *produced output*,
not an authorization. Execution of anything the output proposes still
needs an approval record made elsewhere.
"""

import time
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from dataclasses import dataclass, field

import xovei_scoring as _xs

from router_cascade import health as health_mod
from router_cascade import ledger as ledger_mod
from router_cascade import verifiers as verifiers_mod

MODULE_VERSION = "router-cascade/1.0"
DEFAULT_MAX_DEPTH = 3
DEFAULT_TOTAL_DEADLINE_S = 30.0
DEFAULT_PER_ATTEMPT_TIMEOUT_S = 10.0
# One failover after a call-time failure (C3): the first call failure
# escalates to candidate #2; a second call failure ends the run.
MAX_CALL_FAILURES_PER_RUN = 2


@dataclass
class CascadeCandidate:
    """One executable candidate.

    ``route_candidate`` carries the XOVEI factors (scored, gated).
    ``handler`` is called as ``handler(task)`` and returns the output
    to verify. ``cost`` orders the cascade (cheapest first); ties
    break by score. ``cost`` is relative (1.0 = baseline) — time,
    battery, or compute on local hardware.
    """
    name: str
    route_candidate: _xs.RouteCandidate
    handler: object
    cost: float = 1.0


def _new_id(prefix):
    return "%s_%s" % (prefix, uuid.uuid4().hex[:16])


def _log(ledger, event_type, subject_id, payload, idempotency_key=None):
    if ledger is None:
        return None
    return ledger.append(event_type, subject_id,
                         payload=payload, idempotency_key=idempotency_key)


def _rank_candidates(candidates, profile):
    """Score eligible candidates; return ranked (cost asc, score desc).

    Gated candidates (score None) are dropped with their reason.
    Returns (ranked, dropped) where ranked entries are
    {"candidate": CascadeCandidate, "score": float, "decision": str}
    and dropped entries are {"candidate": name, "reason": str}.
    """
    scored = []
    dropped = []
    for cand in candidates:
        record = _xs.score(cand.route_candidate, profile)
        if record["score"] is None:
            dropped.append({"candidate": cand.name,
                            "reason": record["reasons"][0]})
        else:
            scored.append({"candidate": cand, "score": record["score"],
                           "decision": record["decision"]})
    ranked = sorted(scored, key=lambda r: (r["candidate"].cost, -r["score"]))
    return ranked, dropped


def run_cascade(task, candidates, verifier, *, profile="balanced",
                max_depth=DEFAULT_MAX_DEPTH,
                total_deadline_s=DEFAULT_TOTAL_DEADLINE_S,
                per_attempt_timeout_s=DEFAULT_PER_ATTEMPT_TIMEOUT_S,
                health_db=None, ledger=None, decision_id=None,
                actor_id=MODULE_VERSION):
    """Run the cascade. Returns a result dict (never raises for a
    routing outcome — only for programming errors such as a bad
    verifier).

    ``verifier`` is a callable ``(result) -> (accepted, reason)`` or a
    list of them (run in order, first rejection wins).
    """
    if isinstance(verifier, (list, tuple)):
        checks = list(verifier)
        verify = lambda result: verifiers_mod.verify_all(checks, result)
    else:
        verify = verifier
    decision_id = decision_id or _new_id("dec")
    started = time.monotonic()
    deadline = started + total_deadline_s
    attempts = []
    call_failures = 0

    names = [c.name for c in candidates]
    eligible, excluded = [], []
    if health_db is not None:
        eligible, excluded = health_mod.filter_healthy(
            health_db, names)
        eligible_names = {e["candidate"] for e in eligible}
        pool = [c for c in candidates if c.name in eligible_names]
    else:
        pool = list(candidates)
    ranked, dropped = _rank_candidates(pool, profile)
    for entry in dropped:
        excluded.append({"candidate": entry["candidate"],
                         "reason": "gated: " + entry["reason"]})
    _log(ledger, "cascade.started", decision_id, {
        "decision_id": decision_id, "profile": profile,
        "max_depth": max_depth, "total_deadline_s": total_deadline_s,
        "per_attempt_timeout_s": per_attempt_timeout_s,
        "ranked": [{"candidate": r["candidate"].name,
                    "score": r["score"], "cost": r["candidate"].cost,
                    "decision": r["decision"]} for r in ranked],
        "excluded": excluded,
    }, idempotency_key="cascade-started:%s" % decision_id)

    def finish(status, reason, winning_stage=None, winning_candidate=None,
               result=None):
        elapsed_ms = int((time.monotonic() - started) * 1000)
        terminal = "cascade.completed" if status == "accepted" else "cascade.failed"
        _log(ledger, terminal, decision_id, {
            "decision_id": decision_id, "status": status,
            "reason": reason, "winning_stage": winning_stage,
            "winning_candidate": winning_candidate,
            "attempts": len(attempts), "elapsed_ms": elapsed_ms,
        }, idempotency_key="cascade-terminal:%s" % decision_id)
        return {
            "decision_id": decision_id,
            "status": status,
            "reason": reason,
            "winning_stage": winning_stage,
            "winning_candidate": winning_candidate,
            "result": result,
            "attempts": attempts,
            "elapsed_ms": elapsed_ms,
            "max_depth": max_depth,
            "total_deadline_s": total_deadline_s,
            "authorization": None,
        }

    if not ranked:
        return finish("failed_explicit", "no_eligible_candidates: " +
                      "; ".join("%s (%s)" % (e["candidate"], e["reason"])
                                for e in excluded) if excluded
                      else "no_eligible_candidates")

    stage = 0
    for entry in ranked:
        if stage >= max_depth:
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return finish("deadline_exceeded",
                          "total deadline %.1fs reached before stage %d"
                          % (total_deadline_s, stage))
        cand = entry["candidate"]
        stage_started = time.monotonic()
        timeout = min(per_attempt_timeout_s, remaining)
        outcome = None
        reason = None
        result = None
        try:
            executor = ThreadPoolExecutor(max_workers=1)
            try:
                future = executor.submit(cand.handler, task)
                result = future.result(timeout=timeout)
            finally:
                # wait=False: a hung handler must not hold the cascade
                # past its timeout. The thread may linger (stdlib limit,
                # documented in the module docstring); the run stays
                # bounded because the deadline governs the cascade.
                executor.shutdown(wait=False, cancel_futures=True)
        except FuturesTimeout:
            outcome = "call_failed"
            reason = "per-attempt timeout after %.1fs" % timeout
        except Exception as exc:  # noqa: BLE001 - any handler error is a failure
            outcome = "call_failed"
            reason = "handler raised %s: %s" % (type(exc).__name__, exc)
        elapsed_ms = int((time.monotonic() - stage_started) * 1000)

        if outcome == "call_failed":
            call_failures += 1
            if health_db is not None:
                health_mod.record_failure(health_db, cand.name)
            attempt = {"stage": stage, "candidate": cand.name,
                       "score": entry["score"], "cost": cand.cost,
                       "outcome": "call_failed", "reason": reason,
                       "elapsed_ms": elapsed_ms}
            attempts.append(attempt)
            _log(ledger, "cascade.stage_call_failed", decision_id, attempt,
                 idempotency_key="cascade-stage:%s:%d" % (decision_id, stage))
            stage += 1
            if call_failures >= MAX_CALL_FAILURES_PER_RUN:
                return finish("failed_explicit",
                              "call failed twice in one run (%s); "
                              "failover used once, failing explicitly"
                              % reason,
                              result=None)
            continue

        # Call succeeded: record live health, then verify the output.
        if health_db is not None:
            health_mod.record_success(health_db, cand.name)
        try:
            accepted, verify_reason = verify(result)
        except Exception as exc:  # noqa: BLE001 - a broken check rejects
            accepted, verify_reason = False, "verifier raised %s: %s" % (
                type(exc).__name__, exc)
        if accepted:
            attempt = {"stage": stage, "candidate": cand.name,
                       "score": entry["score"], "cost": cand.cost,
                       "outcome": "accepted", "reason": verify_reason,
                       "elapsed_ms": elapsed_ms}
            attempts.append(attempt)
            _log(ledger, "cascade.stage_accepted", decision_id, attempt,
                 idempotency_key="cascade-stage:%s:%d" % (decision_id, stage))
            return finish("accepted", verify_reason,
                          winning_stage=stage, winning_candidate=cand.name,
                          result=result)
        attempt = {"stage": stage, "candidate": cand.name,
                   "score": entry["score"], "cost": cand.cost,
                   "outcome": "rejected", "reason": verify_reason,
                   "elapsed_ms": elapsed_ms}
        attempts.append(attempt)
        _log(ledger, "cascade.stage_rejected", decision_id, attempt,
             idempotency_key="cascade-stage:%s:%d" % (decision_id, stage))
        stage += 1

    if time.monotonic() >= deadline:
        return finish("deadline_exceeded",
                      "total deadline %.1fs reached after %d stage(s)"
                      % (total_deadline_s, len(attempts)))
    return finish("failed_explicit",
                  "max depth %d reached with no accepted output "
                  "(%d stage(s) attempted)" % (max_depth, len(attempts)))
