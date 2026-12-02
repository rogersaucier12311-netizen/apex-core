# apex-core (private)

The private home of the AGIOS build. Working code only — nothing here is
presented as finished V1 until it is tested running.

## What is in here

- **Root files (August 2026):** `agios_watcher.py`, `agios_worker.py`,
  `agios_status.sh`, `run_agios_watcher.sh`, `ollama_healthcheck.py`,
  `BUILD_STATE.md`. The original watcher/worker loop and Ollama health
  check, kept as they were.
- **`handoff-core/` — AGIOS Engineering Handoff Core 0.1.0
  (2026-11-18):** standard-library-only, local-first reference core.
  SQLite hash-linked event ledger, source/atom/approval/task/graph
  tables, advisory XOVEI routing profiles, Tri-Ladderal shape contract,
  acronym pairing, CLI, and 8 passing unit tests. It is an isolated
  baseline, explicitly NOT V1: it does not merge AGIOS 0.4.0, MOSA, the
  atomic extractor, the workforce, the gateway, or the Dashboard.

Run the core tests:

```sh
cd handoff-core
python3 -m unittest discover -s tests -v
python3 -m agios.cli --db ./state/continuity.db init
python3 -m agios.cli --db ./state/continuity.db health
```

## Rules for this repo

- Never overwrite an existing `continuity.db`.
- No route score grants permission; approvals are exact-plan records.
- No network calls, model calls, or external actions in the core.
- Public proof-of-work lives in the separate public repo
  `proof-of-work`; this repo holds the key build pieces.
