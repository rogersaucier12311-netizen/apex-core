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
  goes to human REVIEW. 35/35 tests pass. UNCALIBRATED — no real
  outcome data yet; scores never grant permission.
- **`extractor/` — Atomic extractor repair, Step 1 (2026-12-02):**
  content-addressed atom IDs (`atom_` + SHA-256), cross-run checkpoint
  dedup (a second run over the same files emits 0 new atoms — the RC-2
  duplication fix), real pure-stdlib PDF text extraction, and
  per-file ok/partial/failed reporting. 26/26 tests pass. Proven on
  a real run: 7,615 atoms from 37 corpus files, 0 duplicates.
- **`dual-db/` — Canonical dual-database, Step 2 (2026-12-02):**
  `atomic_library.db` (atoms + sources + FTS5) and `continuity.db`
  (hash-linked append-only ledger), with the read-back blocker solved:
  one `readback(atom_id)` returns atom + source + ledger events +
  links. 10/10 tests pass. N-04 one-store APPROVED 2026-12-02 (Roger);
  the migration code is in `one-store/` below.
- **`graph-engine/` — Graph engine core (2026-12-02):** working
  graph core, explicitly not the full AAGE: deterministic typed edges,
  BFS/path/components, chains materialized as composite atoms with
  stable IDs, SQLite persistence with exact save/load round-trip.
  20/20 tests pass.
- **`router-cascade/` — Router follow-ons (2026-12-02):** cascade routing
  with a verifier (cheapest first, escalate on rejection, max depth 3,
  30 s deadline), BM25 semantic bucketing over 170 exemplars
  (0.7·BM25 + 0.3·keyword), route-for-reliability with a health table.
  22/22 tests pass.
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
  Roger's Q1 ruling (7,615 atoms, 0 quarantined, 0 drift). 32/32 tests
  pass. Note: the ~280 MB store itself is not pushed (GitHub's 100 MB
  limit) — rebuild it on demand from the migration code.
- **`triladderal/` — Tri-Ladderal binding skeleton, Step 4 (2026-12-02):**
  Oct 15 rulings canonical, definition parameterized pending Roger's
  family pick. 42/42 tests pass.
- **`acls/` — ACLS code skeleton, Step 5 (2026-12-02):** SIDED/SIDID/TRIAD
  from the Oct 15 rulings. 35/35 tests pass.
- **`rre/` — Recursive Research Engine executable (2026-12-02):** RRE v2.0
  methodology as a runnable stdlib tool with CLI. 79/79 tests pass.
- **`shed-bridge/` — Shed LoRa/WiFi bridge (2026-12-02):** MicroPython
  firmware + config + runbook + host-side simulation tests. 94/94 tests
  pass. Needs real hardware to verify. Since 2026-12-06 the firmware
  refuses to boot on `LORA_KEY = None` unless `ALLOW_PLAINTEXT = True` is
  set deliberately, and the host accepts datagrams only from the
  configured bridge address.
- **`revenue/gig_hunter/` — Freelance finder (2026-12-06):** promoted
  from the public `proof-of-work` repo. Finds and ranks Freelancer.com
  listings, tracks bids in a JSON ledger, fills a proposal template. Never
  bids, never sends. 65/65 tests pass. The only component here with a
  path to revenue that does not need a market thesis.

## Documents that constrain the code

- **`SECURITY.md`** — no secrets, ledger integrity, one-scorer rule, the
  llama.cpp RPC mandate (trusted VLAN, `ufw` default-deny on 50052,
  `CUDA_VISIBLE_DEVICES` pinning), and what "wipe" is allowed to mean.
- **`docs/CANONICAL_TOPOLOGY.md`** — the corpus describes four
  topologies; this says which one touches code (only the Triladderal
  level registry), which one has real numbers (the CONTINUITY MANIFEST),
  and which two are retained only for their security content.
- **`docs/DEVICE_SANITIZATION.md`** — replaces the Ghost Protocol "zero
  forensic residue" claim, which is retracted there, with a verified
  erase procedure.
- **`BUILD_STATE.md`** — current rules and the revenue de-scope ruling
  (flash loans, 500:1 forex, gift-card arbitrage are out of scope).
- **`AUDIT_REPORT_2026-12-06.md`** — the findings these documents answer.

Run the core tests:

```sh
cd handoff-core
python3 -m unittest discover -s tests -v
python3 -m agios.cli --db ./state/continuity.db init
python3 -m agios.cli --db ./state/continuity.db health
```

Run every subproject's suite (16 of them, from the repo root):

```sh
for d in acls calibration dual-db extractor graph-engine handoff-core \
         observability one-store resilience router-cascade rre safe-run \
         shed-bridge simulation triladderal xovei-router; do
  ( cd "$d" && PYTHONPATH=..:. python3 -m unittest discover -s tests \
      >/dev/null 2>&1 && echo "PASS $d" || echo "FAIL $d" )
done
```

`revenue/gig_hunter` is not in that loop (it uses `-p 'test_*.py'` in
`tests/`); run it with `cd revenue/gig_hunter && python3 -m unittest
discover -s tests -p 'test_*.py'`.

Some suites skip tests that need machine-local fixtures (corpus dumps,
the original 2026-05-21 RSOS package). A skip names the path it wanted;
it is not a pass and not a failure.

## Rules for this repo

- Never overwrite an existing `continuity.db`.
- No route score grants permission; approvals are exact-plan records.
- No network calls, model calls, or external actions in the core.
- Public proof-of-work lives in the separate public repo
  `proof-of-work`; this repo holds the key build pieces.
