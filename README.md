# apex-core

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
- **`safe-run/` — Step 0 repair (2026-12-01):** the first fix toward a
  running V1, following the fix order in the master file §6.10. Two
  proven defects fixed and tested (10/10 unit tests pass): the guarded
  pipeline refusing its own stages (RC-1/C-704 — the guard matched its
  own argv) and the change detector reporting 441 present files as
  "deleted" (C-709). Derived from the 2026-05-21 RSOS package, with
  original SHA-256s recorded. Proven in isolation only — a guarded
  stage run on real RSOS data is still needed before claiming the
  pipeline runs.
- **`xovei-router/` — XOVEI Router Score v1.0 (2026-12-01):** the
  C-728 scoring decision, implemented. An aggregate of all six scoring
  variants in the corpus, built on the Handoff Core's advisory scorer:
  score = 0.35·capability + 0.25·performance + 0.15·health +
  0.15·availability + 0.10·track_record − 0.20·risk (balanced), with
  ROUTE_PROPOSAL ≥ 0.65, REVIEW 0.45–0.65, ABSTAIN < 0.45, Guard-Stop
  quarantine at risk > 0.8, and bucketing across all 18 build-map
  buckets. 30/30 tests pass. UNCALIBRATED — weights are reasoned, not
  fitted; scores never grant permission.
- **`calibration/` — Routing feedback loop (2026-12-02):** outcome
  store, checker, bounded auto-calibrator, sentinel golden set (25
  seed cases), counterfactual evaluation, and research report, with a
  pluggable evidence-source registry — all data can improve it, not
  just routing decisions. Auto-apply only on ≥30 fresh checked
  outcomes, clear improvement, small bounded steps, no drift alarm,
  golden set passing, and a ledgered revert marker; anything else
  goes to human REVIEW. 118/118 tests pass. UNCALIBRATED — no real
  outcome data yet; scores never grant permission.
- **`extractor/` — Atomic extractor repair, Step 1 (2026-12-02):**
  content-addressed atom IDs (`atom_` + SHA-256), cross-run checkpoint
  dedup (a second run over the same files emits 0 new atoms — the RC-2
  duplication fix), real pure-stdlib PDF text extraction, and
  per-file ok/partial/failed reporting. 36/36 tests pass. Proven on
  a real run: 7,615 atoms from 37 corpus files, 0 duplicates.
- **`dual-db/` — Canonical dual-database, Step 2 (2026-12-02):**
  `atomic_library.db` (atoms + sources + FTS5) and `continuity.db`
  (hash-linked append-only ledger), with the read-back blocker solved:
  one `readback(atom_id)` returns atom + source + ledger events +
  links. 76/76 tests pass. N-04 one-store APPROVED 2026-12-02 (Roger);
  the migration code is in `one-store/` below.
- **`graph-engine/` — Graph engine core (2026-12-02):** working
  graph core, explicitly not the full AAGE: deterministic typed edges,
  BFS/path/components, chains materialized as composite atoms with
  stable IDs, SQLite persistence with exact save/load round-trip.
  24/24 tests pass. `build` also accepts `--store FILE` (Dec 8,
  2026) to read atoms from a one-store file instead of a JSONL.
- **`router-cascade/` — Router follow-ons (2026-12-02):** cascade routing
  with a verifier (cheapest first, escalate on rejection, max depth 3,
  30 s deadline), BM25 semantic bucketing over 170 exemplars
  (0.7·BM25 + 0.3·keyword), route-for-reliability with a health table.
  33/33 tests pass.
- **`simulation/` — Simulation engine v1 (2026-12-02):** branch scoring +
  confidence from the RSE spec, branch model from R-08 PART 15. Hard
  policy: plan candidates only, never execution commands. 42/42 tests
  pass. Open: the RSE Risk term's sign convention (C-742, needs Roger).
- **`resilience/` — Resilience (2026-12-02):** per-attempt timeouts,
  overall deadlines, full-jitter backoff, retry budget, circuit breaker,
  bulkhead, SQLite persistence. 26/26 tests pass.
- **`observability/` — Observability (2026-12-02):** structured JSON logs
  + daily digest command. 8/8 tests pass.
- **`one-store/` — One-store migration, Step 2 follow-on (2026-12-02):**
  single-file store with real foreign keys and a versioned, migratable
  schema, replacing the dual-db pair (N-04 approved 2026-12-02). The 37
  source files were re-extracted with the gated extractor v1.1 per
  Roger's Q1 ruling (7,615 atoms, 0 quarantined, 0 drift). 44/44 tests
  pass. The F2-decisions step (`apply-decisions`) and cutover
  (`cutover` / `rollback`, `CANONICAL_STORE.json` pointer) are
  implemented and tested (Dec 8, 2026, see
  `one-store/CUTOVER_2026-12-08.md`) but NOT executed against the
  staged store. Note: the ~280 MB store itself is not pushed (GitHub's
  100 MB limit) — rebuild it on demand from the migration code.
- **`triladderal/` — Tri-Ladderal binding skeleton, Step 4 (2026-12-02):**
  Oct 15 rulings canonical, definition parameterized pending Roger's
  family pick. 42/42 tests pass.
- **`acls/` — ACLS code skeleton, Step 5 (2026-12-02):** SIDED/SIDID/TRIAD
  from the Oct 15 rulings. 35/35 tests pass.
- **`rre/` — Recursive Research Engine executable (2026-12-02):** RRE v2.0
  methodology as a runnable stdlib tool with CLI. 79/79 tests pass.
- **`shed-bridge/` — Shed LoRa/WiFi bridge (2026-12-02):** MicroPython
  firmware + config + runbook + host-side simulation tests. 81/81 tests
  pass. Needs real hardware to verify.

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

## Working on this repo with an AI assistant

This section is for any AI assistant (or human) picking up this repo
cold. It is the short version; `AGENTS.md` and `docs/AI_ACCESS.md`
are the fuller guides.

### What this repo is

`apex-core` is the private home of the AGIOS build: the working-code
pieces of a modular, local-first AI integration platform (AGIOS /
APEX), built from atomic units (DATA IN → SYNTHESIS → DATA OUT +
HEALTH). Every module here is real, tested code — not a design doc
and not a simulation. The router spine is XOVEI (Xenogenetic
Optimized Value-Eigenvalue Integrator); "VIVO"/"VEVO" is historical
terminology only.

### Entry points

- Start with this README's "What is in here" section: it describes
  every module, its date, and its test count.
- `handoff-core/` is the reference core (AGIOS Engineering Handoff
  Core 0.1.0): the SQLite hash-linked event ledger, atom/task/graph
  tables, advisory XOVEI routing profiles, and CLI. Read it first.
- `xovei-router/` is the router scoring decision (C-728, XOVEI
  Router Score v1.0). `calibration/` is the feedback loop that will
  one day calibrate it — it is UNCALIBRATED (no real outcome data
  yet) and stays that way until 30 real checked outcomes arrive.
- `extractor/`, `dual-db/` / `one-store/`, `graph-engine/`,
  `triladderal/`, `acls/`, `rre/`, `router-cascade/`,
  `simulation/`, `resilience/`, `observability/`, `safe-run/`,
  `shed-bridge/` are the remaining build pieces; see their own
  `README.md` files.
- `amacg/` is the AGIOS Multi-Agent Continuity Gateway, in progress.
  It is the intended multi-agent access path to the continuity
  mechanism (see below).

### How to run the tests

Every module has its own `tests/` directory, run the same way:

```sh
cd <module>
python3 -m unittest discover -s tests -v
```

Core commands (from `handoff-core/`):

```sh
cd handoff-core
python3 -m unittest discover -s tests -v
python3 -m agios.cli --db ./state/continuity.db init
python3 -m agios.cli --db ./state/continuity.db health
```

Test counts as of Dec 8, 2026: handoff-core 8/8, safe-run 10/10,
xovei-router 30/30, calibration 118/118, extractor 36/36, dual-db
76/76, graph-engine 24/24, router-cascade 33/33, simulation 42/42,
resilience 26/26, observability 8/8, one-store 44/44, triladderal
42/42, acls 35/35, rre 79/79, shed-bridge 81/81.

### V1 status — stated honestly

V1 is NOT working end-to-end as a single system yet. Every major
piece exists as tested code, but the pieces are not yet integrated
into one running V1. Do not present this repo as finished V1. The
V1 build plan lives outside this repo at
`~/workspace/goals/agios-v1-core-build/V1_BUILD_PLAN_2026-12-01.md`
(on the owner's machine, not in git).

### Where continuity state lives

Continuity state (workstreams, tasks, hash-chained events,
checkpoints, source and artifact registries) lives in Supabase
project **AGIOS-CONTINUITY-CORE**, project ref
`fvdwdwpdlmicqdrxmijd`, `agios` schema — 6 tables, 188 rows as of
Dec 7, 2026. All 6 tables have RLS deny-all: only the service role
can read/write. No production schema, RLS, auth, or deployment
changes without the owner's specific approval. No keys, tokens, or
secrets go in any file in this repo — the project ref above is
fine; credentials are not.

The AMACG gateway (`amacg/`, in progress) is the intended
multi-agent access path to that continuity mechanism, so that
approved AI assistants can read and contribute to the same
continuity state. Findings and new implementation tasks go into
the continuity mechanism, not into ad-hoc notes.

### This repo's visibility — public TEMPORARILY, revert to private

**Current status (Roger-directed, Dec 8, 2026): this repo is
PUBLIC temporarily, so AIs can read it.** It is being made public
now for AI access only.

**Pending step — do not skip: revert apex-core to private once
the AI-access work is working.** That revert is Roger-directed
and explicit. After the revert, the repo is private again, and
ChatGPT (or another AI) can reach it only by one of these two
routes — both the owner's decision, not yours and not any
assistant's:

1. **Connect GitHub inside ChatGPT** — Settings → Apps/Connectors
   → GitHub, authorizing this repo; or
2. **Make the repo public** (again, only if the owner directs it).

Do not change repo visibility yourself, and do not ask for
credentials. See `docs/AI_ACCESS.md` for the full step-by-step.


## Apex Local Agent Runtime (ALAR) — 2026-12-10

- **`apex-runtime/` — Apex Local Agent Runtime v0.1:** compliance-oriented local agent control-plane foundation informed by official Codex Local documentation. Includes a Codex Local research dossier, worker/environment architecture, compliance control model, deny-by-default policy evaluator, and SQLite hash-linked audit prototype. 27 unit tests passed locally under Python 3.13; GitHub Actions Python 3.12 validation is running for the latest hardening commit. Includes metadata-only worker lease admission and environment admission validation. OS sandbox adapters, real worker execution, model/provider integration, signed approvals, and immutable audit replication are not implemented. This is not a production command-execution runtime or compliance certification; see `apex-runtime/README.md` for exact status.
