#!/usr/bin/env python3
"""Worker record store — the registry the workspace factory consumes.

This module is a record store only. It does NOT generate workers:
worker generation belongs to the parallel worker WF2-02 (Batch 2).
The factory reads this store to validate that every member named in
a workspace spec is a registered worker id, and to check that a
member's role matches the worker's registered role.

Storage is one JSON file (``workers.json``), a dict keyed by worker
id. A worker record is::

    {"worker_id": str, "role": str, "status": "standby"|"active"|"retired",
     "created_at": <UTC ISO-8601>, "created_by": str}

``status`` follows the assets-registry vocabulary: a worker starts
in ``standby`` and is only eligible for workspace membership once
``active``. Registration alone never makes a worker eligible.
"""

import json
import os
from datetime import datetime, timezone

from . import roles

WORKER_STATUSES = ("standby", "active", "retired")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _load(path):
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("worker registry %r is not a JSON object" % (path,))
    return data


def _save(path, data):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def register_worker(path, worker_id, role, created_by="coordinator",
                    status="standby", now=None):
    """Record one worker. Raises ValueError on a duplicate id, an
    unknown role, or an unknown status. Returns the worker record.

    This records a worker that already exists (generated elsewhere);
    it does not generate one.
    """
    if not isinstance(worker_id, str) or not worker_id.strip():
        raise ValueError("worker_id must be a non-empty string")
    if roles.get_role(role) is None:
        raise ValueError("unknown role %r (known: %s)"
                         % (role, ", ".join(roles.role_ids())))
    if status not in WORKER_STATUSES:
        raise ValueError("unknown status %r (known: %s)"
                         % (status, ", ".join(WORKER_STATUSES)))
    data = _load(path)
    if worker_id in data:
        raise ValueError("worker %r is already registered" % (worker_id,))
    record = {
        "worker_id": worker_id,
        "role": role,
        "status": status,
        "created_at": now or _now(),
        "created_by": created_by,
    }
    data[worker_id] = record
    _save(path, data)
    return dict(record)


def set_worker_status(path, worker_id, status, now=None):
    """Set a worker's status. Raises ValueError for unknown workers
    or statuses. Returns the updated record."""
    if status not in WORKER_STATUSES:
        raise ValueError("unknown status %r" % (status,))
    data = _load(path)
    if worker_id not in data:
        raise ValueError("unknown worker %r" % (worker_id,))
    data[worker_id]["status"] = status
    _save(path, data)
    return dict(data[worker_id])


def get_worker(path, worker_id):
    """One worker record, or None when not registered."""
    return _load(path).get(worker_id)


def list_workers(path, status=None, role=None):
    """All worker records, optionally filtered, ordered by id."""
    out = [dict(rec) for rec in _load(path).values()]
    if status is not None:
        out = [r for r in out if r["status"] == status]
    if role is not None:
        out = [r for r in out if r["role"] == role]
    out.sort(key=lambda r: r["worker_id"])
    return out
