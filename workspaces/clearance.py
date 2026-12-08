#!/usr/bin/env python3
"""Clearance checks for AGIOS workspaces — default deny.

This is the workspace form of the gateway registry's authorization
rule (``amacg/gateway/registry.py::check_permission``): a check
returns True only when an explicit, active, unexpired, unrevoked
grant row exists for that exact (agent, clearance, scope). Unknown
agent, unknown clearance, expired grant, revoked grant, or a missing
table all deny. Checks never raise for a missing table and never
mutate anything.

Clearance names (research worker D §4.3):

* ``lab.enter`` — may work in a lab workspace on an assigned task.
* ``lab.team.<team-id>`` — member of a specific team (read+write its
  directory). Granted on join, revoked on leave.
* ``review.enter`` — may enter a review workspace and take cases
  (owner only).
* ``review.restricted`` — may enter ``review/sub/`` (owner only, per
  worker, with recorded justification).
* ``review.move`` — may read lab team directories, read-only, for
  review purposes (bundled with ``review.enter`` but recorded as a
  separate row — no inheritance).

Rules inherited from the gateway design: default deny; no
inheritance between clearances or scopes; owner-only grants, no
self-grant; short expiry for write access (7-day default);
revocation sticky and retained, effective immediately (no permission
cache); clearance is not a capability and does not prove competence.
"""

import sqlite3
from datetime import datetime, timezone

from .registry import WorkforceDB

# Recommended default expiry for write access (research §4.3 rule 4,
# gateway design §2.3): 7 days.
WRITE_EXPIRY_DAYS = 7

LAB_ENTER = "lab.enter"
REVIEW_ENTER = "review.enter"
REVIEW_RESTRICTED = "review.restricted"
REVIEW_MOVE = "review.move"


def team_clearance(team_id):
    """The per-team clearance name for a team id."""
    return "lab.team.%s" % (team_id,)


def _parse_time(value):
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def check_clearance(db, agent_id, clearance, scope="*", now=None):
    """Default-deny clearance check.

    ``db`` is a :class:`workspaces.registry.WorkforceDB` (or a path
    to its SQLite file). Returns True only when an active grant row
    exists for the exact (agent, clearance, scope) and the grant has
    not expired. A missing table, an unknown agent, or any error
    fails closed (False). Read-only; never raises for a missing
    table.
    """
    if isinstance(db, (str, bytes)):
        db = WorkforceDB(db)
    now_dt = _parse_time(now) if isinstance(now, str) else now
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)
    try:
        conn = db._connect()
    except sqlite3.Error:
        return False
    try:
        try:
            rows = conn.execute(
                "SELECT status, expires_at FROM wf_clearances "
                "WHERE agent_id=? AND clearance=? AND scope=?",
                (agent_id, clearance, scope)).fetchall()
        except sqlite3.OperationalError:
            # Missing table (or other schema problem): fail closed.
            return False
        for row in rows:
            if row["status"] != "active":
                continue
            expires = _parse_time(row["expires_at"])
            if expires is not None and now_dt >= expires:
                continue
            return True
        return False
    finally:
        conn.close()


def can_enter_lab(db, agent_id, now=None):
    """May this agent work in a lab workspace at all?"""
    return check_clearance(db, agent_id, LAB_ENTER, scope="*", now=now)


def can_work_in_team(db, agent_id, team_id, now=None):
    """May this agent read+write a specific team's directory?

    Requires the per-team clearance; ``lab.enter`` alone is not
    enough (no inheritance).
    """
    return check_clearance(db, agent_id, team_clearance(team_id),
                           scope=team_id, now=now)


def can_enter_review(db, agent_id, now=None):
    """May this agent enter a review workspace and take cases?"""
    return check_clearance(db, agent_id, REVIEW_ENTER, scope="*",
                           now=now)


def can_enter_restricted(db, agent_id, now=None):
    """May this agent enter ``review/sub/``? Requires the separate
    ``review.restricted`` clearance on top of ``review.enter``."""
    return (check_clearance(db, agent_id, REVIEW_ENTER, scope="*",
                            now=now)
            and check_clearance(db, agent_id, REVIEW_RESTRICTED,
                                scope="*", now=now))


def can_move_into_lab(db, agent_id, now=None):
    """May this reviewer read lab team directories (read-only)?"""
    return check_clearance(db, agent_id, REVIEW_MOVE, scope="*",
                           now=now)
