"""Daily digest (research report G8) — one screen, no dashboard.

Reads the stores that exist and says ``no data`` for the ones that
do not — it never invents numbers. Sources, in order:

* the calibration store (default ``state/continuity.db`` — the same
  file as the Handoff Core ledger): decisions, outcomes, monitoring
  (drift), heartbeats, calibrations, and the ledger ``events`` table
  for the head hash. Opened READ-ONLY (``mode=ro``): the digest must
  never create, migrate, or modify a store it is only reporting on.
* the JSON log (default ``logs/agios.jsonl``): event counts by level
  and by event name over the last 24 h; malformed lines counted,
  never fatal.
* the resilience event table (default ``state/resilience.db`` when
  it exists): same treatment as the log.

Run from the repo root as a single command::

    python3 -m observability.digest [--db PATH] [--log PATH]
                                    [--resilience-db PATH]
                                    [--date YYYY-MM-DD]

``--date`` reports that UTC day instead of the last 24 h (the
morning digest for yesterday). Exit code is 0 even on an empty
store — an empty system is a reportable state, not an error.
"""

import argparse
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from observability.jsonlog import parse_log
except ImportError:  # running as a script from inside the package
    from jsonlog import parse_log

DEFAULT_DB = "state/continuity.db"
DEFAULT_LOG = "logs/agios.jsonl"
DEFAULT_RESILIENCE_DB = "state/resilience.db"

PSI_ALERT = 0.25  # same band as the calibrator's drift gate
NO_DATA = "no data"

# Terminal outcome labels (G1) — the digest groups outcomes by these
# exact values; anything else is reported under its own name.
TERMINAL_OUTCOMES = ("success", "hard_error", "budget_exhausted",
                     "gave_up", "looped", "wrong")


def _ms(dt):
    return int(dt.timestamp() * 1000)


def _fmt_ts(ms):
    if ms is None:
        return "never"
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M UTC")


def _open_ro(db_path):
    """Read-only connection, or None if the file does not exist."""
    path = Path(db_path)
    if not path.exists():
        return None
    conn = sqlite3.connect("file:%s?mode=ro" % path.resolve(),
                           uri=True, timeout=10)
    return conn


def _tables(conn):
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {r[0] for r in rows}


def _count_by(conn, table, column, where, params):
    rows = conn.execute(
        "SELECT %s, COUNT(*) FROM %s WHERE %s GROUP BY %s "
        "ORDER BY COUNT(*) DESC" % (column, table, where, column),
        params).fetchall()
    return [(r[0], r[1]) for r in rows]


# ---------------------------------------------------------------- sections
def section_decisions(conn, tables, start_ms, end_ms):
    """Decisions by category (the ``decision`` column: ROUTE /
    REVIEW / ABSTAIN / QUARANTINE …)."""
    if conn is None or "decisions" not in tables:
        return {"status": NO_DATA, "rows": []}
    where = "created_at_ms >= ? AND created_at_ms < ?"
    rows = _count_by(conn, "decisions", "decision", where,
                     (start_ms, end_ms))
    total = conn.execute(
        "SELECT COUNT(*) FROM decisions").fetchone()[0]
    return {"status": "ok", "rows": rows, "total_all_time": total}


def section_outcomes(conn, tables, start_ms, end_ms):
    """Outcomes by category (G1 terminal labels + the rest)."""
    if conn is None or "outcomes" not in tables:
        return {"status": NO_DATA, "rows": []}
    where = "created_at_ms >= ? AND created_at_ms < ?"
    rows = _count_by(conn, "outcomes", "outcome", where,
                     (start_ms, end_ms))
    total = conn.execute(
        "SELECT COUNT(*) FROM outcomes").fetchone()[0]
    return {"status": "ok", "rows": rows, "total_all_time": total}


def section_drift(conn, tables, start_ms):
    """Drift alerts: monitoring rows with PSI >= 0.25 in the window
    (the calibrator's own alarm band)."""
    if conn is None or "monitoring" not in tables:
        return {"status": NO_DATA, "rows": []}
    week_ago = datetime.fromtimestamp(
        start_ms / 1000, tz=timezone.utc) - timedelta(days=6)
    rows = conn.execute(
        "SELECT date, bucket, psi_max FROM monitoring "
        "WHERE date >= ? AND psi_max >= ? ORDER BY date DESC, psi_max DESC",
        (week_ago.strftime("%Y-%m-%d"), PSI_ALERT)).fetchall()
    return {"status": "ok",
            "rows": [(r[0], r[1], r[2]) for r in rows]}


def section_heartbeats(conn, tables, now_ms):
    """Heartbeats overdue (G3): expected interval + grace has passed
    since the last success, or the job never succeeded. Read from
    the calibration store's ``heartbeats`` table — this digest only
    REPORTS on it; it does not write heartbeats (see calibration/
    store.record_heartbeat for the writer)."""
    if conn is None or "heartbeats" not in tables:
        return {"status": NO_DATA, "rows": []}
    rows = conn.execute(
        "SELECT job, expected_interval_s, grace_s, last_start_ms, "
        "last_success_ms, last_row_count, last_error "
        "FROM heartbeats ORDER BY job").fetchall()
    overdue = []
    ok = []
    for (job, interval, grace, last_start, last_success,
         last_rows, last_error) in rows:
        if last_success is None:
            overdue.append((job, "never succeeded", last_rows,
                            last_error))
            continue
        allowed_ms = (interval + grace) * 1000
        if now_ms - last_success > allowed_ms:
            overdue.append((job,
                            "overdue by %s (last success %s)"
                            % (_fmt_overdue(now_ms - last_success
                                           - allowed_ms),
                               _fmt_ts(last_success)),
                            last_rows, last_error))
        else:
            ok.append(job)
    return {"status": "ok", "overdue": overdue, "ok": ok}


def _fmt_overdue(ms):
    if ms < 60_000:
        return "%ds" % (ms // 1000)
    if ms < 3_600_000:
        return "%dm" % (ms // 60_000)
    if ms < 86_400_000:
        return "%.1fh" % (ms / 3_600_000)
    return "%.1fd" % (ms / 86_400_000)


def section_calibrations(conn, tables, start_ms, end_ms):
    """Calibrator actions: what the loop applied or proposed, with
    before/after error. Open REVIEW proposals are listed too —
    an open proposal is work waiting on a human."""
    if conn is None or "calibrations" not in tables:
        return {"status": NO_DATA, "rows": [], "open_proposals": None}
    rows = conn.execute(
        "SELECT calibration_id, kind, created_at_ms, sample_size, "
        "error_before, error_after FROM calibrations "
        "WHERE created_at_ms >= ? AND created_at_ms < ? "
        "ORDER BY created_at_ms DESC",
        (start_ms, end_ms)).fetchall()
    total = conn.execute(
        "SELECT COUNT(*) FROM calibrations").fetchone()[0]
    open_proposals = None
    if "review_proposals" in tables:
        open_proposals = conn.execute(
            "SELECT COUNT(*) FROM review_proposals "
            "WHERE status='open'").fetchone()[0]
    return {"status": "ok",
            "rows": [(r[0], r[1], r[2], r[3], r[4], r[5])
                     for r in rows],
            "total_all_time": total,
            "open_proposals": open_proposals}


def section_ledger_head(conn, tables):
    """Ledger head hash: the latest event in the hash-linked ledger
    (``events`` table, same file). The hash is the trust anchor —
    if it matches the last verified head, nothing was rewritten."""
    if conn is None or "events" not in tables:
        return {"status": NO_DATA, "head_hash": None, "events": 0}
    row = conn.execute(
        "SELECT event_hash, seq FROM events ORDER BY seq DESC "
        "LIMIT 1").fetchone()
    count = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    if row is None:
        return {"status": "ok", "head_hash": None, "events": 0}
    return {"status": "ok", "head_hash": row[0], "head_seq": row[1],
            "events": count}


def section_logs(log_path, start_ms, end_ms):
    """JSON-log summary: events by level and by event name in the
    window, plus malformed lines. Missing file -> no data."""
    path = Path(log_path)
    if not path.exists():
        return {"status": NO_DATA, "by_level": {}, "by_event": {},
                "malformed": 0, "total": 0}
    by_level, by_event = {}, {}
    malformed = total = 0
    files = [path]
    for i in range(1, 6):  # rotated siblings, if any
        rotated = path.with_suffix(".%d.jsonl" % i)
        if rotated.exists():
            files.append(rotated)
    for f in files:
        for _line_no, record, _raw in parse_log(f):
            total += 1
            if record is None:
                malformed += 1
                continue
            ts_ms = _ms(datetime.fromisoformat(
                record["timestamp"].replace("Z", "+00:00")))
            # End is INCLUSIVE here (unlike the SQL sections): log
            # timestamps are truncated to milliseconds, and the
            # digest's own end is "now" — an event logged in the
            # same millisecond the digest runs must not be dropped.
            # The cost is at most one boundary millisecond on a
            # --date window, which is acceptable for a digest.
            if not (start_ms <= ts_ms <= end_ms):
                continue
            by_level[record["level"]] = \
                by_level.get(record["level"], 0) + 1
            by_event[record["event"]] = \
                by_event.get(record["event"], 0) + 1
    return {"status": "ok", "by_level": by_level, "by_event": by_event,
            "malformed": malformed, "total": total}


def section_resilience_events(db_path, start_ms, end_ms):
    """Same summary from the resilience SQLite event mirror."""
    conn = _open_ro(db_path)
    if conn is None:
        return {"status": NO_DATA, "by_event": {}, "total": 0}
    try:
        tables = _tables(conn)
        if "resilience_events" not in tables:
            return {"status": NO_DATA, "by_event": {}, "total": 0}
        start_iso = datetime.fromtimestamp(
            start_ms / 1000, tz=timezone.utc).isoformat(
                timespec="milliseconds")
        end_iso = datetime.fromtimestamp(
            end_ms / 1000, tz=timezone.utc).isoformat(
                timespec="milliseconds")
        rows = conn.execute(
            "SELECT event, COUNT(*) FROM resilience_events "
            # End inclusive, same millisecond-boundary reason as
            # section_logs.
            "WHERE ts >= ? AND ts <= ? GROUP BY event "
            "ORDER BY COUNT(*) DESC",
            (start_iso, end_iso)).fetchall()
        total = conn.execute(
            "SELECT COUNT(*) FROM resilience_events").fetchone()[0]
        return {"status": "ok",
                "by_event": {r[0]: r[1] for r in rows},
                "total_all_time": total}
    finally:
        conn.close()


# ------------------------------------------------------------------ collect
def collect(db_path=DEFAULT_DB, log_path=DEFAULT_LOG,
            resilience_db_path=DEFAULT_RESILIENCE_DB,
            date=None):
    """Collect every section. ``date`` is a UTC ``YYYY-MM-DD`` day;
    without it the window is the last 24 h."""
    if date is not None:
        day = datetime.strptime(date, "%Y-%m-%d").replace(
            tzinfo=timezone.utc)
        start, end = day, day + timedelta(days=1)
        label = "day %s (UTC)" % date
    else:
        end = datetime.now(timezone.utc)
        start = end - timedelta(hours=24)
        label = "last 24 h (to %s)" % end.strftime("%Y-%m-%d %H:%M UTC")
    start_ms, end_ms = _ms(start), _ms(end)
    now_ms = _ms(datetime.now(timezone.utc))

    conn = _open_ro(db_path)
    tables = _tables(conn) if conn is not None else set()
    try:
        digest = {
            "window": label,
            "db": str(db_path),
            "log": str(log_path),
            "decisions": section_decisions(
                conn, tables, start_ms, end_ms),
            "outcomes": section_outcomes(
                conn, tables, start_ms, end_ms),
            "drift": section_drift(conn, tables, start_ms),
            "heartbeats": section_heartbeats(conn, tables, now_ms),
            "calibrations": section_calibrations(
                conn, tables, start_ms, end_ms),
            "ledger": section_ledger_head(conn, tables),
        }
    finally:
        if conn is not None:
            conn.close()
    digest["logs"] = section_logs(log_path, start_ms, end_ms)
    digest["resilience_events"] = section_resilience_events(
        resilience_db_path, start_ms, end_ms)
    return digest


# ------------------------------------------------------------------- render
def _rows_or_nodata(rows, fmt):
    if not rows:
        return ["  (none in window)"]
    return ["  " + fmt(*r) for r in rows]


def render(d):
    """Plain-text digest, one screen."""
    out = []
    out.append("AGIOS daily digest — %s" % d["window"])
    out.append("store: %s | log: %s" % (d["db"], d["log"]))
    out.append("")

    out.append("Decisions by category")
    s = d["decisions"]
    if s["status"] == NO_DATA:
        out.append("  no data (no decisions table in %s)" % d["db"])
    else:
        out.extend(_rows_or_nodata(
            s["rows"], lambda k, n: "%s: %d" % (k, n)))
        out.append("  total decisions (all time): %d"
                   % s["total_all_time"])
    out.append("")

    out.append("Outcomes by category")
    s = d["outcomes"]
    if s["status"] == NO_DATA:
        out.append("  no data (no outcomes table in %s)" % d["db"])
    else:
        out.extend(_rows_or_nodata(
            s["rows"], lambda k, n: "%s: %d" % (k, n)))
        out.append("  total outcomes (all time): %d"
                   % s["total_all_time"])
    out.append("")

    out.append("Drift alerts (PSI >= %.2f, last 7 days)" % PSI_ALERT)
    s = d["drift"]
    if s["status"] == NO_DATA:
        out.append("  no data (no monitoring table in %s)" % d["db"])
    else:
        out.extend(_rows_or_nodata(
            s["rows"],
            lambda day, bucket, psi: "%s %s PSI %.3f" % (day, bucket, psi)))
    out.append("")

    out.append("Heartbeats overdue")
    s = d["heartbeats"]
    if s["status"] == NO_DATA:
        out.append("  no data (no heartbeats table in %s)" % d["db"])
    else:
        if not s["overdue"]:
            out.append("  none overdue (%d job(s) healthy: %s)"
                       % (len(s["ok"]), ", ".join(s["ok"]) or "—"))
        else:
            for job, why, rows, err in s["overdue"]:
                out.append("  OVERDUE %s — %s (last rows: %s)"
                           % (job, why, rows))
                if err:
                    out.append("    last error: %s" % err)
    out.append("")

    out.append("Calibrator actions")
    s = d["calibrations"]
    if s["status"] == NO_DATA:
        out.append("  no data (no calibrations table in %s)" % d["db"])
    else:
        out.extend(_rows_or_nodata(
            s["rows"],
            lambda cid, kind, ts, n, eb, ea:
            "%s %s n=%d error %s -> %s"
            % (_fmt_ts(ts), kind, n,
               "%.4f" % eb if eb is not None else "?",
               "%.4f" % ea if ea is not None else "?")))
        out.append("  total calibrations (all time): %d"
                   % s["total_all_time"])
        if s["open_proposals"] is not None:
            out.append("  open REVIEW proposals: %d"
                       % s["open_proposals"])
    out.append("")

    out.append("Ledger head hash")
    s = d["ledger"]
    if s["status"] == NO_DATA:
        out.append("  no data (no events table in %s)" % d["db"])
    elif s["head_hash"] is None:
        out.append("  no data (ledger is empty — 0 events)")
    else:
        out.append("  head: %s (seq %d, %d events)"
                   % (s["head_hash"], s["head_seq"], s["events"]))
    out.append("")

    out.append("JSON log (%s)" % d["log"])
    s = d["logs"]
    if s["status"] == NO_DATA:
        out.append("  no data (log file not found)")
    else:
        for level in ("error", "warning", "info", "debug"):
            if s["by_level"].get(level):
                out.append("  %s: %d" % (level, s["by_level"][level]))
        if s["by_event"]:
            top = sorted(s["by_event"].items(), key=lambda kv: -kv[1])
            for event, n in top[:10]:
                out.append("  event %-28s %d" % (event, n))
        if not s["by_level"] and not s["by_event"]:
            out.append("  (no events in window)")
        if s["malformed"]:
            out.append("  WARNING: %d malformed line(s) in log"
                       % s["malformed"])
    out.append("")

    out.append("Resilience events (SQLite mirror)")
    s = d["resilience_events"]
    if s["status"] == NO_DATA:
        out.append("  no data (no resilience store)")
    else:
        out.extend(_rows_or_nodata(
            sorted(s["by_event"].items(), key=lambda kv: -kv[1]),
            lambda k, n: "%s: %d" % (k, n)))
        out.append("  total events (all time): %d"
                   % s["total_all_time"])
    return "\n".join(out)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="AGIOS daily digest (G8): one screen, no dashboard.")
    parser.add_argument("--db", default=DEFAULT_DB,
                        help="calibration/ledger store "
                             "(default %(default)s)")
    parser.add_argument("--log", default=DEFAULT_LOG,
                        help="JSON log file (default %(default)s)")
    parser.add_argument("--resilience-db",
                        default=DEFAULT_RESILIENCE_DB,
                        help="resilience event store "
                             "(default %(default)s)")
    parser.add_argument("--date",
                        help="UTC day YYYY-MM-DD instead of last 24 h")
    args = parser.parse_args(argv)
    print(render(collect(db_path=args.db, log_path=args.log,
                         resilience_db_path=args.resilience_db,
                         date=args.date)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
