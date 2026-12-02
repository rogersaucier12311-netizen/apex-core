# AGIOS V1 — One-Store Migration Run Report (N-04 / Q1)

**Date:** 2026-12-02 (re-extraction 05:45 UTC; staged migration
completed 06:34 UTC)
**Decision:** N-04 one-store APPROVED by Roger, 2026-12-02 00:08 EST.
**Ruling applied:** Q1, Roger, 2026-12-02 00:43 EST — **re-extract the
37 source files; NO one-time exemption for the pre-gate atoms.jsonl.**
**Module:** `~/workspace/github-apex-core/one-store/` (`one_store.py`,
schema `onestore-1`). Staged only, **NOT pushed to GitHub.**
**This file:** the migration run report (re-extraction counts,
quarantine, deltas vs the pair, checklist results). The full
machine-readable migration report is
`migration_run_2026-12-02.json` in the same directory.

## 1. Re-extraction (Option A)

Command (fresh checkpoint — the old checkpoint would have skipped
everything as unchanged):

```bash
cd ~/workspace/github-apex-core
python3 -m extractor extract $(cat <run-dir>/slice_all.txt) \
  --out ~/workspace/goals/agios-v1-core-build/hidden_files/re-extract-2026-12-02/atoms.jsonl \
  --checkpoint ~/workspace/goals/agios-v1-core-build/hidden_files/re-extract-2026-12-02/checkpoint.json \
  --report ~/workspace/goals/agios-v1-core-build/hidden_files/re-extract-2026-12-02/report_extract.json \
  --run-id reextract-20261202
```

Extractor: current `extractor/` v1.1, quality gate on. Run time 7.8 s.
Output: `re-extract-2026-12-02/atoms.jsonl`
(sha256 `5eb102bb610dca6ee77f23f2988acf7f14c3e2fd9882c20ddc400acc8130be94`).

| Metric | Before (pair / pre-gate JSONL, run `run1-20261201`) | After (fresh re-extraction, run `reextract-20261202`) |
|---|---|---|
| Files in | 37 | 37 |
| Files ok / partial / failed / skipped-unchanged | 24 / 13 / 0 / 0 | 24 / 13 / 0 / 0 |
| Atoms emitted | 7,615 | **7,615** |
| Distinct ids | 7,615 | 7,615 |
| Atom ids missing vs pair | — | **0** |
| Atom ids extra vs pair | — | **0** |
| Per-file atom counts | — | identical, all 37 files |
| `extractor_version` | none (pre-gate) | `extractor/1.1` on all 7,615 |
| `confidence` | none (pre-gate) | 1.0 on all 7,615 |
| Defensive atoms | 2 | 2 |
| Quarantined atoms | — | **0** (no `quarantine.db` created — the gate quarantined nothing) |
| Sources (distinct `source_sha256`) | 36 | 36 |

**Zero drift.** The re-extraction reproduces the pair's atoms
exactly (same ids, same content hashes), independently confirmed
against the follow-on coordinator's own gated re-extraction
(`processing-run-2026-12-01-followons/atoms.jsonl`, run
`followons-1`): identical id sets and content hashes. The only
fields that differ are the ones a re-extraction must change:
`run_id` (`run1-20261201` → `reextract-20261202`), `extracted_at`
(new timestamps), and the newly stamped `extractor_version` /
`confidence`.

## 2. Migration

Command (staged artifact):

```bash
cd ~/workspace/github-apex-core/one-store
python3 one_store.py migrate \
  --lib  <run-dir>/db/atomic_library.db \
  --cont <run-dir>/db/continuity.db \
  --jsonl ~/workspace/goals/agios-v1-core-build/hidden_files/re-extract-2026-12-02/atoms.jsonl \
  --db   ~/workspace/github-apex-core/one-store/agios_store.db \
  --batch-size 1000 --quarantined 0
```

Exit code 0. Migration wall time 8m06s on this VM (mostly I/O wait;
earlier identical run: 1m10s — the VM's disk throughput varies
widely; user CPU ~39 s).

### The pair (source, preserved read-only)

| File | sha256 (on-disk, verifiable with `sha256sum`) | Rows |
|---|---|---|
| `atomic_library.db` | `58852c3a1355e18cafbd63a5ae0f5e7557c38d76b463acc85f740b32bb1c02e5` | 7,615 atoms, 36 sources |
| `continuity.db` | `0274942723a978f02248c89c711bb3a66a44c25c1e9a28a501d08f8af1450542` | 7,617 events, 0 links |

Pair ledger head before migration: `0cdaad1c…` (full:
`0cdaad1cb42cc23e29814038b655ed2b98aa8e59e3a9687571b3a41eee89bb5d`).
Pair files' mtimes unchanged (Dec 2 04:31 UTC) — the migration
never wrote to them. Note: the migration also records the
backup-API-copy hashes (`a4895f62…` / `4aa2963f…`); those are the
*logical* fingerprints — the backup API rewrites file layout, so
they differ from the on-disk hashes. The on-disk hashes above are
the ones to verify with `sha256sum`.

### The new store (`one-store/agios_store.db`, 293,974,016 bytes)

| Metric | Value |
|---|---|
| Atoms / sources / FTS5 rows | 7,615 / 36 / 7,615 |
| Events / links | **7,618** / 0 (7,617 copied verbatim + 1 `migration` event, seq 7618) |
| Ledger | valid, head `7627fc2c450aca3c55eeebfa110e54f5f4b91adda00bf835c8e2dda0c873609b` (the hash includes the migration event's timestamp, so it differs per run — expected) |
| Head before the migration event | `0cdaad1c…` = the pair's head |
| `by_status` | `{'active': 7615}` |
| `by_version` | `{'extractor/1.1': 7615}` |
| Defensive atoms | 2 |
| `needs_review` | 0 |
| Integrity / FK violations | `ok` / 0 |
| Schema version | `onestore-1` (`migrated_from: dualdb-1`, `migrated_at` stamped) |
| `migration_history` | 1 row (`onestore-1`, from `dualdb-1`, method `re-ingest`) |
| Migration event payload | `from_schema: dualdb-1`, `to_schema: onestore-1`, method `re-ingest (option A: re-extracted with extractor/1.1, quality gate on; Q1 ruling 2026-12-02)`, `ingest_run_id: reextract-20261202`, `previous_run_id: run1-20261201`, `extractor_version: extractor/1.1`, `quarantined: 0`, deltas `{atoms_before: 7615, atoms_after: 7615, missing: 0, extra: 0}` |

### Verification checklist (design spec §6)

| Check | Result |
|---|---|
| V-1 row counts match the pair | pass (7,615 / 36 / 7,618 / 0) |
| V-2 atom identity, both set directions | pass (0 missing, 0 extra) |
| V-3 no duplicates | pass (7,615 distinct ids, 7,615 distinct content hashes) |
| V-4 FTS5 intact | pass (7,615 FTS rows; `XOVEI` search: 1,217 atoms, same ids as the pair) |
| V-5 source counters reconcile | pass (`SUM(atom_count)` = 7,615) |
| V-6 ledger valid, head known | pass (7,618 events; head before migration event = pair head `0cdaad1c…`) |
| V-7 payload references resolve | pass (0 dangling; the copied `ingest` events' old run id is accepted as the migration event's recorded `previous_run_id`) |
| V-8 FK enforcement proof | pass (`foreign_key_check` empty; ghost link, ghost source at commit, and delete-of-indexed-atom all fail; FKs-OFF control succeeds on scratch) |
| V-9 read-back sample vs pair | pass (16 atoms sampled: first/last by id, both defensive, one per atom type; stable fields identical; `atom_stored` event present) |
| V-10 integrity + stats | pass (`ok`, all active, all `extractor/1.1`, 0 needs_review) |
| V-11 backup / restore drill | **pass** — backup `293,974,016` bytes to `one-store/backup-2026-12-02/`; restore check: ledger valid (7,618 events), counts match, sample readback ok |
| V-12 idempotency re-proof | **pass** — re-ingest of the same fresh file against a backup copy: `received 7,615, stored_new 0, skipped_duplicate 7,615`; chain still valid afterwards (7,626 events = 7,618 + 8 batch `ingest` events). Run against a copy, not the staged file, so the staged file stays exactly as-migrated (7,618 events). |

Overall: **passed** (V-12 reported as pending in the migration
report because it appends events; it was run separately, above).

### Read-back spot checks on the staged store

First atom by id (`atom_00041351707fc62a`), last atom by id
(`atom_fffcd7e6fa9c050f`), both defensive atoms
(`atom_d2047ed9a8231494`, `atom_e28872da020037e2`): each returns
its atom + 1 source row + its `atom_stored` event. (No `ingest`
event joins to these atoms — expected under Option A, see
README divergence 3: the copied `ingest` events carry the old
run id.)

## 3. What the normal ingest path does differently (recorded, not hidden)

The migration preserves the pair's statuses exactly (all active).
The normal ingest path (events + near-dup decisions on) run over
the same fresh 7,615 atoms produces **active 7,377 /
needs_review 194 / superseded 44** (proven by test). The 44
auto-merges and 194 flags are the F2 layer working as designed on
re-attestations in the corpus — they are NOT applied by the
migration, because migration ingest suppresses decisions (a status
flip with no ledger event explaining it would be a provenance
hole; the pair's ledger is copied verbatim instead). Applying
those decisions to the migrated store later is a separate,
ledger-recorded step.

One atom of difference vs the follow-on dual-db integration run
(dual-db: active 7,376 / superseded 45): the F2 rule breaks ties
between equally-scored candidates by pick order, and dual-db
iterates a Python `set` (order varies run to run) while one-store
iterates sorted ids (deterministic). The rule is identical; the
tie-break is unspecified in both. See README divergence 5.

## 4. Artifacts

| Artifact | Path |
|---|---|
| Migrated store (staged, not pushed) | `~/workspace/github-apex-core/one-store/agios_store.db` (293,974,016 bytes) |
| Machine-readable migration report | `~/workspace/github-apex-core/one-store/migration_run_2026-12-02.json` |
| Backup (V-11) | `~/workspace/github-apex-core/one-store/backup-2026-12-02/agios_store.db` |
| Fresh re-extraction | `~/workspace/goals/agios-v1-core-build/hidden_files/re-extract-2026-12-02/` (`atoms.jsonl`, `checkpoint.json`, `report_extract.json`) |
| Pair (untouched rollback artifact) | `~/workspace/goals/agios-v1-core-build/hidden_files/processing-run-2026-12-01/db/` |

**Size flag for the coordinator:** the staged `agios_store.db` is
~280 MB. GitHub refuses files over 100 MB in a normal push — this
file cannot be pushed to GitHub as-is. Decide separately: keep it
staged locally, move it to Drive, use Git LFS, or rebuild it on
demand (the migration is deterministic and reproducible from the
pair + the fresh JSONL; the test suite rebuilds it in temp dirs).

## 5. Still open / not done here

* Cutover: downstream consumers of the pair (graph engine, XOVEI
  router work) still open the pair by path; they need their input
  path updated before any cutover. This migration does not change
  those consumers, and the staged file is not yet canonical.
* F2 decisions on the migrated store (§3): not applied; needs a
  separate ledger-recorded step if wanted.
* F2 tie-break: pin it in the decision rule so dual-db and
  one-store agree atom-for-atom.
* The pre-gate `atoms.jsonl` remains what it was: a pre-gate file.
  It is rejected by this module (proven by test). Do not ingest it.
