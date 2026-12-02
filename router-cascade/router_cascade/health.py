#!/usr/bin/env python3
"""Per-candidate health table + circuit breaker (C3, G2).

One SQLite table per candidate: ``last_ok_at`` (ms epoch of the last
successful call), ``consecutive_failures``, ``circuit_state``
(``closed`` / ``open`` / ``half-open``), plus totals. The router
filters to healthy+capable candidates BEFORE scoring — a candidate
that is failing never gets to win on points.

Thresholds (constants below; reasoned, not fitted — no health history
exists yet to fit them against):

- ``FAILURE_OPEN_THRESHOLD = 5`` — five consecutive failures open the
  circuit. Taken from the corpus itself: the Circuit Breaker atom
  (``atom_b0a6de309c024d77``) says "After 5 failures -> Open circuit".
- ``OPEN_COOLDOWN_S = 60`` — after 60 s open, the circuit moves to
  half-open and one probe attempt is allowed. Probe success closes it;
  probe failure re-opens it (cooldown restarts).
- ``STALE_AFTER_S = 3600`` (1 h) — a candidate whose last success is
  older than this is *stale*. Staleness alone does NOT exclude a
  candidate with a clean record (consecutive_failures == 0): in a
  local/batch system with no background heartbeat, treating every
  quiet candidate as unhealthy would deadlock routing — nothing could
  ever be chosen on a cold start, and a candidate that succeeded
  yesterday is not evidence of failure. Staleness is therefore
  surfaced in the filter report (``stale: true``) and only *excludes*
  a candidate when it also has a failure history
  (``consecutive_failures > 0``) or has never succeeded at all. This
  is a deliberate deviation from the research report's stricter
  "stale counts as unhealthy" — recorded here so a later heartbeat
  job (G3) can tighten it once live heartbeats exist.

A candidate with no health row at all (never observed) is eligible:
cold start must be possible, and "no evidence of failure" is not
failure. The first real outcome then creates its row.

Health is *live* in the only sense available here: ``last_ok_at`` is
written by real call outcomes inside the cascade (``record_success`` /
``record_failure`` after every attempt), never by a stored guess.
``now_ms`` is injectable on every call so tests can control time
without sleeping.
"""

import sqlite3
import time

FAILURE_OPEN_THRESHOLD = 5
OPEN_COOLDOWN_S = 60
STALE_AFTER_S = 3600

HEALTH_VERSION = "router-cascade-health/1.0"


def _now_ms():
    return int(time.time() * 1000)


def connect(db_path):
    """Single connection factory: WAL, synchronous FULL, 30 s timeout."""
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS candidate_health (
               candidate TEXT PRIMARY KEY,
               last_ok_at_ms INTEGER,
               consecutive_failures INTEGER NOT NULL DEFAULT 0,
               circuit_state TEXT NOT NULL DEFAULT 'closed',
               opened_at_ms INTEGER,
               total_calls INTEGER NOT NULL DEFAULT 0,
               total_failures INTEGER NOT NULL DEFAULT 0,
               updated_at_ms INTEGER NOT NULL
           )""")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS schema_meta (
               key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
    conn.execute(
        "INSERT OR REPLACE INTO schema_meta(key, value) VALUES(?, ?)",
        ("schema_version", HEALTH_VERSION))
    conn.commit()
    return conn


def record_success(db_path, candidate, now_ms=None):
    """A call succeeded: reset failures, close the circuit, stamp ok."""
    now = now_ms if now_ms is not None else _now_ms()
    conn = connect(db_path)
    try:
        conn.execute(
            """INSERT INTO candidate_health
                   (candidate, last_ok_at_ms, consecutive_failures,
                    circuit_state, opened_at_ms, total_calls,
                    total_failures, updated_at_ms)
               VALUES (?, ?, 0, 'closed', NULL, 1, 0, ?)
               ON CONFLICT(candidate) DO UPDATE SET
                   last_ok_at_ms=excluded.last_ok_at_ms,
                   consecutive_failures=0,
                   circuit_state='closed',
                   opened_at_ms=NULL,
                   total_calls=total_calls+1,
                   updated_at_ms=excluded.updated_at_ms""",
            (candidate, now, now))
        conn.commit()
    finally:
        conn.close()


def record_failure(db_path, candidate, now_ms=None):
    """A call failed: bump failures; open the circuit at the threshold.

    A failure while half-open re-opens the circuit (the probe failed).
    """
    now = now_ms if now_ms is not None else _now_ms()
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT consecutive_failures, circuit_state FROM candidate_health"
            " WHERE candidate=?", (candidate,)).fetchone()
        if row is None:
            failures = 1
            state = "open" if failures >= FAILURE_OPEN_THRESHOLD else "closed"
            conn.execute(
                """INSERT INTO candidate_health
                       (candidate, last_ok_at_ms, consecutive_failures,
                        circuit_state, opened_at_ms, total_calls,
                        total_failures, updated_at_ms)
                   VALUES (?, NULL, ?, ?, ?, 1, 1, ?)""",
                (candidate, failures, state,
                 now if state == "open" else None, now))
        else:
            failures = row["consecutive_failures"] + 1
            state = "open" if failures >= FAILURE_OPEN_THRESHOLD else "closed"
            conn.execute(
                """UPDATE candidate_health SET
                       consecutive_failures=?,
                       circuit_state=?,
                       opened_at_ms=CASE WHEN ?='open' THEN ? ELSE opened_at_ms END,
                       total_calls=total_calls+1,
                       total_failures=total_failures+1,
                       updated_at_ms=?
                   WHERE candidate=?""",
                (failures, state, state, now, now, candidate))
        conn.commit()
    finally:
        conn.close()


def get_health(db_path, candidate):
    """One candidate's health row as a dict, or None when never seen."""
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM candidate_health WHERE candidate=?",
            (candidate,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def all_health(db_path):
    """Every health row, as a list of dicts ordered by candidate."""
    conn = connect(db_path)
    try:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM candidate_health ORDER BY candidate").fetchall()]
    finally:
        conn.close()


def is_healthy(db_path, candidate, now_ms=None):
    """(healthy, reason) for one candidate.

    Reasons: "ok" / "unknown (never observed)" / "stale (clean record)"
    are healthy; "circuit open" / "stale with failures" are not. A
    half-open circuit is healthy: the probe is the point — the caller
    must attempt it exactly once and record the outcome (the cascade
    does this). Failures below the open threshold never exclude on
    their own: a candidate that failed once and never succeeded is
    still eligible (cold start must survive a first failure); the
    circuit threshold is the exclusion rule for repeated failure.
    """
    now = now_ms if now_ms is not None else _now_ms()
    row = get_health(db_path, candidate)
    if row is None:
        return True, "unknown (never observed)"
    state = row["circuit_state"]
    if state == "open":
        opened = row["opened_at_ms"] or 0
        if now - opened >= OPEN_COOLDOWN_S * 1000:
            _set_state(db_path, candidate, "half-open", now)
            return True, "half-open probe"
        return False, "circuit open"
    if state == "half-open":
        return True, "half-open probe"
    last_ok = row["last_ok_at_ms"]
    failures = row["consecutive_failures"]
    if last_ok is None:
        # Never succeeded, but failures are below the open threshold
        # (the circuit would be open otherwise): still eligible.
        return True, "unknown (never observed)"
    if now - last_ok > STALE_AFTER_S * 1000:
        if failures > 0:
            return False, "stale with failures"
        return True, "stale (clean record)"
    return True, "ok"


def _set_state(db_path, candidate, state, now_ms):
    conn = connect(db_path)
    try:
        conn.execute(
            "UPDATE candidate_health SET circuit_state=?, updated_at_ms=? "
            "WHERE candidate=?", (state, now_ms, candidate))
        conn.commit()
    finally:
        conn.close()


def filter_healthy(db_path, candidates, now_ms=None):
    """Split names into (eligible, excluded) BEFORE scoring.

    ``candidates`` is an iterable of candidate names. Returns
    ``(eligible, excluded)`` where ``excluded`` is a list of
    ``{"candidate": name, "reason": ...}``. Healthy entries carry
    their reason too (``{"candidate", "reason", "stale"}``) so the
    caller can log it.
    """
    eligible = []
    excluded = []
    for name in candidates:
        healthy, reason = is_healthy(db_path, name, now_ms=now_ms)
        stale = reason.startswith("stale")
        if healthy:
            eligible.append({"candidate": name, "reason": reason,
                             "stale": stale})
        else:
            excluded.append({"candidate": name, "reason": reason})
    return eligible, excluded
