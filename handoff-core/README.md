# AGIOS Engineering Handoff Core 0.1.0

Standard-library-only, local-first reference implementation. This is an isolated baseline; it does not overwrite or claim to merge existing AGIOS 0.4.0, MOSA, Atomic Extractor, workforce, gateway, or Dashboard code.

Run:
```bash
python -m unittest discover -s tests -v
python -m agios.cli --db ./state/continuity.db init
python -m agios.cli --db ./state/continuity.db health
python -m agios.cli --db ./state/continuity.db add-source ./README.md
```

Run the tests from inside this directory (or set PYTHONPATH to it);
from the repo root the imports fail with ModuleNotFoundError.

No network calls, model calls, cloud services, external actions, or file deletion.
SQLite is the sole event authority. Graph tables are rebuildable projections.

## Routing decisions + outcomes (staged 2026-12-02, workstream B)

`agios/routing.py` records every XOVEI routing decision and its
downstream task outcome in the hash-linked event ledger, closing the
`core_health` gap in `calibration/registry.py` (decisions were counted
from health reports, not from a decision log). Scoring is untouched —
`route_and_record()` calls `xovei.route()` as-is and records the
result; `record_routing_decision()` records a `route()` result
directly.

- `ROUTING_DECISION` — one event per recorded decision, subject =
  `decision_id`, payload = the full `route()` result + profile +
  task id. Idempotent on `decision_id` (re-recording replays).
- `ROUTING_OUTCOME` — one event per downstream outcome, subject = the
  same `decision_id`, so decision + outcome join on `subject_id`.
  Outcome values mirror `calibration/store.py OUTCOME_VALUES`
  (`success`, `failure`, `partial`, `no_outcome`, terminal labels…);
  unknown values are rejected. `record_task_outcome_from_status()`
  reads a task's terminal status (COMPLETED → success, FAILED →
  failure, CANCELLED → no_outcome) and records it; non-terminal
  tasks raise instead of recording a non-outcome.
- `list_routing_decisions()` / `list_routing_outcomes()` /
  `routing_summary()` read the decision log back off the ledger;
  `health_report()` now includes the summary under `"routing"`.

Scores never grant permission: recording only logs what `route()`
decided. Task claims and approvals still go through
`workforce.claim_task` / `approvals.require_approval`.
