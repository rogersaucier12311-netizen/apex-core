#!/usr/bin/env python3
"""Workspace factory — create lab and review workspaces.

``create_workspace(root, spec)`` builds one workspace from a spec::

    {"name": "batch2-gateway",
     "kind": "lab",                      # "lab" | "review"
     "lanes": ["gateway"],               # subset of the 7 lanes
     "teams": [{"team_id": "gw-a", "name": "Gateway A",
                "lane": "gateway", "workstream_id": "AGIOS_CORE",
                "parent_team_id": None, "lead_agent_id": None}],  # optional
     "members": [{"worker_id": "wf2-01", "role": "W-GW-HTTP",
                  "team_id": "gw-a"}],   # team_id optional
     "clearances": [{"agent_id": "wf2-01", "clearance": "review.enter",
                     "scope": "*", "justification": "..."}]}  # optional

Creation makes the directory layout (workspace root, per-team dirs,
inbox/outbox for handoff records, a review sub-workspace
``sub/`` when kind=review), writes the workspace manifest (name,
kind, members, clearances, created_at, created_by), registers the
workspace in the JSON registry beside the workspaces root, populates
the four ``wf_*`` tables, and creates the workspace's T1 sandbox.

The factory CONSUMES worker records — it does not generate workers.
Worker generation belongs to WF2-02 (Batch 2). Every member named in
the spec must already be a registered worker (see
``workers.py``); the factory validates the worker id, that the
worker is ``active``, and that the declared role matches the
worker's registered role.

Creation REFUSES (ValueError, nothing created) on:
* a duplicate workspace name (or an existing directory of that name);
* a member without a registered worker id (or a non-active worker,
  or a role that does not match the worker's registered role);
* a clearance granted to a worker that does not exist;
* an unknown kind, lane, role, workstream, or clearance name;
* a member assigned to a team that does not exist.
"""

import json
import os
from datetime import datetime, timezone

from . import roles as roles_mod
from . import sandbox as sandbox_mod
from . import workers as workers_mod
from .registry import (
    WorkforceDB,
    get_workspace_record,
    register_workspace,
    registry_path_for,
)
from . import clearance as clearance_mod
from . import membership as membership_mod

WORKSTREAMS = (
    "AGIOS_CORE", "BUSINESS_OPS", "CONTINUITY", "INTERNAL_ASSETS",
    "MONETIZATION", "MOSA", "REVENUE", "WORKFORCE",
)

KNOWN_CLEARANCES = (
    "lab.enter", "review.enter", "review.restricted", "review.move",
)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _is_team_clearance(clearance):
    return clearance.startswith("lab.team.")


def _validate_clearance_name(clearance):
    if clearance in KNOWN_CLEARANCES or _is_team_clearance(clearance):
        return
    raise ValueError(
        "unknown clearance %r (known: %s, lab.team.<team-id>)"
        % (clearance, ", ".join(KNOWN_CLEARANCES)))


def workspace_path(root, name):
    """The directory of a workspace under the root."""
    return os.path.join(os.path.abspath(root), name)


def load_manifest(root, name):
    """A workspace's manifest dict, or None when it does not exist."""
    path = os.path.join(workspace_path(root, name), "manifest.json")
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def create_workspace(root, spec, worker_registry_path=None,
                     created_by="coordinator", now=None, worker_provider=None):
    """Create one workspace from ``spec``. Returns the manifest dict.

    All validation happens before anything is created, so a refusal
    leaves no partial workspace behind.

    When worker_provider is supplied, it must expose get_worker(worker_id)
    and is treated as the authoritative read-only worker source. The legacy
    JSON registry remains available only for backward compatibility.
    """
    root = os.path.abspath(root)
    now_iso = now or _now()
    if worker_registry_path is None:
        worker_registry_path = os.path.join(root, "registry",
                                            "workers.json")
    if worker_provider is not None and not callable(getattr(worker_provider,"get_worker",None)):
        raise TypeError("worker_provider must expose get_worker(worker_id)")
    worker_lookup = (worker_provider.get_worker if worker_provider is not None
                     else lambda worker_id: workers_mod.get_worker(worker_registry_path,worker_id))

    # -- validate the spec (refusals; nothing created yet) -----------
    if not isinstance(spec, dict):
        raise ValueError("spec must be a dict")
    name = spec.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("spec needs a non-empty 'name'")
    if (os.sep in name or (os.altsep and os.altsep in name)
            or name in (".", "..")):
        raise ValueError("workspace name %r is not a plain directory "
                         "name" % (name,))
    kind = spec.get("kind")
    if kind not in roles_mod.WORKSPACE_KINDS:
        raise ValueError("unknown kind %r (known: %s)"
                         % (kind, ", ".join(roles_mod.WORKSPACE_KINDS)))
    lanes = spec.get("lanes", [])
    if not isinstance(lanes, list) or not lanes:
        raise ValueError("spec needs a non-empty 'lanes' list")
    for lane in lanes:
        if lane not in roles_mod.LANES:
            raise ValueError("unknown lane %r (known: %s)"
                             % (lane, ", ".join(roles_mod.LANES)))
    if get_workspace_record(root, name) is not None:
        raise ValueError("workspace %r already exists" % (name,))
    if os.path.exists(workspace_path(root, name)):
        raise ValueError("workspace directory %r already exists"
                         % (workspace_path(root, name),))

    # -- teams: explicit, or one default team per lane ----------------
    raw_teams = spec.get("teams") or []
    teams = []
    team_ids = set()
    for raw in raw_teams:
        team_id = raw.get("team_id")
        if not isinstance(team_id, str) or not team_id.strip():
            raise ValueError("each team needs a non-empty 'team_id'")
        if team_id in team_ids:
            raise ValueError("duplicate team_id %r" % (team_id,))
        if raw.get("lane") not in roles_mod.LANES:
            raise ValueError("team %r has unknown lane %r"
                             % (team_id, raw.get("lane")))
        if raw.get("workstream_id") not in WORKSTREAMS:
            raise ValueError("team %r has unknown workstream_id %r"
                             % (team_id, raw.get("workstream_id")))
        if raw.get("parent_team_id") is not None and \
                raw.get("parent_team_id") not in team_ids:
            raise ValueError("team %r has unknown parent_team_id %r"
                             % (team_id, raw.get("parent_team_id")))
        team_ids.add(team_id)
        teams.append({
            "team_id": team_id,
            "name": raw.get("name") or team_id,
            "lane": raw["lane"],
            "workstream_id": raw["workstream_id"],
            "parent_team_id": raw.get("parent_team_id"),
            "lead_agent_id": raw.get("lead_agent_id"),
            "status": "active",
        })
    if not teams:
        for lane in lanes:
            team_id = "%s-%s" % (name, lane)
            team_ids.add(team_id)
            teams.append({
                "team_id": team_id,
                "name": team_id,
                "lane": lane,
                "workstream_id": "WORKFORCE",
                "parent_team_id": None,
                "lead_agent_id": None,
                "status": "active",
            })

    # -- members: worker must exist, be active, role must match ------
    raw_members = spec.get("members") or []
    members = []
    seen_workers = set()
    for raw in raw_members:
        worker_id = raw.get("worker_id")
        role_id = raw.get("role")
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValueError("each member needs a non-empty 'worker_id'")
        if worker_id in seen_workers:
            raise ValueError("duplicate member worker_id %r" % (worker_id,))
        seen_workers.add(worker_id)
        role = roles_mod.get_role(role_id)
        if role is None:
            raise ValueError("member %r has unknown role %r"
                             % (worker_id, role_id))
        worker = worker_lookup(worker_id)
        if worker is None:
            raise ValueError(
                "member %r is not a registered worker id" % (worker_id,))
        if worker["status"] != "active":
            raise ValueError("member %r is %s, not active"
                             % (worker_id, worker["status"]))
        if worker["role"] != role_id:
            raise ValueError(
                "member %r is registered with role %r, not %r"
                % (worker_id, worker["role"], role_id))
        team_id = raw.get("team_id")
        if team_id is None:
            # Default team: the team of the member's role lane.
            lane_teams = [t for t in teams if t["lane"] == role["lane"]]
            if not lane_teams:
                raise ValueError(
                    "member %r (role %r, lane %r) has no team: no team "
                    "for lane %r in this workspace"
                    % (worker_id, role_id, role["lane"], role["lane"]))
            team_id = lane_teams[0]["team_id"]
        elif team_id not in team_ids:
            raise ValueError("member %r assigned to unknown team %r"
                             % (worker_id, team_id))
        members.append({
            "worker_id": worker_id,
            "role": role_id,
            "team_id": team_id,
            "status": "active",
            "joined_at": now_iso,
            "expires_at": membership_mod.default_expiry(now_iso),
        })

    # -- clearances: worker must exist; name must be known ------------
    raw_clearances = spec.get("clearances") or []
    clearances = []
    for raw in raw_clearances:
        agent_id = raw.get("agent_id")
        clearance_name = raw.get("clearance")
        scope = raw.get("scope", "*")
        _validate_clearance_name(clearance_name)
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise ValueError("each clearance needs a non-empty 'agent_id'")
        if worker_lookup(agent_id) is None:
            raise ValueError(
                "clearance %r granted to unregistered worker %r"
                % (clearance_name, agent_id))
        if _is_team_clearance(clearance_name):
            team_id = clearance_name[len("lab.team."):]
            if team_id not in team_ids:
                raise ValueError(
                    "clearance %r names unknown team %r"
                    % (clearance_name, team_id))
            scope = team_id
        clearances.append({
            "agent_id": agent_id,
            "clearance": clearance_name,
            "scope": scope,
            "justification": raw.get("justification"),
            "granted_by": raw.get("granted_by") or created_by,
            "granted_at": now_iso,
            "expires_at": raw.get("expires_at"),
            "status": "active",
        })

    # -- create the layout ---------------------------------------------
    ws_path = workspace_path(root, name)
    os.makedirs(ws_path, exist_ok=False)
    os.makedirs(os.path.join(ws_path, "registry"), exist_ok=True)
    os.makedirs(os.path.join(ws_path, "inbox"), exist_ok=True)
    os.makedirs(os.path.join(ws_path, "outbox"), exist_ok=True)
    os.makedirs(os.path.join(ws_path, "shared"), exist_ok=True)
    for team in teams:
        os.makedirs(os.path.join(ws_path, "teams", team["team_id"]),
                    exist_ok=True)
    if kind == "review":
        # Review workspace: cases, issued findings, and the restricted
        # sub-workspace (review/sub/) requiring review.restricted.
        os.makedirs(os.path.join(ws_path, "cases"), exist_ok=True)
        os.makedirs(os.path.join(ws_path, "findings"), exist_ok=True)
        os.makedirs(os.path.join(ws_path, "sub"), exist_ok=True)
    # Append-only membership log (empty at creation).
    open(os.path.join(ws_path, "membership.jsonl"), "a",
         encoding="utf-8").close()

    # -- manifest -------------------------------------------------------
    manifest = {
        "name": name,
        "kind": kind,
        "lanes": list(lanes),
        "teams": teams,
        "members": members,
        "clearances": clearances,
        "created_at": now_iso,
        "created_by": created_by,
        "path": ws_path,
        "registry": registry_path_for(root),
        "sandbox": os.path.join(ws_path, "sandbox"),
    }
    manifest_path = os.path.join(ws_path, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, sort_keys=True)
        fh.write("\n")

    # -- wf_* tables: teams, memberships, clearances -------------------
    db = WorkforceDB(os.path.join(ws_path, "registry", "workforce.db"))
    for team in teams:
        db.add_team(team["team_id"], team["name"], team["lane"],
                    team["workstream_id"],
                    parent_team_id=team["parent_team_id"],
                    lead_agent_id=team["lead_agent_id"],
                    created_by=created_by, now=now_iso)
    for member in members:
        expires = membership_mod.default_expiry(now_iso)
        row = db.add_membership(member["team_id"], member["worker_id"],
                                role="member", granted_by=created_by,
                                expires_at=expires, status="active",
                                now=now_iso)
        membership_mod.append_log_entry(ws_path, {
            "event": "member_joined",
            "workspace": name,
            "team_id": member["team_id"],
            "agent_id": member["worker_id"],
            "role": "member",
            "granted_by": created_by,
            "granted_at": now_iso,
            "expires_at": expires,
            "membership_id": row["membership_id"],
        })
        # Team membership carries the per-team clearance.
        db.grant_clearance(
            member["worker_id"],
            clearance_mod.team_clearance(member["team_id"]),
            scope=member["team_id"], granted_by=created_by,
            expires_at=expires, now=now_iso)
    # lab.enter for lab members; review.enter/review.move come only
    # from explicit spec clearances (owner-granted).
    if kind == "lab":
        for member in members:
            db.grant_clearance(member["worker_id"],
                               clearance_mod.LAB_ENTER, scope="*",
                               granted_by=created_by, now=now_iso)
    for clr in clearances:
        db.grant_clearance(clr["agent_id"], clr["clearance"],
                           scope=clr["scope"], granted_by=clr["granted_by"],
                           justification=clr["justification"],
                           expires_at=clr["expires_at"], now=now_iso)

    # -- sandbox (one per workspace, created with it) ------------------
    sandbox_mod.init_sandbox(ws_path)

    # -- register in the JSON registry beside the root -----------------
    record = {
        "name": name,
        "kind": kind,
        "path": ws_path,
        "created_at": now_iso,
        "created_by": created_by,
    }
    register_workspace(root, record)
    return manifest
