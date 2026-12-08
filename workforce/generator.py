"""Worker generation, activation, and deactivation.

Generation flow (``generate_worker``):

1. The role must exist in the spec (``workforce.roles``) — no
   template is invented for an unknown role.
2. The capacity gate runs (``workforce.capacity.check_capacity``)
   against the hardware profile file. The gate is the ONLY path to
   generation: if it refuses, no worker is created and the refusal
   is written to the registry's refusal record with the gate's
   reason. Generation never proceeds past a refused gate.
3. On allow, a worker instance is created from the role's template
   (``workforce.templates``) with a sequential per-role id
   (``<role_id>-<nnn>``), status ``standby``, the template's
   capabilities, and provenance (``reason`` + ``triggered_by``).

Activation / deactivation (``activate`` / ``deactivate``):

* ``activate`` moves a worker from ``standby`` or ``paused`` to
  ``active``. It refuses (ValueError) a retired worker, an already
  active worker, or an unknown worker.
* ``deactivate`` moves a worker from ``active`` to ``paused``.
  It refuses (ValueError) a worker that is not active.
* ``retire`` moves any non-retired worker to ``retired`` (terminal).
* Every change requires a recorded reason and writes an audit entry
  in the registry; the actor is recorded when given.

Nothing here executes a worker, spawns a process, or touches the
network. Generation records a worker; activation records that the
worker is eligible for work. What a worker DOES once active is the
coordinator's job (the persistent-worker loop design in the
research report §Q1), not this module's.
"""

import time

from . import capacity, roles, templates
from .registry import WorkerRegistry  # noqa: F401  (re-exported for callers)

__all__ = ["WorkerRegistry", "generate_worker", "activate", "deactivate",
           "retire"]


def _now_ms():
    return int(time.time() * 1000)


def _next_worker_id(registry, role_id):
    """Sequential per-role id: ``<role_id>-<nnn>``, one past the
    highest existing sequence for that role."""
    highest = 0
    for worker in registry.list_workers(role_id=role_id):
        suffix = worker["id"][len(role_id) + 1:]
        try:
            seq = int(suffix)
        except ValueError:
            continue
        highest = max(highest, seq)
    return "%s-%03d" % (role_id, highest + 1)


def generate_worker(role_id, reason, registry, profile_path=None,
                    triggered_by=None, now_ms=None):
    """Generate one worker of an existing role, capacity-gated.

    ``role_id`` is a spec role (``W-GW-HTTP`` … ``W-LOG``);
    ``reason`` is the non-empty reason for generating this worker;
    ``registry`` is a :class:`workforce.registry.WorkerRegistry`;
    ``profile_path`` is the hardware profile file (see
    ``workforce.capacity``); ``triggered_by`` records who/what
    triggered the generation (batch id, event id, coordinator name).

    Returns::

        {"decision": "generated", "worker": <worker dict>,
         "gate": <capacity gate result>}
        # or, when the gate refuses (or the role is unknown):
        {"decision": "refused", "worker": None, "reason": <str>,
         "gate": <capacity gate result or None>,
         "refusal": <stored refusal record or None>}

    A refusal creates NO worker and is written to the registry's
    refusal record. An unknown role raises ValueError (a template
    is never invented for a role the spec does not define) — that
    is a caller error, not a gate refusal, so no refusal row is
    written for it.
    """
    if roles.get_role(role_id) is None:
        raise ValueError("unknown role %r (known roles: %s)"
                         % (role_id, ", ".join(roles.ROLE_IDS)))
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("generation needs a non-empty reason")
    now = now_ms if now_ms is not None else _now_ms()
    gate = capacity.check_capacity(profile_path, registry, now_ms=now)
    if not gate["allowed"]:
        refusal = registry.record_refusal(
            role_id=role_id, reason=gate["reason"], gate_detail=gate,
            triggered_by=triggered_by, now_ms=now)
        return {"decision": "refused", "worker": None,
                "reason": gate["reason"], "gate": gate,
                "refusal": refusal}
    template = templates.build_template(role_id)
    worker_id = _next_worker_id(registry, role_id)
    worker = registry.register(
        worker_id=worker_id,
        role_id=role_id,
        template_version=template["template_version"],
        capabilities=template["capabilities"],
        name=template["name"],
        reason=reason,
        triggered_by=triggered_by,
        now_ms=now)
    return {"decision": "generated", "worker": worker, "gate": gate}


def activate(worker_id, reason, registry, actor=None, now_ms=None):
    """Activate a worker: ``standby``/``paused`` -> ``active``.

    Requires a recorded reason. Raises ValueError for an unknown
    worker, a retired worker, an already-active worker, or an empty
    reason. Returns the updated worker dict. The change is audited
    in the registry.
    """
    return registry.set_status(worker_id, "active", reason,
                               actor=actor, now_ms=now_ms)


def deactivate(worker_id, reason, registry, actor=None, now_ms=None):
    """Deactivate a worker: ``active`` -> ``paused``.

    Requires a recorded reason. Raises ValueError for an unknown
    worker, a worker that is not active, or an empty reason. Returns
    the updated worker dict. The change is audited in the registry.
    """
    return registry.set_status(worker_id, "paused", reason,
                               actor=actor, now_ms=now_ms)


def retire(worker_id, reason, registry, actor=None, now_ms=None):
    """Retire a worker: any non-retired status -> ``retired``.

    Terminal: a retired worker is never re-activated and no longer
    counts toward capacity. Requires a recorded reason. Returns the
    updated worker dict. The change is audited in the registry.
    """
    return registry.set_status(worker_id, "retired", reason,
                               actor=actor, now_ms=now_ms)
