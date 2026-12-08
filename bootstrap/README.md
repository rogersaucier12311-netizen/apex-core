# bootstrap — self-orienting continuity bootstrap + review-to-execution loop

Owner requirement: Supabase continuity events 94/95 (Dec 8, 2026) —
continuity as self-orientation / discovery / autonomous continuation.
This module implements that requirement against **local** continuity
state (the one-store file / dual-db pair), which have real
hash-chained ledgers.

## What it is

- **Orientation** (`orient`): reads a local store and returns a
  structured brief — ledger validity + head hash + event count, latest
  checkpoint, open tasks by status, needs_review counts + oldest item,
  uncalibrated components, pending decisions. Anything it could not
  determine is listed under `undetermined` — state is never invented.
- **Review** (`review_proposals` / `Loop.review`): scans the brief and
  proposes ranked next actions, each with a reason and the evidence
  behind it. Review and proposal are autonomous.
- **Human-gated execution** (`Loop.approve` / `Loop.execute`):
  execution runs only an approved proposal through a registered
  executor. Execution without a prior approval record is **refused
  with an error, never executed**.

## What it is NOT

- **It is not autonomous execution.** Review and proposal are
  autonomous; execution is human-gated. An approval is a human act
  (actor + rationale + timestamp) and is never auto-granted — not by
  a proposal's rank, not by a XOVEI score, not by calibration state,
  not by a prior approval of a different proposal.
- **It is not a replacement for the checkpoint capture/restore
  contract.** That contract is a separate active task. This module
  only *reads* checkpoints (from a checkpoints input, a `checkpoints`
  table if one exists in the store, or the latest checkpoint-kind
  event in the local ledger); it does not define, capture, or
  restore them.
- **It is not a Supabase client.** It does not touch the live
  Supabase project (AGIOS-CONTINUITY-CORE). The Supabase event hash
  chain is declared, not implemented (hash fields NULL everywhere);
  this module backfills nothing and claims nothing about it.
- **It does not write into the store's hash-chained ledger.** See
  "Outcome recording — the seam" below.

## Layout

```
bootstrap/
  bootstrap.py          # orient + review + Loop + executors
  cli.py                # orient / review / approve / run / status
  README.md             # this file
  tests/
    test_bootstrap.py   # suite (temp stores, real initializers)
```

Stdlib only. The one-store, dual-db, and calibration modules are used
as read-only libraries (imported by file location, so each library
binds its *own* `entities`/`near_dup` helpers); no existing file is
edited.

## Usage

```sh
cd ~/workspace/github-apex-core

# Orientation brief (JSON) for a one-store file or a dual-db directory
python3 bootstrap/cli.py orient --store one-store/agios_store.db
python3 bootstrap/cli.py orient --store /path/to/dual-db-dir \
    --tasks tasks.json --checkpoints checkpoints.json \
    --calibration-db calibration/cal.db

# Propose ranked next actions (persists loop state beside the store)
python3 bootstrap/cli.py review --store one-store/agios_store.db

# A human approves one proposal (actor + rationale are required)
python3 bootstrap/cli.py approve --store one-store/agios_store.db \
    --proposal prop_digest_needs_review_0123456789abcdef \
    --actor "Roger" --rationale "review the flagged atoms first"

# Execute the approved proposal (refuses without approval)
python3 bootstrap/cli.py run --store one-store/agios_store.db \
    --proposal prop_digest_needs_review_0123456789abcdef

# Loop state: proposals open / approved / executed
python3 bootstrap/cli.py status --store one-store/agios_store.db
```

Inputs:

- `--tasks`: JSON file — a list of `{"id", "title", "status"}` objects,
  or `{"tasks": [...]}`. Without it, tasks are read from a `tasks`
  table in the store if one exists; otherwise the brief honestly
  reports tasks as undetermined.
- `--checkpoints`: JSON file — a list of `{"name", "version", ...}`
  objects, or `{"checkpoints": [...]}`. Without it, checkpoints are
  read from a `checkpoints` table if one exists, else from the latest
  checkpoint-kind event in the local ledger; otherwise undetermined.
- `--calibration-db`: path to a calibration DB. Without it, calibration
  state is honestly "unknown". With it, components with no
  `last_calibration_id` are reported uncalibrated, and known
  components absent from the DB are listed as not present.

## Outcome recording — the seam (read this before changing it)

The one-store module exposes **no public generic ledger-append API**.
`one_store._append_event` is private, and the only public writer,
`one_store.record_extraction`, is kind-locked to `"extraction"` events
— misusing it to log a bootstrap run would write a **false event kind**
into the hash chain. So bootstrap does **not** write into the store's
ledger. Execution outcomes are appended to `bootstrap_runs.jsonl`, an
append-only JSONL run log **beside** the store (one line per executed
proposal: proposal id + kind, approval record, executor, outcome,
ledger head at run time). Loop state (proposals / approvals /
executions) is persisted in `bootstrap_state.json` beside the store so
the CLI carries the loop across invocations.

If a future public `record_event(store_path, kind, payload)` API lands
in one-store, outcomes can additionally be ledger-recorded under a
`bootstrap_executed` event kind through it. Until then, the run log
is the record: no hash is ever forged and no fake event is ever
written into the chain.

## Executors

Executors are callables `fn(proposal, context) -> dict`, registered
in-process via `register_executor(name, fn)`. Shipped:

- `noop` — records intent, changes nothing.
- `digest` — writes the orientation brief (or a `needs_review` /
  `open_tasks` report slice of it) to a JSON file beside the store,
  atomically.

## Tests

```sh
cd ~/workspace/github-apex-core
python3 -m unittest discover -s bootstrap/tests
```

Tests build temp stores with the real one-store / dual-db
initializers and cover: orientation on a valid store (head +
checkpoint + counts correct), orientation on an empty store (honest
"nothing determined" fields), review proposing ranked actions with
reasons, execute-without-approval refused, approve-then-execute
recording an outcome, re-review after execution proposing the next
item, and a tampered ledger (orientation reports invalid, review
proposes nothing executable).
