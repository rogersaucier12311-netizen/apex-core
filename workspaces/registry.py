#!/usr/bin/env python3
"""Workspace registries: the JSON workspace index and the wf_* tables.

Two stores, two jobs (both modelled on the repo's existing patterns):

* The **workspace registry** is a JSON file that lives *beside* the
  workspaces root (``<root>.registry.json`` next to the ``<root>``
  directory). It maps workspace name -> workspace record (name, kind,
  path, created_at, created_by). It is the index of workspaces that
  exist. Duplicate names are refused here.

* The **workforce database** is one SQLite file per workspace at
  ``<workspace>/registry/workforce.db`` holding the four ``wf_*``
  tables from the persistent-workers research (worker D §4.3),
  modelled on the gateway registry's DDL style
  (``amacg/gateway/registry.py``) and the assets registry
  (``assets/registry.py``):

  - ``wf_teams`` — one row per team/sub-team.
  - ``wf_memberships`` — one row per membership *change* (append-only
    history; see below — this differs deliberately from the research
    DDL, see the note on ``wf_memberships``).
  - ``wf_clearances`` — one row per clearance grant, mirroring
    ``amacg_agent_permissions`` (default deny, no inheritance,
    revocation sticky and retained, short expiry on write access).
  - ``wf_movements`` — append-only record of review-worker entries
    into lab directories and into ``review/sub/``.

Deviation from the research DDL, recorded here and in the README:
the research DDL gives ``wf_memberships`` a
``UNIQUE (team_id, agent_id, status)`` constraint and updates the
row's status on leave. This package keeps membership history
append-only instead: leave inserts a NEW row (status ``left`` /
``removed``) and never edits a row in place, so the table is a
complete history and the current membership is the latest row per
(team, agent). The uniqueness rule is therefore enforced in code
(at most one ``active`` row per team+agent at any time) rather than
by that UNIQUE constraint.
"""

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone

SCHEMA_VERSION = "workforce-1"

WF_DDL = """
CREATE TABLE IF NOT EXISTS wf_teams (
    team_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    lane TEXT NOT NULL,
    workstream_id TEXT NOT NULL,
    parent_team_id TEXT REFERENCES wf_teams(team_id),
    lead_agent_id TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wf_memberships (
    membership_id TEXT PRIMARY KEY,
    team_id TEXT NOT NULL REFERENCES wf_teams(team_id),
    agent_id TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'member',
    status TEXT NOT NULL DEFAULT 'active',
    granted_by TEXT NOT NULL,
    granted_at TEXT NOT NULL,
    expires_at TEXT,
    left_at TEXT,
    left_reason TEXT
);
CREATE TABLE IF NOT EXISTS wf_clearances (
    clearance_id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    clearance TEXT NOT NULL,
    scope TEXT NOT NULL,
    justification TEXT,
    granted_by TEXT NOT NULL,
    granted_at TEXT NOT NULL,
    expires_at TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    revoked_at TEXT,
    revoked_by TEXT
);
CREATE TABLE IF NOT EXISTS wf_movements (
    movement_id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    from_workspace TEXT NOT NULL,
    to_workspace TEXT NOT NULL,
    team_id TEXT,
    case_id TEXT,
    purpose TEXT NOT NULL,
    entered_at TEXT NOT NULL,
    exited_at TEXT
);
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY, value TEXT NOT NULL
);
"""

MEMBERSHIP_STATUSES = ("active", "left", "removed")
CLEARANCE_STATUSES = ("active", "revoked")
TEAM_STATUSES = ("active", "dissolved")


def _now():
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------
# JSON workspace registry (beside the workspaces root)
# ---------------------------------------------------------------------

def registry_path_for(root):
    """Path of the JSON registry file beside the workspaces root."""
    root = os.path.abspath(root)
    return os.path.join(os.path.dirname(root),
                        os.path.basename(root) + ".registry.json")


def load_workspace_registry(root):
    """The workspace index as a dict name -> record ({} when absent)."""
    path = registry_path_for(root)
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("workspace registry %r is not a JSON object"
                         % (path,))
    return data


def save_workspace_registry(root, data):
    """Write the workspace index atomically (temp file + replace)."""
    path = registry_path_for(root)
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def register_workspace(root, record):
    """Add one workspace record to the JSON index.

    Raises ValueError on a duplicate name. Returns the record.
    """
    data = load_workspace_registry(root)
    if record["name"] in data:
        raise ValueError("workspace %r already exists" % (record["name"],))
    data[record["name"]] = record
    save_workspace_registry(root, data)
    return dict(record)


def get_workspace_record(root, name):
    """One workspace record from the JSON index, or None."""
    return load_workspace_registry(root).get(name)


def list_workspace_records(root):
    """All workspace records, ordered by name."""
    return [load_workspace_registry(root)[name]
            for name in sorted(load_workspace_registry(root))]


# ---------------------------------------------------------------------
# wf_* SQLite tables (one workforce.db per workspace)
# ---------------------------------------------------------------------

class WorkforceDB:
    """One workspace's wf_* tables, backed by one SQLite file."""

    def __init__(self, db_path):
        self.db_path = str(db_path)

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        conn.executescript(WF_DDL)
        conn.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES(?, ?)",
            ("schema_version", SCHEMA_VERSION))
        conn.commit()
        return conn

    def schema_version(self):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT value FROM schema_meta WHERE key='schema_version'"
            ).fetchone()
            return row["value"] if row else None
        finally:
            conn.close()

    # -- teams ---------------------------------------------------------

    def add_team(self, team_id, name, lane, workstream_id,
                 parent_team_id=None, lead_agent_id=None,
                 created_by="coordinator", now=None):
        """Insert one team row. Raises ValueError on a duplicate id
        or an unknown parent team."""
        now = now or _now()
        conn = self._connect()
        try:
            if parent_team_id is not None:
                parent = conn.execute(
                    "SELECT team_id FROM wf_teams WHERE team_id=?",
                    (parent_team_id,)).fetchone()
                if parent is None:
                    raise ValueError("unknown parent team %r"
                                     % (parent_team_id,))
            try:
                conn.execute(
                    """INSERT INTO wf_teams
                           (team_id, name, lane, workstream_id,
                            parent_team_id, lead_agent_id, status,
                            created_by, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)""",
                    (team_id, name, lane, workstream_id, parent_team_id,
                     lead_agent_id, created_by, now, now))
            except sqlite3.IntegrityError as exc:
                raise ValueError("team %r already exists" % (team_id,)
                                 ) from exc
            conn.commit()
        finally:
            conn.close()
        return self.get_team(team_id)

    def get_team(self, team_id):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM wf_teams WHERE team_id=?",
                (team_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_teams(self, status=None):
        sql = "SELECT * FROM wf_teams"
        params = []
        if status is not None:
            sql += " WHERE status=?"
            params.append(status)
        sql += " ORDER BY team_id"
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute(sql, params)]
        finally:
            conn.close()

    def dissolve_team(self, team_id, now=None):
        """Mark a team dissolved. The row is kept; the directory is
        retained as a read-only archive by the caller. Raises
        ValueError for an unknown team."""
        now = now or _now()
        conn = self._connect()
        try:
            cur = conn.execute(
                "UPDATE wf_teams SET status='dissolved', updated_at=? "
                "WHERE team_id=?", (now, team_id))
            conn.commit()
            if cur.rowcount == 0:
                raise ValueError("unknown team %r" % (team_id,))
        finally:
            conn.close()
        return self.get_team(team_id)

    # -- memberships (append-only) -------------------------------------

    def add_membership(self, team_id, agent_id, role="member",
                       granted_by="coordinator", expires_at=None,
                       status="active", left_reason=None, now=None):
        """Append one membership row (one row per membership change;
        rows are never edited in place). The current membership of a
        (team, agent) is its latest row, ordered by SQLite ``rowid``
        (insertion order) — NOT by ``granted_at``, because several
        changes can legitimately share one timestamp and a timestamp
        tie must never decide which row is current. Raises ValueError
        when the team does not exist, when joining while already
        active, or when leaving without an active membership."""
        now = now or _now()
        if status not in MEMBERSHIP_STATUSES:
            raise ValueError("unknown membership status %r" % (status,))
        conn = self._connect()
        try:
            team = conn.execute(
                "SELECT team_id FROM wf_teams WHERE team_id=?",
                (team_id,)).fetchone()
            if team is None:
                raise ValueError("unknown team %r" % (team_id,))
            latest = conn.execute(
                "SELECT status FROM wf_memberships "
                "WHERE team_id=? AND agent_id=? "
                "ORDER BY rowid DESC LIMIT 1",
                (team_id, agent_id)).fetchone()
            latest_status = latest["status"] if latest else None
            if status == "active" and latest_status == "active":
                raise ValueError("agent %r is already an active member "
                                 "of team %r" % (agent_id, team_id))
            if status in ("left", "removed") and latest_status != "active":
                raise ValueError("agent %r has no active membership in "
                                 "team %r to leave" % (agent_id, team_id))
            membership_id = uuid.uuid4().hex
            conn.execute(
                """INSERT INTO wf_memberships
                       (membership_id, team_id, agent_id, role, status,
                        granted_by, granted_at, expires_at, left_at,
                        left_reason)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (membership_id, team_id, agent_id, role, status,
                 granted_by, now, expires_at,
                 now if status in ("left", "removed") else None,
                 left_reason))
            conn.commit()
        finally:
            conn.close()
        return self.get_membership(membership_id)

    def get_membership(self, membership_id):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM wf_memberships WHERE membership_id=?",
                (membership_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def current_membership(self, team_id, agent_id):
        """The latest membership row for a (team, agent), or None."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM wf_memberships "
                "WHERE team_id=? AND agent_id=? "
                "ORDER BY rowid DESC LIMIT 1",
                (team_id, agent_id)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_memberships(self, team_id=None, agent_id=None):
        sql = "SELECT * FROM wf_memberships"
        where, params = [], []
        if team_id is not None:
            where.append("team_id=?")
            params.append(team_id)
        if agent_id is not None:
            where.append("agent_id=?")
            params.append(agent_id)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY rowid"
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute(sql, params)]
        finally:
            conn.close()

    # -- clearances ------------------------------------------------------

    def grant_clearance(self, agent_id, clearance, scope, granted_by,
                        justification=None, expires_at=None, now=None):
        """Grant (or re-grant) a clearance. Upserts the active grant
        row for (agent, clearance, scope); a revoked row for the same
        triple is superseded by the new active row. Returns the row."""
        now = now or _now()
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT clearance_id FROM wf_clearances "
                "WHERE agent_id=? AND clearance=? AND scope=? "
                "ORDER BY granted_at DESC LIMIT 1",
                (agent_id, clearance, scope)).fetchone()
            if row is not None:
                conn.execute(
                    """UPDATE wf_clearances SET status='active',
                           justification=?, granted_by=?, granted_at=?,
                           expires_at=?, revoked_at=NULL, revoked_by=NULL
                       WHERE clearance_id=?""",
                    (justification, granted_by, now, expires_at,
                     row["clearance_id"]))
                clearance_id = row["clearance_id"]
            else:
                clearance_id = uuid.uuid4().hex
                conn.execute(
                    """INSERT INTO wf_clearances
                           (clearance_id, agent_id, clearance, scope,
                            justification, granted_by, granted_at,
                            expires_at, status, revoked_at, revoked_by)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', NULL,
                               NULL)""",
                    (clearance_id, agent_id, clearance, scope,
                     justification, granted_by, now, expires_at))
            conn.commit()
        finally:
            conn.close()
        return self.get_clearance(clearance_id)

    def get_clearance(self, clearance_id):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM wf_clearances WHERE clearance_id=?",
                (clearance_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def revoke_clearance(self, agent_id, clearance, scope, revoked_by,
                         now=None):
        """Revoke a clearance grant. The row is kept with status
        ``revoked`` (sticky, retained — never deleted). Returns True
        when a row was revoked, False when no such grant existed."""
        now = now or _now()
        conn = self._connect()
        try:
            cur = conn.execute(
                """UPDATE wf_clearances SET status='revoked',
                       revoked_at=?, revoked_by=?
                   WHERE agent_id=? AND clearance=? AND scope=?
                       AND status='active'""",
                (now, revoked_by, agent_id, clearance, scope))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def list_clearances(self, agent_id=None, status=None):
        sql = "SELECT * FROM wf_clearances"
        where, params = [], []
        if agent_id is not None:
            where.append("agent_id=?")
            params.append(agent_id)
        if status is not None:
            where.append("status=?")
            params.append(status)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY granted_at, clearance_id"
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute(sql, params)]
        finally:
            conn.close()

    # -- movements (append-only) ----------------------------------------

    def record_movement(self, agent_id, from_workspace, to_workspace,
                        purpose, team_id=None, case_id=None, now=None):
        """Append one movement row. Returns the row."""
        now = now or _now()
        movement_id = uuid.uuid4().hex
        conn = self._connect()
        try:
            conn.execute(
                """INSERT INTO wf_movements
                       (movement_id, agent_id, from_workspace,
                        to_workspace, team_id, case_id, purpose,
                        entered_at, exited_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)""",
                (movement_id, agent_id, from_workspace, to_workspace,
                 team_id, case_id, purpose, now))
            conn.commit()
        finally:
            conn.close()
        return self.get_movement(movement_id)

    def get_movement(self, movement_id):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM wf_movements WHERE movement_id=?",
                (movement_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_movements(self, agent_id=None):
        sql = "SELECT * FROM wf_movements"
        params = []
        if agent_id is not None:
            sql += " WHERE agent_id=?"
            params.append(agent_id)
        sql += " ORDER BY entered_at, movement_id"
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute(sql, params)]
        finally:
            conn.close()
