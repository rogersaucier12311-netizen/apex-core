# Observability for one person — G8 (Step 6 follow-on)

**Status: STAGED, NOT pushed. 8/8 tests pass.**
`python3 -m unittest observability.tests.test_observability -v` from the repo root.

There is no team and no on-call rotation. If the system cannot
summarise itself in one screen, it will not be read. This module is
the solo-builder substitute for a dashboard: structured logs + one
digest command. No hosted observability (Datadog/PagerDuty) — paid/
cloud, correctly flagged as not fitting.

## Structured JSON logs

One JSON object per line, with the required fields — `timestamp`,
`component`, `level`, `event`, `fields` — and nothing else at the top
level. No free-text-only logs: a human reading the file sees the same
fields the digest aggregates, so the digest can never disagree with
the log. A malformed event is refused at write time (`ValueError`)
and counted, never silently dropped, at read time.

```python
from observability.jsonlog import JsonLogger
logger = JsonLogger("logs/agios.jsonl", "resilience")
logger.info("attempt_start", candidate="c1", attempt=1)
# {"component": "resilience", "event": "attempt_start",
#  "fields": {"attempt": 1, "candidate": "c1"}, "level": "info",
#  "timestamp": "2026-12-02T04:44:00.123+00:00"}
```

`JsonLogger.emit(event_dict)` is the callable the resilience runner
takes — pass a logger (or its `emit` bound method) straight in.
Rotation: 1 MB per file, 5 files kept (a log that grows without bound
is a disk-full outage on a laptop/phone). Levels: `debug` / `info` /
`warning` / `error`. `error` means a human should look; `warning`
means the system handled it (a retry, a refused call) and the digest
counts it.

## Daily digest

One command, from the repo root:

```sh
python3 -m observability.digest [--db PATH] [--log PATH]
                                [--resilience-db PATH]
                                [--date YYYY-MM-DD]
```

Defaults: `--db state/continuity.db` (the calibration store, same
file as the Handoff Core ledger), `--log logs/agios.jsonl`,
`--resilience-db state/resilience.db`. `--date` reports that UTC day
instead of the last 24 h. Exit code is 0 even on an empty store — an
empty system is a reportable state, not an error.

The digest prints, in order:

1. **Decisions by category** — `decisions.decision` counts in the
   window (ROUTE_PROPOSAL / REVIEW / ABSTAIN / QUARANTINE …) + total.
2. **Outcomes by category** — `outcomes.outcome` counts (G1 terminal
   labels: `success`, `hard_error`, `budget_exhausted`, `gave_up`,
   `looped`, `wrong`, plus the rest) + total.
3. **Drift alerts** — `monitoring` rows with PSI ≥ 0.25 in the last
   7 days (the calibrator's own alarm band).
4. **Heartbeats overdue** — from the calibration store's `heartbeats`
   table (G3): a job is overdue when interval + grace has passed
   since its last success, or it never succeeded. This digest only
   REPORTS on heartbeats; it does not write them (the writer is
   `calibration/store.record_heartbeat`, and the checker must run
   independently of the job it watches).
5. **Calibrator actions** — `calibrations` rows in the window (kind,
   sample size, error before → after) + total + open REVIEW proposals.
6. **Ledger head hash** — the latest `events` row (`seq`, hash). The
   hash is the trust anchor: if it matches the last verified head,
   nothing was rewritten.
7. **JSON log** — events by level and by event name in the window,
   plus a malformed-line count.
8. **Resilience events** — the same summary from the resilience
   SQLite event mirror, when that store exists.

**"No data" is a first-class answer.** The digest opens the store
READ-ONLY (`mode=ro`) — it never creates, migrates, or modifies a
store it is only reporting on — and any missing file or missing table
prints `no data` for that section instead of inventing numbers or
crashing. The log window end is inclusive by one millisecond (log
timestamps are ms-truncated and the digest's own end is "now", so an
event logged in the same millisecond the digest runs must not be
dropped); the SQL sections keep a strict half-open window.

## Files

| File | What it is |
|---|---|
| `jsonlog.py` | `JsonLogger` (rotating JSONL writer), `make_event` / `validate_event`, `parse_log` (malformed lines yield `None`, never raise). |
| `digest.py` | `collect()` (read-only over the stores) + `render()` + `main()` CLI. |
| `tests/test_observability.py` | 8 tests: log lines parse with required fields, malformed events refused, rotation keeps writing, digest on an empty store reports `no data` (exit 0), digest on a seeded store reports the seeded numbers exactly. |

## What is still open

* The digest reports heartbeats from the calibration store, but only
  the calibration loop writes heartbeats today — the extractor,
  drift job, backup, and RSOS stages do not yet. An overdue list
  with one job is honest; it is not coverage.
* The digest reads the ledger head hash but does not verify the
  chain — that is `calibration status`'s job (`verify_event_chain`).
  A head hash that matches the last verified head is the check; a
  digest alone cannot prove the chain is intact.
* Log rotation keeps 5 × 1 MB. On a busy run that is ~days of
  history, not months — the digest is for the last day, and the
  SQLite mirrors are the durable record.
