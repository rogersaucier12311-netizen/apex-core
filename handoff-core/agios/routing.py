"""Routing decision + downstream task outcome recording.

Closes the core_health gap in calibration/registry.py: routing
decisions and their downstream task outcomes were NOT recorded in the
event ledger, so decision distribution could only be counted from
health reports. Every decision scored by xovei.route() can be recorded
here — scoring itself is untouched, route() is called as-is — and every
downstream task outcome is linked back to its decision by decision_id,
so the calibrator can read decision -> outcome pairs off the ledger.

Event types (all in the core ``events`` table, hash-chained, verified
by events.verify_event_chain):

* ``ROUTING_DECISION`` — one per route() call recorded through
  route_and_record() / record_routing_decision(). Subject is the
  decision_id. Payload carries the full route() result plus the
  profile and the task it was routed for, if any.
* ``ROUTING_OUTCOME`` — one per downstream outcome. Subject is the
  same decision_id, so a decision and its outcomes join on
  subject_id. Payload carries decision_id, task_id, outcome and
  detail.

Outcome values mirror calibration/store.py OUTCOME_VALUES so the
calibrator can judge these rows without translation. Recording is
idempotent: re-recording a decision replays the original ledger event
(same event_id), and re-recording the same outcome for the same
decision + task replays instead of double-recording.

Scores never grant permission: these functions only record what
route() decided. Nothing here authorises a task, a claim, or an
approval — workforce.claim_task / approvals.require_approval still
decide that.
"""
import json
from .db import connect
from .errors import ValidationError
from .events import append_event
from .util import new_id
from .xovei import route

# Mirrors calibration/store.py OUTCOME_VALUES (kept in sync by hand;
# calibration tests assert the overlap for the values used here).
OUTCOME_VALUES = ("success", "failure", "partial", "correct", "incorrect",
                  "confirmed", "refuted", "quarantined_bad",
                  "quarantined_good", "no_outcome", "hard_error",
                  "budget_exhausted", "gave_up", "looped", "wrong")

# Task-table status -> routing outcome, for tasks that reached a
# terminal state. Anything else is not an outcome yet.
TERMINAL_TASK_STATUS = {"COMPLETED": "success", "FAILED": "failure",
                        "CANCELLED": "no_outcome"}


def record_routing_decision(db_path, decision, task_id=None,
                            actor_id="xovei", profile="balanced",
                            decision_id=None):
    """Record one route() result in the event ledger.

    ``decision`` is the dict returned by xovei.route(). Returns the
    decision dict plus ``decision_id``, ``event_id`` and ``replayed``.
    Idempotent on decision_id: a second call with the same id returns
    the original event and appends nothing."""
    if not isinstance(decision, dict) or "decision" not in decision:
        raise ValidationError("decision must be a route() result dict")
    decision_id = decision_id or new_id("dec")
    payload = {"decision_id": decision_id, "profile": profile,
               "decision": decision["decision"],
               "candidate": decision.get("candidate"),
               "score": decision.get("score"),
               "reason": decision.get("reason"),
               "eligible": decision.get("eligible"),
               "task_id": task_id}
    result = append_event(db_path, "ROUTING_DECISION", decision_id,
                          actor_id, payload, idempotency_key=decision_id)
    recorded = dict(decision)
    recorded.update({"decision_id": decision_id,
                     "event_id": result["event_id"],
                     "replayed": result["replayed"]})
    return recorded


def route_and_record(db_path, candidates, profile="balanced",
                     task_id=None, actor_id="xovei"):
    """Score with xovei.route() (unchanged) and record the decision.

    Returns the route() result plus ``decision_id``, ``event_id`` and
    ``replayed``. Scoring is identical to calling route() directly."""
    decision = route(candidates, profile=profile)
    return record_routing_decision(db_path, decision, task_id=task_id,
                                   actor_id=actor_id, profile=profile)


def record_task_outcome(db_path, decision_id, task_id, outcome,
                        actor_id="owner", detail=None,
                        idempotency_key=None):
    """Record one downstream outcome for a routing decision.

    ``outcome`` must be one of OUTCOME_VALUES. The event's subject is
    the decision_id, so the outcome joins to its decision. Returns
    the recorded outcome record. Idempotent: the default key is
    ``outcome:<decision_id>:<task_id>:<outcome>``, so a retried write
    replays; a genuinely different outcome for the same decision +
    task records separately."""
    if outcome not in OUTCOME_VALUES:
        raise ValidationError("unknown outcome: %r" % (outcome,))
    if not decision_id or not task_id:
        raise ValidationError("decision_id and task_id are required")
    key = idempotency_key or "outcome:%s:%s:%s" % (decision_id, task_id,
                                                   outcome)
    payload = {"decision_id": decision_id, "task_id": task_id,
               "outcome": outcome, "detail": detail or {}}
    result = append_event(db_path, "ROUTING_OUTCOME", decision_id,
                          actor_id, payload, idempotency_key=key)
    return {"decision_id": decision_id, "task_id": task_id,
            "outcome": outcome, "event_id": result["event_id"],
            "replayed": result["replayed"]}


def record_task_outcome_from_status(db_path, decision_id, task_id,
                                    actor_id="owner"):
    """Read a task's current status and record it as the outcome of
    the routing decision that produced it.

    COMPLETED -> success, FAILED -> failure, CANCELLED -> no_outcome.
    Raises ValidationError when the task does not exist or is not in a
    terminal state yet (a task still RUNNING has no outcome to record).
    """
    c = connect(db_path)
    try:
        row = c.execute("SELECT status FROM tasks WHERE task_id=?",
                        (task_id,)).fetchone()
    finally:
        c.close()
    if row is None:
        raise ValidationError("Task not found: " + task_id)
    status = row["status"]
    if status not in TERMINAL_TASK_STATUS:
        raise ValidationError(
            "Task %s is %s, not in a terminal state" % (task_id, status))
    return record_task_outcome(
        db_path, decision_id, task_id, TERMINAL_TASK_STATUS[status],
        actor_id=actor_id, detail={"task_status": status})


def _read_routing_events(db_path, event_type):
    """Ledger rows of one routing event type, oldest first, with the
    payload parsed. Each row carries seq, event_id, subject_id
    (the decision_id), actor_id, payload and created_at_ms."""
    c = connect(db_path)
    try:
        rows = c.execute(
            "SELECT seq, event_id, subject_id, actor_id, payload_json,"
            " created_at_ms FROM events WHERE event_type=? ORDER BY seq",
            (event_type,)).fetchall()
    finally:
        c.close()
    out = []
    for r in rows:
        item = dict(r)
        item["payload"] = json.loads(r["payload_json"])
        del item["payload_json"]
        out.append(item)
    return out


def list_routing_decisions(db_path):
    """Every recorded ROUTING_DECISION, oldest first."""
    return _read_routing_events(db_path, "ROUTING_DECISION")


def list_routing_outcomes(db_path, decision_id=None):
    """Every recorded ROUTING_OUTCOME, oldest first. With a
    decision_id, only that decision's outcomes."""
    rows = _read_routing_events(db_path, "ROUTING_OUTCOME")
    if decision_id is not None:
        rows = [r for r in rows if r["subject_id"] == decision_id]
    return rows


def routing_summary(db_path):
    """Decision/outcome counts read off the ledger (the core_health
    source's decision distribution, now from a decision log instead
    of health reports)."""
    decisions = list_routing_decisions(db_path)
    outcomes = list_routing_outcomes(db_path)
    by_decision = {}
    for d in decisions:
        key = d["payload"]["decision"]
        by_decision[key] = by_decision.get(key, 0) + 1
    by_outcome = {}
    for o in outcomes:
        key = o["payload"]["outcome"]
        by_outcome[key] = by_outcome.get(key, 0) + 1
    decided = {d["subject_id"] for d in decisions}
    with_outcome = {o["subject_id"] for o in outcomes}
    return {"decisions": len(decisions),
            "decisions_by_type": by_decision,
            "outcomes": len(outcomes),
            "outcomes_by_value": by_outcome,
            "decisions_awaiting_outcome": len(decided - with_outcome)}
