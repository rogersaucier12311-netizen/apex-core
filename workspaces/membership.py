#!/usr/bin/env python3
"""Team membership — join/leave as recorded membership changes.

Join and leave are recorded, never edited in place:

* one line is appended to the workspace's ``membership.jsonl``
  (append-only history: who, which team, which role, granted/removed
  by, when, why, expiry);
* one row is appended to ``wf_memberships`` in the workspace's
  workforce DB (same rule — a new row per change; the current
  membership is the latest row);
* the workspace manifest's ``members`` list is updated to current
  state (the manifest is a current-state record, not history);
* joining grants the per-team clearance ``lab.team.<team-id>``;
  leaving revokes it (row kept, sticky — see ``clearance``).

Clearance checks on entry are default-deny (``clearance`` module):
joining requires the worker to be a registered, active worker and
requires ``lab.enter`` clearance (or grants it as part of the join
when the caller passes ``grant_lab_enter=True`` — the factory does
this for the initial members). A worker that is not registered, not
active, or lacks clearance is refused. Leaving requires an active
membership.

Expiry: write access carries a short expiry (7-day default per the
research §4.3 rule 4). An expired membership is denied exactly like
an absent one.
"""

import json
import os
from datetime import datetime, timedelta, timezone

from . import clearance as clearance_mod
from . import workers as workers_mod
from .registry import WorkforceDB

MEMBERSHIP_LOG = "membership.jsonl"


def _now():
    return datetime.now(timezone.utc).isoformat()


def _default_expiry(now=None):
    base = datetime.now(timezone.utc) if now is None else now
    return (base + timedelta(days=clearance_mod.WRITE_EXPIRY_DAYS)
            ).isoformat()


def default_expiry(now=None):
    """Default expiry for write access (7 days from ``now``).

    Research §4.3 rule 4 / gateway design §2.3: write grants carry
    a short expiry; 7 days is the recommended default. ``now`` may
    be an ISO-8601 string or a datetime; a string is parsed.
    """
    if isinstance(now, str):
        parsed = datetime.fromisoformat(now)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return _default_expiry(parsed)
    return _default_expiry(now)


def append_log_entry(workspace_path, entry):
    """Append one entry to the workspace's append-only membership
    log. The log is history: entries are never edited in place."""
    _append_membership_log(workspace_path, entry)


def _manifest_path(workspace_path):
    return os.path.join(str(workspace_path), "manifest.json")


def _load_manifest(workspace_path):
    with open(_manifest_path(workspace_path), "r",
              encoding="utf-8") as fh:
        return json.load(fh)


def _save_manifest(workspace_path, manifest):
    path = _manifest_path(workspace_path)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def _append_membership_log(workspace_path, entry):
    path = os.path.join(str(workspace_path), MEMBERSHIP_LOG)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


def list_membership_log(workspace_path):
    """All membership-log entries, in log order."""
    path = os.path.join(str(workspace_path), MEMBERSHIP_LOG)
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def _db_for(workspace_path):
    return WorkforceDB(os.path.join(str(workspace_path), "registry",
                                    "workforce.db"))


def join_team(workspace_path, worker_registry_path, team_id, worker_id,
              role="member", granted_by="coordinator",
              expires_at=None, grant_lab_enter=False, now=None):
    """Record a worker joining a team.

    Refuses (ValueError) when the worker is not registered, is not
    ``active``, has no ``lab.enter`` clearance (unless
    ``grant_lab_enter`` grants it as part of the join), or is already
    an active member of the team. Returns the membership-log entry.
    """
    now_iso = now or _now()
    worker = workers_mod.get_worker(worker_registry_path, worker_id)
    if worker is None:
        raise ValueError("cannot join: worker %r is not registered"
                         % (worker_id,))
    if worker["status"] != "active":
        raise ValueError("cannot join: worker %r is %s, not active"
                         % (worker_id, worker["status"]))
    db = _db_for(workspace_path)
    team = db.get_team(team_id)
    if team is None:
        raise ValueError("cannot join: unknown team %r" % (team_id,))
    if team["status"] != "active":
        raise ValueError("cannot join: team %r is %s"
                         % (team_id, team["status"]))
    if not clearance_mod.can_enter_lab(db, worker_id, now=now_iso):
        if grant_lab_enter:
            db.grant_clearance(worker_id, clearance_mod.LAB_ENTER,
                               scope="*", granted_by=granted_by,
                               now=now_iso)
        else:
            raise ValueError(
                "cannot join: worker %r holds no lab.enter clearance"
                % (worker_id,))
    expires = expires_at or _default_expiry()
    row = db.add_membership(team_id, worker_id, role=role,
                            granted_by=granted_by, expires_at=expires,
                            status="active", now=now_iso)
    db.grant_clearance(worker_id, clearance_mod.team_clearance(team_id),
                       scope=team_id, granted_by=granted_by,
                       expires_at=expires, now=now_iso)
    entry = {
        "event": "member_joined",
        "workspace": os.path.basename(
            os.path.normpath(str(workspace_path))),
        "team_id": team_id,
        "agent_id": worker_id,
        "role": role,
        "granted_by": granted_by,
        "granted_at": now_iso,
        "expires_at": expires,
        "membership_id": row["membership_id"],
    }
    _append_membership_log(workspace_path, entry)
    manifest = _load_manifest(workspace_path)
    members = manifest.setdefault("members", [])
    existing = [m for m in members
                if m["worker_id"] == worker_id and m["team_id"] == team_id]
    if not existing:
        members.append({"worker_id": worker_id, "role": worker["role"],
                        "team_id": team_id, "status": "active",
                        "joined_at": now_iso, "expires_at": expires})
    else:
        existing[0]["status"] = "active"
        existing[0]["joined_at"] = now_iso
        existing[0]["expires_at"] = expires
    _save_manifest(workspace_path, manifest)
    return entry


def leave_team(workspace_path, team_id, worker_id, reason,
               removed_by="coordinator", voluntary=True, now=None):
    """Record a worker leaving a team (voluntary or removal).

    Refuses (ValueError) when the worker has no active membership in
    the team. The per-team clearance is revoked (row kept, sticky);
    the worker's in-progress work stays in the team directory (it
    belongs to the team, not the worker). Returns the log entry.
    """
    now_iso = now or _now()
    if not reason:
        raise ValueError("leave needs a reason")
    db = _db_for(workspace_path)
    status = "left" if voluntary else "removed"
    row = db.add_membership(team_id, worker_id, status=status,
                            granted_by=removed_by, left_reason=reason,
                            now=now_iso)
    db.revoke_clearance(worker_id,
                        clearance_mod.team_clearance(team_id),
                        scope=team_id, revoked_by=removed_by,
                        now=now_iso)
    entry = {
        "event": "member_left",
        "workspace": os.path.basename(
            os.path.normpath(str(workspace_path))),
        "team_id": team_id,
        "agent_id": worker_id,
        "role": row["role"],
        "removed_by": removed_by,
        "voluntary": voluntary,
        "left_at": now_iso,
        "left_reason": reason,
        "membership_id": row["membership_id"],
    }
    _append_membership_log(workspace_path, entry)
    manifest = _load_manifest(workspace_path)
    for member in manifest.get("members", []):
        if (member["worker_id"] == worker_id
                and member["team_id"] == team_id):
            member["status"] = status
            member["left_at"] = now_iso
            member["left_reason"] = reason
    _save_manifest(workspace_path, manifest)
    return entry


def is_member(workspace_path, team_id, worker_id, now=None):
    """Is this worker currently an active, unexpired member of the
    team? Default-deny: unknown worker, no row, left/removed, or
    expired membership all return False."""
    db = _db_for(workspace_path)
    row = db.current_membership(team_id, worker_id)
    if row is None or row["status"] != "active":
        return False
    if row["expires_at"] is not None:
        now_dt = datetime.now(timezone.utc)
        if isinstance(now, str):
            now_dt = datetime.fromisoformat(now)
            if now_dt.tzinfo is None:
                now_dt = now_dt.replace(tzinfo=timezone.utc)
        elif now is not None:
            now_dt = now
        expires = datetime.fromisoformat(row["expires_at"])
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if now_dt >= expires:
            return False
    return True
