#!/usr/bin/env python3
"""Continuity-event triggers: proposals for asset activation.

A rule table maps continuity event kinds to activation PROPOSALS.
``evaluate(events, registry)`` takes a list of event dicts (``kind``
+ ``payload``, read from a local ledger or passed in) and returns
proposals — never silent auto-activation. Each proposal carries the
triggering event id so it is traceable, and is stored in the registry
DB so a later explicit ``activate`` call can find it.

Activation itself is a separate, explicit step:
``activate(registry, proposal_id, actor)``. Activation without a
proposal is refused. Activation also refuses a proposal that was
already consumed, or whose asset has since been retired or gone
circuit-open — the proposal was a snapshot; the asset's state at
activation time is what counts.

Rule table (event kind -> what it proposes). Requirement source:
Supabase continuity events 94/95 (Dec 8, 2026) — capability-based
asset selection per task; the operating directive v2.0 artifact is
still DRAFT and is cited as draft requirement input only.

    task_ready             -> best-fit asset for that task
                            (payload: task_id + requirements)
    checkpoint_created     -> a review asset (kind verifier/researcher
                            declaring capability "review")
    needs_review_escalated -> a human-review asset (declares
                            capability "human_review"); if none is
                            registered, the event is unmatched with an
                            explicit note — a human-review asset is
                            never invented
    asset_unhealthy        -> a replacement: best-fit for the same
                            task when the payload carries task_id +
                            requirements, else the healthiest active
                            asset of the same kind

An event kind with no rule, or a rule whose conditions cannot be met
(no matching asset, malformed payload), produces an ``unmatched``
entry, not a proposal and not an error — the gap is visible, not
silent.
"""

import time

from . import profiler


def _now_ms():
    return int(time.time() * 1000)


# ---------------------------------------------------------------- rules

def _rule_task_ready(event, registry, now_ms):
    """task_ready -> propose the best-fit asset for that task."""
    payload = event.get("payload") or {}
    task_id = payload.get("task_id")
    requirements = payload.get("requirements")
    if not task_id or not isinstance(requirements, list):
        return None, ("task_ready event %s has no task_id/requirements "
                      "payload" % event.get("id"))
    result = profiler.best_fit(
        registry, {"task_id": task_id, "requirements": requirements},
        now_ms=now_ms, include_xovei_advisory=False)
    if result["decision"] == "ABSTAIN":
        return None, ("task_ready %s: %s" % (task_id, result["reason"]))
    best = result["best"]
    return {
        "asset_id": best["asset_id"],
        "task_id": task_id,
        "reason": ("best-fit asset for task %s (fit %.3f)"
                   % (task_id, best["fit"])),
    }, None


def _rule_checkpoint_created(event, registry, now_ms):
    """checkpoint_created -> propose a review asset."""
    payload = event.get("payload") or {}
    checkpoint_id = payload.get("checkpoint_id")
    requirement = [{"capability": "review", "min_level": 0.0, "weight": 1.0}]
    result = profiler.best_fit(
        registry,
        {"task_id": "review:%s" % (checkpoint_id or event.get("id")),
         "requirements": requirement},
        now_ms=now_ms, include_xovei_advisory=False)
    candidates = [e for e in result["ranking"]
                  if e["kind"] in ("verifier", "researcher")]
    if not candidates:
        return None, ("checkpoint_created %s: no active, healthy "
                      "verifier/researcher declares capability 'review'"
                      % (checkpoint_id or event.get("id")))
    best = candidates[0]
    return {
        "asset_id": best["asset_id"],
        "task_id": None,
        "reason": ("review asset for checkpoint %s (review level %.2f)"
                   % (checkpoint_id or event.get("id"),
                      best["profile"]["per_capability"][0]["declared_level"])),
    }, None


def _rule_needs_review_escalated(event, registry, now_ms):
    """needs_review_escalated -> propose a human-review asset.

    A human-review asset is one that declares capability
    "human_review". If none is registered, the event is unmatched
    with an explicit note: escalation goes to a human outside this
    module, and this module never invents a human-review asset.
    """
    requirement = [{"capability": "human_review", "min_level": 0.5,
                    "weight": 1.0}]
    result = profiler.best_fit(
        registry,
        {"task_id": "human-review:%s" % event.get("id"),
         "requirements": requirement},
        now_ms=now_ms, include_xovei_advisory=False)
    if result["decision"] == "ABSTAIN":
        return None, ("needs_review_escalated %s: no human-review asset "
                      "registered (no active, healthy asset declares "
                      "'human_review' at >= 0.5) — escalate to a human "
                      "outside this module" % event.get("id"))
    best = result["best"]
    return {
        "asset_id": best["asset_id"],
        "task_id": None,
        "reason": ("human-review asset for escalated review %s "
                   "(human_review level %.2f)"
                   % (event.get("id"),
                      best["profile"]["per_capability"][0]["declared_level"])),
    }, None


def _rule_asset_unhealthy(event, registry, now_ms):
    """asset_unhealthy -> propose a replacement asset.

    With a task payload (task_id + requirements), the replacement is
    the best-fit asset for that task, excluding the unhealthy one.
    Without one, it is the healthiest active asset of the same kind
    with the most overlapping capabilities.
    """
    payload = event.get("payload") or {}
    failed_id = payload.get("asset_id")
    failed = registry.get_asset(failed_id) if failed_id else None
    task_id = payload.get("task_id")
    requirements = payload.get("requirements")
    if task_id and isinstance(requirements, list):
        result = profiler.best_fit(
            registry, {"task_id": task_id, "requirements": requirements},
            now_ms=now_ms, include_xovei_advisory=False)
        candidates = [e for e in result["ranking"]
                      if e["asset_id"] != failed_id]
        if not candidates:
            return None, ("asset_unhealthy %s: no replacement asset meets "
                          "the task requirements" % failed_id)
        best = candidates[0]
        return {
            "asset_id": best["asset_id"],
            "task_id": task_id,
            "reason": ("replacement for unhealthy asset %s on task %s "
                       "(fit %.3f)" % (failed_id, task_id, best["fit"])),
        }, None
    if failed is None:
        return None, ("asset_unhealthy event %s names no registered asset"
                      % event.get("id"))
    failed_caps = {c["capability"] for c in failed.get("capabilities", [])}
    best = None
    best_overlap = -1
    for asset in registry.list_assets(status="active"):
        if asset["id"] == failed_id or asset["kind"] != failed["kind"]:
            continue
        healthy, _ = registry.is_healthy(asset["id"], now_ms=now_ms)
        if not healthy:
            continue
        overlap = len(failed_caps & {c["capability"]
                                     for c in asset.get("capabilities", [])})
        if overlap > best_overlap:
            best, best_overlap = asset, overlap
    if best is None:
        return None, ("asset_unhealthy %s: no healthy active asset of "
                      "kind %r to replace it" % (failed_id, failed["kind"]))
    return {
        "asset_id": best["id"],
        "task_id": None,
        "reason": ("replacement for unhealthy asset %s: same kind %r, "
                   "%d overlapping capabilit%s"
                   % (failed_id, failed["kind"], best_overlap,
                      "y" if best_overlap == 1 else "ies")),
    }, None


RULES = [
    {
        "event_kind": "task_ready",
        "name": "task_ready -> best-fit asset",
        "description": "Propose the best-fit asset for the task named "
                       "in the payload (capability-based selection).",
        "handler": _rule_task_ready,
    },
    {
        "event_kind": "checkpoint_created",
        "name": "checkpoint_created -> review asset",
        "description": "Propose an active, healthy verifier/researcher "
                       "declaring capability 'review' to review the "
                       "checkpoint.",
        "handler": _rule_checkpoint_created,
    },
    {
        "event_kind": "needs_review_escalated",
        "name": "needs_review_escalated -> human-review asset",
        "description": "Propose an asset declaring 'human_review'. If "
                       "none is registered, unmatched — escalate to a "
                       "human outside this module.",
        "handler": _rule_needs_review_escalated,
    },
    {
        "event_kind": "asset_unhealthy",
        "name": "asset_unhealthy -> replacement asset",
        "description": "Propose a replacement: best-fit for the same "
                       "task when the payload carries one, else the "
                       "healthiest active asset of the same kind.",
        "handler": _rule_asset_unhealthy,
    },
]

_RULE_BY_KIND = {rule["event_kind"]: rule for rule in RULES}


def rule_table():
    """The rule table as plain data (kind, name, description)."""
    return [{"event_kind": r["event_kind"], "name": r["name"],
             "description": r["description"]} for r in RULES]


# ------------------------------------------------------------- evaluation

def evaluate(events, registry, now_ms=None):
    """Evaluate continuity events into activation proposals.

    ``events`` is a list of event dicts: ``{"id": str, "kind": str,
    "payload": {...}}``. Returns::

        {"events_seen": n,
         "proposals": [<stored proposal dict>, ...],
         "unmatched": [{"event_id", "event_kind", "reason"}, ...]}

    Every proposal is stored in the registry DB and carries its
    triggering event id. Events with no rule, or rules whose
    conditions cannot be met, land in ``unmatched`` with a reason —
    visible, not silent. Nothing here activates anything.
    """
    now = now_ms if now_ms is not None else _now_ms()
    proposals = []
    unmatched = []
    for event in events:
        if not isinstance(event, dict):
            unmatched.append({"event_id": None, "event_kind": None,
                              "reason": "event is not an object: %r"
                                        % (event,)})
            continue
        kind = event.get("kind")
        rule = _RULE_BY_KIND.get(kind)
        if rule is None:
            unmatched.append({
                "event_id": event.get("id"),
                "event_kind": kind,
                "reason": "no trigger rule for event kind %r" % (kind,)})
            continue
        proposal_data, error = rule["handler"](event, registry, now)
        if error is not None:
            unmatched.append({"event_id": event.get("id"),
                              "event_kind": kind, "reason": error})
            continue
        stored = registry.create_proposal(
            event_id=event.get("id"),
            event_kind=kind,
            asset_id=proposal_data["asset_id"],
            task_id=proposal_data.get("task_id"),
            reason=proposal_data["reason"],
            now_ms=now)
        proposals.append(stored)
    return {"events_seen": len(events), "proposals": proposals,
            "unmatched": unmatched}


# ------------------------------------------------------------- activation

def activate(registry, proposal_id, actor, now_ms=None):
    """Explicitly activate an asset from a stored proposal.

    Refused (ValueError) when: there is no such proposal (activation
    without a proposal is refused); the proposal was already
    activated; the asset is retired; the asset's circuit is open.
    On success, records the activation row, marks the proposal
    activated, and returns the activation dict. The activation does
    not execute anything — it records that ``actor`` chose to
    activate this asset for this task, on the basis of this proposal.
    """
    now = now_ms if now_ms is not None else _now_ms()
    proposal = registry.get_proposal(proposal_id)
    if proposal is None:
        raise ValueError("activation refused: no proposal %r exists — "
                         "activation without a proposal is not allowed"
                         % (proposal_id,))
    if proposal["status"] == "activated":
        raise ValueError("activation refused: proposal %r was already "
                         "activated" % (proposal_id,))
    asset = registry.get_asset(proposal["asset_id"])
    if asset is None:
        raise ValueError("activation refused: proposal %r names unknown "
                         "asset %r" % (proposal_id, proposal["asset_id"]))
    if asset["status"] == "retired":
        raise ValueError("activation refused: asset %r is retired"
                         % (asset["id"],))
    healthy, health_reason = registry.is_healthy(asset["id"], now_ms=now)
    if not healthy:
        raise ValueError("activation refused: asset %r is unhealthy (%s)"
                         % (asset["id"], health_reason))
    return registry.record_activation(
        proposal_id=proposal_id,
        asset_id=asset["id"],
        task_id=proposal.get("task_id"),
        actor=actor,
        reason=proposal.get("reason"),
        now_ms=now)
