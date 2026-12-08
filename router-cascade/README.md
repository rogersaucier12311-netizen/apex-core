# router-cascade — Router follow-ons: cascade, BM25 bucketing, reliability

**Status: STAGED, NOT pushed.** Stdlib-only Python. Tests:
`python3 -m unittest discover -s tests -v` (from this directory) —
**33/33 pass**. The existing xovei-router tests still pass unchanged
(**30/30**).

Piece A of the AGIOS V1 build (Roger, 2026-12-01: "keep working on the
build"). Implements the three Step 3 follow-ons from the V1 build plan
(C1 cascade, C2 BM25 bucketing, C3 route-for-reliability). Nothing here
is presented as calibrated — the XOVEI Router Score v1.0 it builds on
is UNCALIBRATED, and no routing-outcome data exists yet to fit anything
against.

**Safety property (inherited):** a score never grants permission. A
`ROUTE_PROPOSAL` is a proposal; an accepted cascade result is a
*produced output*, not an authorization. Execution of anything the
output proposes still needs an approval record made elsewhere
(`handoff-core/agios/approvals.py`). Nothing in this module executes,
writes files outside its own state paths, or touches the network.

## Layout

| File | What it is |
|---|---|
| `router_cascade/cascade.py` | Cascade runner: cheapest eligible first, verify, escalate only on rejection |
| `router_cascade/bucketing.py` | BM25 bucketing over seeded exemplar phrases (SQLite FTS5) |
| `router_cascade/health.py` | Per-candidate health table + circuit breaker (SQLite) |
| `router_cascade/verifiers.py` | Stdlib output verifiers (schema / confidence / non-empty / forbidden-pattern) |
| `router_cascade/ledger.py` | Hash-chained append-only JSONL event log (Handoff Core event shape) |
| `router_cascade/cli.py` | `route-atom`, `health-show`, `health-record`, `verify-log`, `demo`, `record` |
| `router_cascade/calibration_bridge.py` | Wires cascade outcomes into the calibration store (`record_cascade_result`, ledger replay) — see §4 |
| `tests/test_router_cascade.py` | 22 tests (see below) |
| `tests/test_calibration_bridge.py` | 11 tests for the calibration bridge (see below) |
| `state/` | Runtime state (created on demand; empty in staging) |

`xovei-router/` is imported read-only (same `sys.path` pattern as
`calibration/cli.py`) and **never modified**. `handoff-core/`,
`calibration/`, `safe-run/` are untouched. `V1_BUILD_PLAN_2026-12-01.md`
is untouched. No existing file anywhere was modified.

## 1. Cascade routing with a verifier (C1)

`cascade.run_cascade(task, candidates, verifier, ...)`:

- The router returns a ranked list; the cascade tries the **cheapest
  eligible** candidate first (`CascadeCandidate.cost`, relative units —
  time/battery/compute on local hardware, not API dollars). Ties break
  by XOVEI score, highest first. Ranking is fixed at run start.
- The output is verified (`verifiers.py` — schema keys/types, numeric
  confidence ≥ bar, non-empty, forbidden regex). Escalation happens
  ONLY on rejection (or call failure).
- **Max depth 3** (default; `max_depth` parameter). **Total deadline
  30 s** for the whole cascade (`total_deadline_s`); **per-attempt
  timeout 10 s** (`per_attempt_timeout_s`, inner < outer per G2). The
  deadline is checked before every attempt; hitting it ends the run
  as `deadline_exceeded`.
- **Call-time failure failover (C3):** the first call failure
  escalates to candidate #2 once; a **second** call failure in the
  same run ends it immediately as `failed_explicit` — never silent,
  never infinite retry. A verifier rejection is not a call failure
  and does not consume the failover.
- Every stage is a ledger event (`cascade.started`,
  `cascade.stage_accepted` / `stage_rejected` / `stage_call_failed`,
  `cascade.completed` / `cascade.failed`) with stage index, candidate,
  score, reason, and elapsed ms — so the outcome attributes to the
  stage that produced it. The result dict carries the same `attempts`
  list and `winning_stage`, so attribution never depends on re-reading
  the log. Events are idempotent by `decision_id` + stage.
- Timeout honesty: a per-attempt timeout is enforced with a worker
  thread (`concurrent.futures`, `shutdown(wait=False)`). The cascade
  stops waiting and escalates, but the thread itself cannot be killed
  — a hung handler may linger (stdlib limit). Handlers must be
  idempotent or guarded by the caller: a retried call after a timeout
  may execute twice (G2 — never blind retry a non-idempotent
  operation).

## 2. BM25 semantic bucketing (C2)

`bucketing.route_atom(text, db_path)`:

- **170 exemplar phrases** (10 per bucket × 17 scored buckets,
  `EXEMPLAR_VERSION = "router-cascade-exemplars/1.0"`), seeded from the
  18 build-map buckets and the scorer's keyword sets. The fallback
  bucket has none — it is never a scored target. Seeding is
  idempotent; `force=True` re-seeds after a version bump.
- Stored in SQLite with the FTS5 external-content pattern
  (`tokenize='porter unicode61'`, sync triggers, `rebuild` command —
  as in `dual-db`). Query text is tokenised to `[a-z0-9]+`, stopwords
  dropped (a small list in `bucketing.py` — without it, "the"/"and"
  matched exemplars in every bucket and a paraphrase query ranked the
  wrong bucket), each term double-quoted and OR-joined before MATCH —
  user text is never string-concatenated into FTS syntax.
- **Combined score:** `0.7 * bm25_norm + 0.3 * keyword_hit`, where
  `bm25_norm = 1 / (1 + (bm25_bucket - bm25_best))` (FTS5 `bm25()` is
  negative; more negative = better). Buckets with no BM25 match get
  `bm25_norm = 0`.
- **Which path fired is logged on every routing**
  (`bucketing_path` in the decision record, and a `bucket.routed`
  ledger event when the CLI is given `--ledger`):
  `bm25` (FTS5 matched) / `keyword` (no BM25 match, keyword hits
  exist) / `fallback` (neither → `UNCLASSIFIED_BUT_INDEXED`).
- **Keyword path stays as fallback, with v1.0 arithmetic:** when BM25
  does not fire, the bucket is scored with the pure keyword affinity
  — exactly `xovei_scoring.route_atom` — so a BM25 miss cannot make a
  strong keyword match unroutable. The 0.7/0.3 blend applies only when
  BM25 fired.
- **Known boundary (documented, not hidden):** the blend plus the
  v1.0 bucket arithmetic (`total = 0.35 * affinity + 0.325`) means a
  seeded exemplar with 2 keyword hits scores 0.64 — one point under
  the 0.65 ROUTE threshold — so it lands at REVIEW with the right
  bucket. 3 keyword hits → combined 1.0 → 0.675 ROUTE_PROPOSAL. A
  BM25-only match with no keyword overlap tops out at combined 0.7 →
  0.57 REVIEW: semantic-only evidence is held for a human/approval.
  This is the conservative reading of the v1.0 thresholds; if Roger
  or calibration later moves the thresholds, this boundary moves with
  them. It is a test assertion, not an accident.

## 3. Route for reliability (C3)

`health.py` — one SQLite table, `candidate_health`:

| Column | Meaning |
|---|---|
| `last_ok_at_ms` | Last successful call (ms epoch); NULL when never succeeded |
| `consecutive_failures` | Failures since the last success |
| `circuit_state` | `closed` / `open` / `half-open` |
| `opened_at_ms`, `total_calls`, `total_failures` | Bookkeeping |

Thresholds (reasoned, not fitted — no health history exists yet):

- **Open after 5 consecutive failures** — from the corpus itself
  (Circuit Breaker atom `atom_b0a6de309c024d77`: "After 5 failures →
  Open circuit").
- **Cooldown 60 s** — then half-open; one probe attempt. Probe
  success closes the circuit; probe failure re-opens it.
- **Stale after 3600 s (1 h)** — a candidate whose last success is
  older than this is *stale*. Staleness alone does NOT exclude a
  candidate with a clean record: in a local/batch system with no
  background heartbeat, treating every quiet candidate as unhealthy
  would deadlock routing (cold start could never choose anything).
  Staleness is surfaced in the filter report (`stale: true`) and only
  *excludes* a candidate when it also has a failure history. This is
  a deliberate deviation from the research report's stricter "stale
  counts as unhealthy" — recorded here so a later heartbeat job (G3)
  can tighten it once live heartbeats exist.
- A candidate with **no health row (never observed) is eligible** —
  cold start must be possible; "no evidence of failure" is not
  failure. Failures below the open threshold never exclude on their
  own. The router filters to healthy+capable candidates **before**
  scoring: unhealthy candidates are never scored and never attempted.
- Health is *live* in the only sense available here: `last_ok_at` is
  written by real call outcomes inside the cascade
  (`record_success` / `record_failure` after every attempt), never by
  a stored guess. `now_ms` is injectable so tests control time.

## 4. Ledger (event shape)

`ledger.py` — a hash-chained append-only JSONL log. Each line is a
complete event in the **Handoff Core event shape**
(`handoff-core/agios/events.py`): `event_id`, `seq`, `event_type`,
`subject_id`, `actor_id`, `payload`, `created_at_ms`,
`idempotency_key`, `previous_hash`, `event_hash`
(`SHA256(canonical_json(envelope))`, genesis `"GENESIS"`).

Why a local JSONL log instead of writing into the core ledger
directly: the core ledger lives in a SQLite DB owned by
`handoff-core` (its `connect()` factory, schema, single-writer
discipline). Importing it here would couple the cascade to that DB
file and package layout, and the cascade is also used standalone
(tests, demo, bucket routing) where no core DB exists. A JSONL log
keeps the cascade self-contained while staying replayable: each line
can be fed to `agios.events.append_event` with the same `event_type` /
`subject_id` / `payload` / `idempotency_key` and reproduce the chain.
`verify()` recomputes every hash in seq order and fails on any gap or
mismatch. Tamper-*evident*, not tamper-*proof* (same honest limit as
the core). Single-writer discipline; no locking implemented (the
safe-run guard owns that for pipeline runs).

## 4. Calibration bridge (W2, Dec 8, 2026)

`calibration_bridge.record_cascade_result(db, result, ranked)` wires a
completed cascade run into the calibration store, so cascade results
become calibratable evidence. It imports `calibration/store.py` as a
read-only library (never modified) and never writes to the cascade
ledger. Per run: every ranked candidate is re-scored deterministically
with `xovei_scoring.score` and recorded as a `kind='candidate'`
decision; outcomes go in with `source="routing_outcome"` and
`provenance="checker"` (verifier-measured, never router
self-assessment — router provenance would be excluded from weight
calibration). Decision ids are `cascade:<cascade_id>:<candidate>`;
outcome idempotency keys are `cascade-outcome:<cascade_id>:<candidate>`,
so recording twice changes nothing.

Status → outcome: `accepted` → winner `success`, each attempted
non-winner `failure` (verifier rejection reason, or handler failure,
in the detail); `failed_explicit` / `deadline_exceeded` → each
attempted candidate `failure`; no candidate ever attempted → the
first-ranked candidate gets `no_outcome` — a failure is never
invented for a candidate that never ran (a run with no eligible
candidates has nothing to record). A run whose result carries a
non-`None` authorization is refused outright.

`record` CLI command replays a ledger file's completed runs into a
calibration DB without re-running them (`python3 -m
router_cascade.cli record --ledger state/cascade_log.jsonl --db
<calibration db>`, idempotent). Ledger events carry score/decision
but not scorer factors, so replayed decisions are recorded from the
ledger's own values, marked `replayed_from_ledger`.

Honest limit: this wires outcomes in; it does NOT calibrate
anything — calibration still needs ≥ 30 checked outcomes before the
first auto-apply, and no weight or threshold changes here.

## Tests (33/22+11 pass)

Run from this directory: `python3 -m unittest discover -s tests -v`

| Test | What it proves |
|---|---|
| cascade escalates, stops at max depth | 4 candidates, all rejected → exactly 3 attempts, 4th never tried, `failed_explicit` |
| rejected-then-accepted attribution | Stage 0 rejected, stage 1 accepted → `winning_stage == 1`, ledger `stage_accepted` agrees, chain verifies |
| cheapest-first ordering | Cheap low-score candidate attempted before dear high-score one |
| failover exactly once | Two raising handlers → `failed_explicit`, 2 attempts, 3rd candidate never called |
| deadline stops cascade | 2 s handler vs 0.3 s deadline → `deadline_exceeded`, run bounded < 1.5 s |
| no eligible candidates | All gated → `failed_explicit`, zero attempts |
| circuit opens after 5 failures | 4 failures still eligible, 5th opens; half-open probe after cooldown; success closes |
| stale with failures vs stale clean | Stale + failures excluded; stale + clean record eligible |
| unknown candidate eligible | No health row → eligible (cold start) |
| reliability filter before scoring | Sick candidate (best score, cheapest) filtered out; never attempted |
| BM25 seeded exemplars | 170 seeded; INTAKE_REFINERY / DOCS / DATABASE picked, path `bm25` |
| BM25 paraphrase, no keyword hit | "rows in the store and how they link together" → DATABASE, path `bm25`, REVIEW |
| keyword fallback, no BM25 match | Partial seed (DOCS only); "sqlite database schema" → DATABASE, path `keyword`, ROUTE_PROPOSAL |
| fallback, nothing matches | "zebra xylophone quantum banana" → UNCLASSIFIED_BUT_INDEXED, path `fallback`, ABSTAIN |
| seed idempotent | Second seed inserts 0, skips 170 |
| verifiers | Schema / confidence / forbidden-pattern / broken-verifier-rejects |
| ledger chain + tamper | Chain verifies; editing one payload byte fails verification; idempotent replay returns the same event |
| bridge: accepted run | Winner `success` + loser `failure` recorded from real re-scored decisions; real checker judges winner `correct`, loser `wrong` |
| bridge: call failure | Raising handler → `failure` with handler reason in the detail |
| bridge: all rejected | 3 attempted → `failure` each; 4th never attempted → skipped, never labelled a failure |
| bridge: no-attempt run | Deadline before stage 0 → first-ranked candidate `no_outcome`, never a failure |
| bridge: no eligible candidates | All gated → nothing recorded |
| bridge: idempotency | Same run recorded twice / ledger replayed twice → identical row counts |
| bridge: authorization refused | Result carrying an authorization → `ValueError`, nothing recorded |
| bridge: ledger untouched | Cascade ledger file byte-identical after bridge + replay; chain still valid |
| bridge: CLI `record` | Ledger replayed into a calibration DB via the CLI, idempotent; authorized run refused with exit 1 |

Existing scorer untouched: `python3 -m unittest discover -s tests`
in `xovei-router/` still passes **30/30**.

CLI smoke test (run from this directory):
`python3 -m router_cascade.cli demo` — cheap→rejected,
mid→rejected, strong→accepted at stage 2; ledger chain valid (5
events). `route-atom --text "sqlite database schema design"` →
DATABASE, 0.675, ROUTE_PROPOSAL, path `bm25`.

## Design notes carried from the corpus

- **C5 (MoE ≠ request routing):** design note only — AGIOS does not
  need an MoE. Nothing in this module imports MoE terminology or
  patterns; candidates are whole engines/workflows, routed per
  request.
- **C2's alternative** (in-Python BM25 instead of FTS5) was not
  needed: FTS5 `bm25()` is already in the binary and already used by
  `dual-db`.
- **G2's bulkhead** is not implemented: one candidate at a time, in
  order. A bulkhead matters when candidates run in parallel; the
  cascade is deliberately serial.

## What is still open

- **No real candidates yet.** Handlers in tests/demo are toy
  callables. The first real caller (extractor / DB / engine) will
  need a handler adapter per candidate type, plus real `cost` values
  (measured time/battery/compute, not the 1.0 default).
- **Calibration:** thresholds (0.65/0.45), the 0.7/0.3 blend, the
  health thresholds (5 / 60 s / 3600 s), and the 0.7 confidence bar
  are reasoned, not fitted. The calibration loop (`calibration/`) is
  the path to fitting them — it needs ≥ 30 checked cascade outcomes
  first. The ledger events and decision records are the evidence it
  will consume; wiring cascade outcomes into the calibration outcome
  store is not done here.
- **Config versioning (G5):** exemplar phrases, stopwords, and health
  thresholds are module constants, not a versioned config store. The
  exemplar version string is recorded on every routing; moving the
  constants behind a versioned config (and a `config diff` command)
  is a follow-on.
- **Heartbeat (G3):** no background heartbeat writes health rows
  yet, which is why staleness is lenient (see §3). A heartbeat job
  would let the stale rule tighten to the research report's stricter
  form.
- **Ledger replay into the core:** the JSONL events are shaped for
  it, but no importer exists yet. Until one does, the cascade log
  and the core ledger are two separate chains — verify both.
- **Half-open probe concurrency:** a half-open candidate is eligible
  for one probe; two concurrent cascades could both probe it. The
  cascade is single-writer/single-run in practice today; a probe
  lock belongs with the first concurrent caller.
