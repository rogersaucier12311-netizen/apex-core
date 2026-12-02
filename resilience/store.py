"""SQLite persistence for the resilience layer (G2).

Two tables, in a file of the caller's choosing (default
``state/resilience.db`` next to the calibration store — a SEPARATE
file from the ledger, so a resilience write can never block a ledger
write):

* ``circuit_breakers`` — one row per candidate: state
  (closed/open/half-open), consecutive failures, opened_at. This is
  how a breaker survives a process restart: a candidate that was
  failing before the restart is still open after it.
* ``resilience_events`` — an append-only mirror of the structured
  events the runner emits (attempt, timeout, retry, breaker
  transition). Same event shape as the JSON log; the digest reads
  this table when the log file is absent, and the log file when the
  table is absent.

Connection discipline follows the rest of the build: WAL,
``synchronous=NORMAL``, 30 s busy timeout, ``foreign_keys=ON``.
``connect()`` is the single factory.
"""

import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS circuit_breakers(
  candidate TEXT PRIMARY KEY,
  state TEXT NOT NULL,
  consecutive_failures INTEGER NOT NULL DEFAULT 0,
  opened_at REAL,
  updated_at_ms INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS resilience_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  candidate TEXT NOT NULL,
  operation TEXT NOT NULL,
  level TEXT NOT NULL,
  event TEXT NOT NULL,
  fields_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_res_events_ts
  ON resilience_events(ts);
CREATE INDEX IF NOT EXISTS idx_res_events_candidate
  ON resilience_events(candidate, ts);
"""


def connect(db_path):
    """Single connection factory (WAL, NORMAL, 30 s busy timeout)."""
    conn = sqlite3.connect(db_path, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def initialize(db_path):
    with connect(db_path):
        pass


class SqliteBreakerStore:
    """Persist a :class:`resilience.CircuitBreaker` per candidate.

    ``opened_at`` is stored as monotonic seconds, which is only
    meaningful inside one process boot — so on load, an ``open``
    breaker whose ``opened_at`` predates this boot is treated as
    open with ``opened_at`` reset to boot time (it still has to
    serve its probe interval before half-opening). The conservative
    direction is kept: a restart never silently closes a breaker.
    """

    def __init__(self, db_path):
        self.db_path = db_path
        self._boot = time.monotonic()
        initialize(db_path)

    def save(self, candidate, state):
        with connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO circuit_breakers VALUES(?,?,?,?,?) "
                "ON CONFLICT(candidate) DO UPDATE SET "
                "state=excluded.state, "
                "consecutive_failures=excluded.consecutive_failures, "
                "opened_at=excluded.opened_at, "
                "updated_at_ms=excluded.updated_at_ms",
                (candidate, state["state"],
                 state["consecutive_failures"], state["opened_at"],
                 int(time.time() * 1000)))

    def load(self, candidate):
        with connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT state, consecutive_failures, opened_at "
                "FROM circuit_breakers WHERE candidate=?",
                (candidate,)).fetchone()
        if row is None:
            return None
        state, failures, opened_at = row
        if state == "open" and opened_at is not None:
            # Monotonic clocks reset on reboot; the stored value is
            # from a previous boot. Keep it open, restart the probe
            # interval from now.
            opened_at = self._boot
        return {"state": state, "consecutive_failures": failures,
                "opened_at": opened_at}


def log_event(db_path, event):
    """Append one runner event dict (see ``resilience._event``)."""
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO resilience_events"
            "(ts, candidate, operation, level, event, fields_json) "
            "VALUES(?,?,?,?,?,?)",
            (event["timestamp"],
             event["fields"].get("candidate", ""),
             event["fields"].get("operation", ""),
             event["level"], event["event"],
             json.dumps(event["fields"], sort_keys=True)))


def list_events(db_path, since_ts=None, candidate=None, limit=500):
    """Newest-first event rows (dicts)."""
    query = ("SELECT ts, candidate, operation, level, event, "
             "fields_json FROM resilience_events")
    clauses, params = [], []
    if since_ts is not None:
        clauses.append("ts >= ?")
        params.append(since_ts)
    if candidate is not None:
        clauses.append("candidate = ?")
        params.append(candidate)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with connect(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
    return [{"timestamp": r[0], "candidate": r[1], "operation": r[2],
             "level": r[3], "event": r[4],
             "fields": json.loads(r[5])} for r in rows]
