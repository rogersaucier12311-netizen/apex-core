#!/usr/bin/env python3
"""Asset registry — SQLite-backed store of assets, proposals, activations.

Schema ``assets-1`` (versioned in ``schema_meta``). One SQLite file,
created on demand at the path given to :class:`Registry`. Stdlib only.

An asset is::

    id, name, kind, capabilities, cost, health, status

* ``kind`` — one of ``router`` / ``executor`` / ``verifier`` /
  ``researcher`` / ``tool``.
* ``capabilities`` — a list of ``{"capability": str, "level": 0..1}``,
  stored as JSON. An asset declares ONLY what is listed here; the
  profiler never invents a capability an asset does not declare.
* ``cost`` — a per-use figure (``cost_value``) plus its unit
  (``cost_unit``, e.g. ``"usd/call"``). Optional; unknown cost sorts
  after known cost in best-fit tie-breaking.
* ``health`` — ``last_ok_at_ms``, ``consecutive_failures``,
  ``circuit_state`` (``closed`` / ``open`` / ``half-open``).
  Circuit rule mirrors ``router-cascade/router_cascade/health.py``
  (same corpus source — Circuit Breaker atom
  ``atom_b0a6de309c024d77``: "After 5 failures -> Open circuit"):
  5 consecutive failures open the circuit; after a 60 s cooldown it
  moves to half-open and one probe is allowed; probe success closes
  it, probe failure re-opens it. A failed (circuit-open) asset is
  never ranked best-fit while open.
* ``status`` — ``active`` / ``standby`` / ``retired``. Only ``active``
  assets are eligible for best-fit.

Proposals and activations are stored in the same file so the CLI can
look a proposal up by id and so every activation is traceable to the
proposal (and through it to the triggering continuity event) that
authorized it. Activation without a proposal is refused — see
``triggers.activate``.
"""

import json
import sqlite3
import time
import uuid

SCHEMA_VERSION = "assets-1"

KINDS = ("router", "executor", "verifier", "researcher", "tool")
STATUSES = ("active", "standby", "retired")
CIRCUIT_STATES = ("closed", "open", "half-open")

FAILURE_OPEN_THRESHOLD = 5
OPEN_COOLDOWN_S = 60
STALE_AFTER_S = 3600


def _now_ms():
    return int(time.time() * 1000)


def _validate_capabilities(capabilities):
    """Validate and normalise a capabilities list.

    Returns a list of ``{"capability": str, "level": float}`` with
    levels in [0, 1]. Raises ValueError on anything malformed.
    Duplicate capability names are rejected — one declared level per
    capability, so a profile can never be ambiguous.
    """
    if not isinstance(capabilities, list):
        raise ValueError("capabilities must be a list, got %r"
                         % type(capabilities).__name__)
    seen = set()
    out = []
    for entry in capabilities:
        if not isinstance(entry, dict):
            raise ValueError("capability entry must be an object, got %r"
                             % (entry,))
        name = entry.get("capability")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("capability entry needs a non-empty "
                             "'capability' string, got %r" % (entry,))
        if name in seen:
            raise ValueError("duplicate capability %r" % name)
        seen.add(name)
        if "level" not in entry:
            raise ValueError("capability %r needs a 'level'" % name)
        level = entry["level"]
        if isinstance(level, bool) or not isinstance(level, (int, float)):
            raise ValueError("capability %r level must be a number, got %r"
                             % (name, level))
        if not 0.0 <= float(level) <= 1.0:
            raise ValueError("capability %r level out of range [0, 1]: %r"
                             % (name, level))
        out.append({"capability": name, "level": float(level)})
    return out


def _validate_cost(cost_value, cost_unit):
    if cost_value is None:
        return None, None
    if isinstance(cost_value, bool) or not isinstance(cost_value, (int, float)):
        raise ValueError("cost_value must be a number, got %r" % (cost_value,))
    if float(cost_value) < 0:
        raise ValueError("cost_value must be >= 0, got %r" % (cost_value,))
    if cost_unit is not None and (not isinstance(cost_unit, str)
                                  or not cost_unit.strip()):
        raise ValueError("cost_unit must be a non-empty string when given")
    return float(cost_value), cost_unit


class Registry:
    """One asset registry, backed by one SQLite file."""

    def __init__(self, db_path):
        self.db_path = str(db_path)

    # -- connection / schema ------------------------------------------

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS assets (
                   id TEXT PRIMARY KEY,
                   name TEXT NOT NULL,
                   kind TEXT NOT NULL,
                   capabilities TEXT NOT NULL DEFAULT '[]',
                   cost_value REAL,
                   cost_unit TEXT,
                   status TEXT NOT NULL DEFAULT 'standby',
                   last_ok_at_ms INTEGER,
                   consecutive_failures INTEGER NOT NULL DEFAULT 0,
                   circuit_state TEXT NOT NULL DEFAULT 'closed',
                   opened_at_ms INTEGER,
                   total_calls INTEGER NOT NULL DEFAULT 0,
                   total_failures INTEGER NOT NULL DEFAULT 0,
                   created_at_ms INTEGER NOT NULL,
                   updated_at_ms INTEGER NOT NULL
               )""")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS proposals (
                   id TEXT PRIMARY KEY,
                   event_id TEXT,
                   event_kind TEXT NOT NULL,
                   asset_id TEXT NOT NULL,
                   task_id TEXT,
                   reason TEXT NOT NULL,
                   status TEXT NOT NULL DEFAULT 'proposed',
                   created_at_ms INTEGER NOT NULL
               )""")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS activations (
                   id TEXT PRIMARY KEY,
                   proposal_id TEXT NOT NULL,
                   asset_id TEXT NOT NULL,
                   task_id TEXT,
                   actor TEXT NOT NULL,
                   activated_at_ms INTEGER NOT NULL,
                   reason TEXT
               )""")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS schema_meta (
                   key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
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

    # -- asset CRUD ----------------------------------------------------

    def register(self, asset_id, name, kind, capabilities=(),
                 cost_value=None, cost_unit=None, status="standby",
                 now_ms=None):
        """Create a new asset. Raises ValueError on a duplicate id or
        any invalid field. New assets start in ``standby`` unless a
        status is given — registration alone never makes an asset
        eligible for best-fit; that takes an explicit status change.
        """
        if not isinstance(asset_id, str) or not asset_id.strip():
            raise ValueError("asset id must be a non-empty string")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("asset name must be a non-empty string")
        if kind not in KINDS:
            raise ValueError("unknown kind %r (known: %s)"
                             % (kind, ", ".join(KINDS)))
        if status not in STATUSES:
            raise ValueError("unknown status %r (known: %s)"
                             % (status, ", ".join(STATUSES)))
        caps = _validate_capabilities(list(capabilities))
        cost_value, cost_unit = _validate_cost(cost_value, cost_unit)
        now = now_ms if now_ms is not None else _now_ms()
        conn = self._connect()
        try:
            try:
                conn.execute(
                    """INSERT INTO assets
                           (id, name, kind, capabilities, cost_value,
                            cost_unit, status, last_ok_at_ms,
                            consecutive_failures, circuit_state, opened_at_ms,
                            total_calls, total_failures,
                            created_at_ms, updated_at_ms)
                       VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0, 'closed', NULL,
                               0, 0, ?, ?)""",
                    (asset_id, name, kind, json.dumps(caps), cost_value,
                     cost_unit, status, now, now))
            except sqlite3.IntegrityError:
                raise ValueError("asset %r already registered" % asset_id)
            conn.commit()
        finally:
            conn.close()
        return self.get_asset(asset_id)

    def update_asset(self, asset_id, name=None, kind=None,
                     capabilities=None, cost_value="__unset__",
                     cost_unit="__unset__", now_ms=None):
        """Update mutable asset fields. Only the fields given change.
        Raises ValueError when the asset does not exist.
        """
        updates = {}
        if name is not None:
            if not isinstance(name, str) or not name.strip():
                raise ValueError("asset name must be a non-empty string")
            updates["name"] = name
        if kind is not None:
            if kind not in KINDS:
                raise ValueError("unknown kind %r" % (kind,))
            updates["kind"] = kind
        if capabilities is not None:
            updates["capabilities"] = json.dumps(
                _validate_capabilities(list(capabilities)))
        if cost_value != "__unset__" or cost_unit != "__unset__":
            current = self.get_asset(asset_id)
            if current is None:
                raise ValueError("unknown asset %r" % asset_id)
            new_value = (current["cost_value"] if cost_value == "__unset__"
                         else cost_value)
            new_unit = (current["cost_unit"] if cost_unit == "__unset__"
                        else cost_unit)
            new_value, new_unit = _validate_cost(new_value, new_unit)
            updates["cost_value"] = new_value
            updates["cost_unit"] = new_unit
        if not updates:
            asset = self.get_asset(asset_id)
            if asset is None:
                raise ValueError("unknown asset %r" % asset_id)
            return asset
        now = now_ms if now_ms is not None else _now_ms()
        updates["updated_at_ms"] = now
        conn = self._connect()
        try:
            rowcount = conn.execute(
                "UPDATE assets SET %s WHERE id=?"
                % ", ".join("%s=?" % k for k in updates),
                (*updates.values(), asset_id)).rowcount
            conn.commit()
        finally:
            conn.close()
        if rowcount == 0:
            raise ValueError("unknown asset %r" % asset_id)
        return self.get_asset(asset_id)

    def set_status(self, asset_id, status, now_ms=None):
        """Set an asset's status (active/standby/retired)."""
        if status not in STATUSES:
            raise ValueError("unknown status %r (known: %s)"
                             % (status, ", ".join(STATUSES)))
        now = now_ms if now_ms is not None else _now_ms()
        conn = self._connect()
        try:
            rowcount = conn.execute(
                "UPDATE assets SET status=?, updated_at_ms=? WHERE id=?",
                (status, now, asset_id)).rowcount
            conn.commit()
        finally:
            conn.close()
        if rowcount == 0:
            raise ValueError("unknown asset %r" % asset_id)
        return self.get_asset(asset_id)

    def get_asset(self, asset_id):
        """One asset as a dict, or None when not registered."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
            return self._row_to_asset(row) if row else None
        finally:
            conn.close()

    def list_assets(self, status=None, kind=None):
        """All assets, optionally filtered by status and/or kind,
        ordered by id for deterministic output."""
        if status is not None and status not in STATUSES:
            raise ValueError("unknown status %r" % (status,))
        if kind is not None and kind not in KINDS:
            raise ValueError("unknown kind %r" % (kind,))
        where, params = [], []
        if status is not None:
            where.append("status=?")
            params.append(status)
        if kind is not None:
            where.append("kind=?")
            params.append(kind)
        sql = "SELECT * FROM assets"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id"
        conn = self._connect()
        try:
            return [self._row_to_asset(r) for r in conn.execute(sql, params)]
        finally:
            conn.close()

    @staticmethod
    def _row_to_asset(row):
        asset = dict(row)
        asset["capabilities"] = json.loads(asset["capabilities"])
        return asset

    # -- health / circuit breaker --------------------------------------

    def record_heartbeat(self, asset_id, ok, now_ms=None):
        """Record one health outcome for an asset.

        Success: reset consecutive failures, close the circuit, stamp
        ``last_ok_at_ms``. Failure: bump failures; the circuit opens
        at 5 consecutive failures (``FAILURE_OPEN_THRESHOLD``). A
        failure while half-open re-opens the circuit (the probe
        failed). Raises ValueError for an unknown asset.
        """
        now = now_ms if now_ms is not None else _now_ms()
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT consecutive_failures, circuit_state FROM assets "
                "WHERE id=?", (asset_id,)).fetchone()
            if row is None:
                raise ValueError("unknown asset %r" % asset_id)
            if ok:
                conn.execute(
                    """UPDATE assets SET
                           last_ok_at_ms=?,
                           consecutive_failures=0,
                           circuit_state='closed',
                           opened_at_ms=NULL,
                           total_calls=total_calls+1,
                           updated_at_ms=?
                       WHERE id=?""",
                    (now, now, asset_id))
            else:
                failures = row["consecutive_failures"] + 1
                state = ("open" if failures >= FAILURE_OPEN_THRESHOLD
                         else "closed")
                conn.execute(
                    """UPDATE assets SET
                           consecutive_failures=?,
                           circuit_state=?,
                           opened_at_ms=CASE WHEN ?='open' THEN ?
                                             ELSE opened_at_ms END,
                           total_calls=total_calls+1,
                           total_failures=total_failures+1,
                           updated_at_ms=?
                       WHERE id=?""",
                    (failures, state, state, now, now, asset_id))
            conn.commit()
        finally:
            conn.close()
        return self.get_asset(asset_id)

    def is_healthy(self, asset_id, now_ms=None):
        """(healthy, reason) for one asset.

        Mirrors the router-cascade health rule: "circuit open" and
        "stale with failures" are not healthy; "ok", "unknown (never
        observed)", "stale (clean record)" and "half-open probe" are.
        An open circuit past its 60 s cooldown moves to half-open and
        the probe is allowed exactly once. Unknown assets raise
        ValueError.
        """
        now = now_ms if now_ms is not None else _now_ms()
        asset = self.get_asset(asset_id)
        if asset is None:
            raise ValueError("unknown asset %r" % asset_id)
        state = asset["circuit_state"]
        if state == "open":
            opened = asset["opened_at_ms"] or 0
            if now - opened >= OPEN_COOLDOWN_S * 1000:
                conn = self._connect()
                try:
                    conn.execute(
                        "UPDATE assets SET circuit_state='half-open', "
                        "updated_at_ms=? WHERE id=?", (now, asset_id))
                    conn.commit()
                finally:
                    conn.close()
                return True, "half-open probe"
            return False, "circuit open"
        if state == "half-open":
            return True, "half-open probe"
        last_ok = asset["last_ok_at_ms"]
        failures = asset["consecutive_failures"]
        if last_ok is None:
            return True, "unknown (never observed)"
        if now - last_ok > STALE_AFTER_S * 1000:
            if failures > 0:
                return False, "stale with failures"
            return True, "stale (clean record)"
        return True, "ok"

    # -- proposals ------------------------------------------------------

    def create_proposal(self, event_id, event_kind, asset_id, task_id,
                        reason, now_ms=None):
        """Store a proposal. Returns the proposal dict. The proposal
        id is a fresh uuid4 hex; the triggering event id is carried so
        the proposal is traceable back to its continuity event."""
        proposal_id = uuid.uuid4().hex
        now = now_ms if now_ms is not None else _now_ms()
        conn = self._connect()
        try:
            conn.execute(
                """INSERT INTO proposals
                       (id, event_id, event_kind, asset_id, task_id,
                        reason, status, created_at_ms)
                   VALUES (?, ?, ?, ?, ?, ?, 'proposed', ?)""",
                (proposal_id, event_id, event_kind, asset_id, task_id,
                 reason, now))
            conn.commit()
        finally:
            conn.close()
        return self.get_proposal(proposal_id)

    def get_proposal(self, proposal_id):
        """One proposal as a dict, or None when unknown."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM proposals WHERE id=?",
                (proposal_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_proposals(self, status=None):
        """All proposals, optionally filtered by status
        (``proposed`` / ``activated``), newest first."""
        sql = "SELECT * FROM proposals"
        params = []
        if status is not None:
            if status not in ("proposed", "activated"):
                raise ValueError("unknown proposal status %r" % (status,))
            sql += " WHERE status=?"
            params.append(status)
        sql += " ORDER BY created_at_ms DESC, id"
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute(sql, params)]
        finally:
            conn.close()

    # -- activations ----------------------------------------------------

    def record_activation(self, proposal_id, asset_id, task_id, actor,
                          reason=None, now_ms=None):
        """Record an activation row. Called only by
        ``triggers.activate`` after it has verified the proposal.
        Returns the activation dict."""
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("activation needs a non-empty actor name")
        activation_id = uuid.uuid4().hex
        now = now_ms if now_ms is not None else _now_ms()
        conn = self._connect()
        try:
            conn.execute(
                """INSERT INTO activations
                       (id, proposal_id, asset_id, task_id, actor,
                        activated_at_ms, reason)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (activation_id, proposal_id, asset_id, task_id, actor,
                 now, reason))
            conn.execute(
                "UPDATE proposals SET status='activated' WHERE id=?",
                (proposal_id,))
            conn.commit()
        finally:
            conn.close()
        return self.get_activation(activation_id)

    def get_activation(self, activation_id):
        """One activation as a dict, or None when unknown."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM activations WHERE id=?",
                (activation_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_activations(self, asset_id=None):
        """All activations, optionally for one asset, newest first."""
        sql = "SELECT * FROM activations"
        params = []
        if asset_id is not None:
            sql += " WHERE asset_id=?"
            params.append(asset_id)
        sql += " ORDER BY activated_at_ms DESC, id"
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute(sql, params)]
        finally:
            conn.close()
