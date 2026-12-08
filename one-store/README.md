# AGIOS V1 — One-Store (N-04 Migration)

**Status: BUILT + TESTED — see "What the tests prove" below.**
Staged under `~/workspace/github-apex-core/one-store/` only. **NOT pushed to GitHub.**
Stdlib-only Python (`sqlite3`, `json`, `hashlib`, `argparse`). No secrets anywhere.

This is the one-store migration of the canonical dual-db pair
(`dualdb-1`: `atomic_library.db` + `continuity.db`), approved by
Roger on 2026-12-02 (N-04), with the re-extraction route ruled by
his Q1 decision the same day (see "Migration — Option A" below).
One SQLite file (`agios_store.db`) holds BOTH the atom store and
the continuity ledger. It is a **migration, not a rewrite**: same
atom JSON contract, same ledger envelope, one file instead of two.
The only structural change is that references the dual-db module
enforces in code (because SQLite foreign keys cannot span two
files) become real schema foreign keys here.

## Files

| File | What it is |
|---|---|
| `one_store.py` | The whole module: schema, ingest, ledger, readback, verify, search, links, backup, migration from the pair, migration framework, apply-decisions, cutover, CLI |
| `near_dup.py` | Near-duplicate detection (F2): same rules/thresholds as `dual-db/near_dup.py`, standalone copy — faster `simhash64` (bit-identical, proven by parity test) and a count-based `find_candidates` (same scores, proven identical) |
| `entities.py` | Stable entity identity (F1): same rule/namespace as `dual-db/entities.py`, standalone copy |
| `tests/test_one_store.py` | Core store tests: init, ingest/readback, re-ingest, ledger, FK enforcement, strict contract, links, supersedes, review actions, FTS, near-dup, entities, backup, CLI |
| `tests/test_migration.py` | Full-corpus tests: 7,615-atom ingest, ledger, readback, `migrate_from_pair` end to end, pre-gate rejection, schema-migration round-trip |
| `tests/test_parity.py` | Parity proofs vs `dual-db/` (read-only comparison): SimHash, near-dup helpers + candidates/decisions, entity identity, atom id/hash rules, ledger envelope |
| `tests/test_cutover.py` | Apply-decisions + cutover tests (Dec 8, 2026): F2 decisions on a small migrated store, idempotency, head/rule-version guards, cutover pass/fail, pointer contents, non-destructive rollback |
| `CUTOVER_2026-12-08.md` | Cutover procedure, the F2-decisions step, the pointer file, rollback — and the plain statement that cutover is NOT executed against the staged store in this run |
| `MIGRATION_RUN_REPORT_2026-12-02.md` | The migration run report: re-extraction counts, quarantine, deltas vs the pair, checklist results |

## Schema — `agios_store.db` (schema `onestore-1`)

```sql
schema_meta(key TEXT PK, value TEXT NOT NULL)
  -- schema_version = 'onestore-1'; on a migrated store also
  -- migrated_from = 'dualdb-1', migrated_at, source_pair_sha256_*
migration_history(version TEXT PK, applied_at TEXT, from_version TEXT,
                  method TEXT, source_sha256 TEXT, notes TEXT)
atoms(id TEXT PRIMARY KEY, content TEXT, content_hash TEXT,
      atom_type TEXT, source_path TEXT, source_sha256 TEXT,
      source_offset INTEGER, run_id TEXT, extracted_at TEXT,
      defensive INTEGER, quality_reason TEXT,
      supersedes TEXT REFERENCES atoms(id) ON DELETE RESTRICT,
      extractor_version TEXT, confidence REAL, norm_hash TEXT,
      status TEXT CHECK(status IN ('active','superseded',
                                   'contradicted','needs_review')),
      valid_from TEXT, valid_to TEXT,
      FOREIGN KEY(source_sha256, source_path)
          REFERENCES sources(source_sha256, source_path)
          DEFERRABLE INITIALLY DEFERRED)
sources(source_sha256 TEXT, source_path TEXT,
        first_seen TEXT, last_seen TEXT, atom_count INTEGER,
        PRIMARY KEY(source_sha256, source_path))
events(id TEXT UNIQUE, seq INTEGER PRIMARY KEY,  -- gap-free, 1..n
       ts TEXT, kind TEXT, payload TEXT,          -- payload: canonical JSON
       prev_hash TEXT, hash TEXT)
links(from_atom TEXT REFERENCES atoms(id) ON DELETE RESTRICT,
      to_atom TEXT REFERENCES atoms(id) ON DELETE RESTRICT,
      relation TEXT, created_at TEXT,
      PRIMARY KEY(from_atom, to_atom, relation))
atoms_fts  -- FTS5 virtual table over atoms.content (external content,
           -- kept in sync by INSERT/DELETE/UPDATE triggers)
atom_shingles(atom_id TEXT REFERENCES atoms(id) ON DELETE RESTRICT,
              shingle TEXT, PRIMARY KEY(atom_id, shingle))
atom_simhash(atom_id TEXT PRIMARY KEY REFERENCES atoms(id)
             ON DELETE RESTRICT,
             simhash INTEGER, b0, b1, b2, b3 INTEGER)
entities(id TEXT PRIMARY KEY, name TEXT, normalised_name TEXT)
atom_entities(atom_id TEXT REFERENCES atoms(id) ON DELETE RESTRICT,
              entity_id TEXT REFERENCES entities(id) ON DELETE RESTRICT,
              mention TEXT, PRIMARY KEY(atom_id, entity_id, mention))
-- indexes: atom_type, source_sha256, run_id, supersedes,
--   extractor_version, norm_hash, status, shingle, simhash b0..b3,
--   atom_entities(entity_id), links from/to, events(kind)
```

### Foreign keys — the point of the migration

| Reference | Enforcement now |
|---|---|
| `atoms.supersedes` → `atoms(id)` | Real FK, `ON DELETE RESTRICT` |
| `atoms.(source_sha256, source_path)` → `sources(...)` | **New real FK**, composite, `DEFERRABLE INITIALLY DEFERRED` — ingest writes atoms first and upserts `sources` afterwards in the same transaction (the per-source `atom_count` is only known once the atom loop has run); deferring to commit preserves that proven write order while still enforcing the reference. A row cannot commit naming a source with no `sources` row. |
| `links.from_atom` / `links.to_atom` → `atoms(id)` | **New real FKs**, `ON DELETE RESTRICT` |
| `atom_shingles` / `atom_simhash` / `atom_entities` → parents | Real FKs, `ON DELETE RESTRICT` |
| Event-payload atom references (`$.atom_id`, `$.from_atom`, …) | **Residual, code/audit-enforced** — SQLite cannot FK into JSON text. Audited by `verify_migration` check V-7 after migration and after every ingest. Do not pretend this is enforced. |
| Events ↔ atoms via `run_id` | **Residual** — `run_id` is not a keyed entity. Audited via V-7. |
| `sources.atom_count` ↔ actual atom count | **Residual** — denormalised counter. Verified by V-5. |

Every FK is `ON DELETE RESTRICT`. Nothing in this store is ever
deleted (append-only intent), so a delete that would orphan
provenance fails loudly, never cascades. There is no `ON DELETE
CASCADE` anywhere, and no `ON UPDATE CASCADE` (ids are deterministic
content hashes / uuid5s; they never change). `PRAGMA foreign_keys=ON`
is mandatory on every connection (set unconditionally by
`connect()`); `verify_migration` check V-8 proves the FKs enforce
and that the pragma is what protects the store (ghost-link attempt
fails with FKs on, succeeds with FKs off on a scratch copy).

## The fixed atom contract

Exactly the contract the extractor builds to — do not redesign it.
Same as `dual-db/dual_db.py`, same deterministic id, same
`content_hash` rule (`sha256(canonical_text(content))`, canonical =
stripped, internal whitespace collapsed to single spaces):

```json
{"id": "atom_" + sha256_hex(content)[:16],
 "content": "...", "content_hash": sha256_hex(content),
 "atom_type": "...", "source_path": "...",
 "source_sha256": "<64 hex>", "source_offset": 0,
 "run_id": "...", "extracted_at": "2026-12-02T05:00:00Z",
 "quality": {"defensive": false, "reason": null},
 "extractor_version": "extractor/1.1",
 "confidence": 1.0}
```

**`extractor_version` and `confidence` are required on every atom,
no exceptions.** There is no legacy exemption anywhere in this
module — no flag, no parameter, no code path. Pre-gate atoms (the
2026-12-01 `atoms.jsonl`, which carries neither field) are rejected
by `validate_atom()`; the migration rejects the pre-gate file the
same way (proven by test). That is Roger's Q1 ruling (2026-12-02
00:43 EST): re-extract, no exemption. The two columns stay nullable
in the schema only so the store can *describe* pre-version atoms;
ingest never writes NULL there.

## Ledger envelope

Byte-identical to dual-db: `hash =
sha256(canonical_json({id, seq, ts, kind, payload, prev_hash}))`;
first event's `prev_hash` is `"GENESIS"`; `seq` gap-free from 1.
Event kinds: `ingest`, `atom_stored`, `extraction`, `link_added`,
`atom_superseded`, `atom_merged`, `near_duplicate_flagged`,
`atom_contradicted`, plus `migration` (new — the migration event;
`verify_chain` does not switch on kinds, so the chain is
unaffected). `verify_chain()` replays the ledger end to end and
fails on the first bad link (`prev_hash` mismatch, recomputed hash
mismatch, or `seq` gap).

## Dedup and append-only

* Dedup is by `id`: `INSERT OR IGNORE`. Re-ingesting the same atoms
  adds **0 rows** (proven by test on the full 7,615-atom set, twice).
* Atoms are **never updated in place**. A corrected atom is a new row
  with `supersedes` pointing at the old id. `readback()` reports
  `supersedes` and `superseded_by`.
* Single-writer discipline: one `connect()` factory — WAL mode,
  `synchronous=NORMAL`, `busy_timeout=30000`, `foreign_keys=ON`.
  All writes go through `BEGIN IMMEDIATE` transactions. No ATTACH
  anywhere — one connection, one transaction covering atoms +
  sources + events + links.

## Read-back

`readback(atom_id, store_path)` — one call, one connection, one
file — returns the atom **and** its source row **and** its ledger
events **and** its links **and** its entities:

```python
{"atom": {...},                       # full atoms row (+ quality object)
 "sources": [{...}],                  # the source row it came from
 "events": [{...}],                   # atom_stored + link events for it
                                      # + ingest/extraction events for its run_id
 "links": {"outgoing": [...], "incoming": [...]},
 "entities": [{...}],
 "supersedes": "<id>" | None,
 "superseded_by": ["<id>", ...]}
```

Unknown id → `{"atom": None, ...}` with empty lists, no exception
(CLI exits 1).

## Ingest

`ingest <atoms.jsonl> --db FILE` (or `ingest_file(path, store,
batch_size=None)`):

1. Parse + validate the **whole file up front** against the contract —
   a violation rejects the file before any write.
2. Write in batches (`batch_size`, default = whole file). Each batch is
   **ONE transaction**. A failed batch rolls back cleanly (proven by
   test).
3. Near-dup index + decisions (F2/F3) run per newly stored atom, as
   in dual-db: normalised-hash / Jaccard ≥ 0.95 auto-merge
   (`superseded` + `alias-of` link + `atom_merged` event), Jaccard ≥
   0.80 or SimHash Hamming ≤ 3 flags `needs_review` (`related` link
   + `near_duplicate_flagged` event). Nothing is ever auto-deleted.
4. Returns `{received, stored_new, skipped_duplicate, batches, sources}`.

## Commands

```bash
python3 one_store.py init     --db agios_store.db
python3 one_store.py ingest   atoms.jsonl --db agios_store.db [--batch-size N]
python3 one_store.py readback atom_1b8e7fdac30d8f73 --db agios_store.db [--json]
python3 one_store.py verify   --db agios_store.db   # exit 1 if chain broken
python3 one_store.py search   "ladder atoms" --db agios_store.db [--limit N]
python3 one_store.py link     <from> <to> <relation> --db agios_store.db
python3 one_store.py backup   --db agios_store.db --dest DEST [--no-check]
python3 one_store.py stats    --db agios_store.db
python3 one_store.py schema   --db agios_store.db   # version + migration history
python3 one_store.py list-version extractor/1.1 --db agios_store.db
python3 one_store.py review   --db agios_store.db   # atoms awaiting human review
python3 one_store.py mark-superseded <id> --db agios_store.db [--by <id>]
python3 one_store.py mark-contradicted <id> --db agios_store.db [--by <id>]
python3 one_store.py reindex  --db agios_store.db   # rebuild near-dup index
python3 one_store.py entity   <atom_id> <name> --db agios_store.db [--mention TEXT]
python3 one_store.py migrate  --lib atomic_library.db --cont continuity.db \
    --jsonl <fresh re-extracted atoms.jsonl> --db agios_store.db \
    [--batch-size 1000]
python3 one_store.py apply-decisions --db agios_store.db \
    --expected-head <migration ledger head> [--rule-version f2-1.0]
python3 one_store.py cutover --db agios_store.db \
    --lib atomic_library.db --cont continuity.db \
    [--manifest cutover.json] [--pointer ../CANONICAL_STORE.json]
python3 one_store.py rollback --pointer ../CANONICAL_STORE.json \
    --lib atomic_library.db --cont continuity.db
```

## Apply-decisions + cutover (Dec 8, 2026)

The migration preserves the pair's statuses exactly (all active)
and does NOT apply the F2 decisions — that is a separate,
ledger-recorded step, and cutover is a separate promotion after
it. See `CUTOVER_2026-12-08.md` for the full procedure.

* **`apply-decisions`** replays the F2 near-dup decisions the
  normal ingest path would have made, over all atoms currently
  `active`, in sorted-id order (the migrated store has no ingest
  order left; sorted-id replay preserves the normal path's
  asymmetry — one decision per atom, earlier atom canonical — and
  makes merge cycles impossible). Every decision gets its own
  `near_dup_decision_applied` ledger event (atom id, decision,
  candidate, Jaccard / Hamming, rule version `f2-1.0`), plus one
  `near_dup_decisions_applied` summary event. It refuses to run
  unless the ledger head equals the `--expected-head` passed
  explicitly (the migration head — never guessed), and a second
  run with the same head and rule version is a no-op (idempotent).
  Counts are deterministic for a given store but can differ
  slightly from a decisions-on ingest of the same atoms, because
  the replay order is not the ingest order — the same tie-break
  class of divergence as README divergence 5. Measured on a copy
  of the staged Dec 2 store: see `CUTOVER_2026-12-08.md`.
* **`cutover`** re-verifies the store against the pair (checks
  C-1..C-10 — same spirit as the migration's V-1..V-10, with the
  pass criteria adjusted for a decisions-applied store: events
  `>= pair + 1`, links `>= pair`, no all-active expectation) and,
  on pass, writes a `cutover.json` manifest next to the store and
  updates the `CANONICAL_STORE.json` pointer at the repo root.
  On ANY check failure it writes nothing and exits non-zero.
  C-4 checks FTS5 three ways (docsize count, FTS5
  integrity-check, XOVEI id set) because `COUNT(*) FROM
  atoms_fts` on an external-content FTS5 table counts the content
  table's rows, not the indexed docs — it cannot detect a missing
  index row (proven by test).
* **`rollback`** rewrites only the pointer file, back to the pair.
  It moves or deletes no data; the one-store file and the pair
  are left exactly as they were, and the previous pointer is
  preserved in the new pointer's `previous` field.

**Cutover is implemented and tested, NOT executed against the
staged store in this run.** The staged `agios_store.db` is still
exactly as-migrated (all active, 7,618 events); executing
apply-decisions + cutover against it needs the coordinator's
call. The staged 280 MB file still cannot be pushed to GitHub
as-is (100 MB limit).

## Migration — Option A (Q1 ruling)

Roger's Q1 ruling (2026-12-02 00:43 EST): **re-extract the 37
source files; NO one-time exemption for the pre-gate
`atoms.jsonl`.** `migrate_from_pair(lib, cont, fresh_jsonl, dest)`:

0. Fingerprint the pair read-only (backup-API copies — the pair is
   never touched) and refuse if its chain is invalid.
1. Create the new file (`onestore-1`), stamp provenance in
   `schema_meta` (`migrated_from`, `migrated_at`,
   `source_pair_sha256_*`).
2. Ingest the FRESH jsonl, in batches, with ledger events and
   near-dup decisions suppressed (see "Divergences" — the pair's
   ledger is copied verbatim instead, so re-emitting events would
   collide on `seq`/`id`, and decisions without ledger events
   would be a provenance hole).
3. Copy the ledger verbatim (same `id`/`seq`/`ts`/`kind`/`payload`/
   `prev_hash`/`hash`) and verify the chain head still equals the
   pair's head.
4. Append one `migration` event (seq = pair events + 1) with the
   method, counts, pair fingerprints, fresh run id, extractor
   version, and the re-extraction deltas vs the pair.
5. Record the `migration_history` row (same transaction as the
   version stamp).
6. Run the verification checklist (`verify_migration`, V-1..V-10;
   V-12 is the live re-ingest proof, run separately because it
   appends an `ingest` event; V-11 is the `backup` restore drill).

### The re-extraction (this migration)

Run 2026-12-02 by this module's worker, fresh checkpoint, gated
extractor v1.1, run id `reextract-20261202`, same 37 files as the
first processing run (`slice_all.txt`):

| Metric | Before (pair / pre-gate JSONL) | After (fresh re-extraction) |
|---|---|---|
| Files in | 37 | 37 |
| Files ok / partial / failed | 24 / 13 / 0 | 24 / 13 / 0 |
| Atoms emitted | 7,615 | **7,615** |
| Distinct ids | 7,615 | 7,615 |
| Atom ids missing vs pair | — | **0** |
| Atom ids extra vs pair | — | **0** |
| Per-file atom counts | — | identical, all 37 files |
| `extractor_version` | none (pre-gate) | `extractor/1.1` on all 7,615 |
| `confidence` | none (pre-gate) | 1.0 on all 7,615 |
| Defensive atoms | 2 | 2 |
| Quarantined atoms | — | **0** (no quarantine.db created) |
| Sources | 36 | 36 |

**Zero drift.** The re-extraction reproduces the pair's atoms
exactly (same ids, same content hashes), independently confirmed
against the follow-on coordinator's own gated re-extraction
(`processing-run-2026-12-01-followons/atoms.jsonl`, run
`followons-1`): identical id sets and content hashes. The only
fields that differ are the ones a re-extraction must change:
`run_id` (`run1-20261201` → `reextract-20261202`), `extracted_at`
(new timestamps), and the newly stamped `extractor_version` /
`confidence`. Full detail: `MIGRATION_RUN_REPORT_2026-12-02.md`
and `re-extract-2026-12-02/report_extract.json`.

### What the migration produces

For the canonical pair (7,615 atoms, 36 sources, 7,617 events, 0
links, head `0cdaad1c…`):

* New file: 7,615 atoms, 36 sources, **7,618 events** (7,617 copied
  verbatim + 1 `migration` event, seq 7618), 0 links.
* Chain valid; head before the migration event is the pair's head
  `0cdaad1c…`.
* All atoms `active`, all stamped `extractor/1.1` (V-10).
* `migration_history`: one row (`onestore-1`, from `dualdb-1`,
  method `re-ingest`).
* The pair is preserved read-only as the rollback artifact; the
  migration never writes to it (proven by test: fingerprints
  unchanged after migration).

## Schema versions and migrations (Roger's N-04 condition)

The schema stays **versioned and migratable, never frozen**:

1. A version is always recorded (`schema_meta.schema_version`).
2. Every change is a numbered migration (`onestore-1 →
   onestore-2`, …), applied in order, never skipped, never twice.
3. Migrations are additive-first (`ALTER TABLE ADD COLUMN`).
   Destructive changes need the SQLite 12-step table rebuild, a
   backup first, and a stated reason recorded in
   `migration_history` (including where removed data went).
4. Migrations are tested on a copy before the live file
   (backup → apply to copy → run the §6 checklist → promote).
5. Old data stays readable; the ledger is append-only across
   migrations — a migration never rewrites event hashes.

Mechanism: `register_migration(from, to, apply_fn, notes)` +
`apply_migrations(store, target)` (each step in its own transaction
together with its `migration_history` row and the version stamp;
the ledger is re-verified after the last step). A migration step
must never touch `schema_meta` / `migration_history` itself and
must never rewrite event hashes. The `onestore-1 → onestore-2`
round-trip is proven by test (additive column, backfill, version
stamp, history row, chain still valid, re-apply is a no-op, a gap
is refused).

## Divergences from the design spec

(`ONE_STORE_MIGRATION_SPEC_2026-12-02.md`, workstream A. The spec
is the design input; where code and spec disagree, this section is
the record. Nothing here was silently absorbed.)

1. **Option A, not Option B — decided by Roger's Q1 ruling
   (2026-12-02 00:43 EST), not by this module.** The spec left Q1
   open with a recommendation for Option A; Roger ruled
   re-extract, no exemption. The migration therefore ingests the
   fresh gated re-extraction, and the one-time legacy exemption
   the spec's Option B would have needed does not exist in this
   module at all (it was removed entirely, including from
   `validate_atom` — see "The fixed atom contract"). The spec's
   V-10 expectation under Option B (`by_version = {NULL: 7615}`)
   is superseded: V-10 now expects `{'extractor/1.1': 7615}`.
2. **Migration ingest suppresses ledger events and near-dup
   decisions** (`record_events=False, near_dup_decisions=False`).
   The spec's §4.3 step 3 (ingest) followed by step 4 (verbatim
   ledger copy) cannot both emit events — the copied events would
   collide on `seq`/`id` with the ones ingest just wrote. The
   pair's ledger IS the provenance, so it is copied verbatim and
   ingest writes atoms + sources + the near-dup index only.
   Decisions are suppressed for the same reason: a status flip
   with no ledger event explaining it would be a provenance hole.
   Consequence (recorded, not hidden): the migrated store
   preserves the pair's statuses exactly (all active, 7,615). The
   F2 decisions the normal ingest path would take on the same
   atoms (44 auto-merges, 194 needs_review — measured on the
   decisions-on ingest) are NOT applied by the migration; applying
   them later is a separate, ledger-recorded step, not part of
   this migration.
3. **Read-back under Option A: the copied `ingest` events do not
   join to re-extracted atoms by `run_id`.** The copied ledger's
   `ingest` events carry the old run id (`run1-20261201`); the
   atoms now carry the new run id (`reextract-20261202`). Readback
   still surfaces each atom's `atom_stored` event (joined by atom
   id); the `migration` event is the record of the new run. V-9
   therefore requires `atom_stored` but not `ingest`, and compares
   only the stable identity/content fields (`run_id`,
   `extracted_at`, `extractor_version`, `confidence`, `norm_hash`,
   `status` are listed as expected differences). The same
   run-id change affects V-7: the copied `ingest` events'
   `run_id` is accepted as known when a `migration` event records
   it as `previous_run_id` — documented history, not a dangling
   reference.
4. **`find_candidates` is count-based, not content-recomputed.**
   The dual-db version recomputes each candidate's shingles and
   SimHash from its content; at 7,615 atoms that path had not
   finished the corpus in 4 minutes (the bulk-load bottleneck).
   This module computes Jaccard from counts (`|A ∩ B|` via one
   GROUP BY, `|B|` via one GROUP BY) and Hamming from the stored
   SimHash — same formula, same scores, proven identical by
   `tests/test_parity.py` (same candidates, scores, decisions on
   a shared fixture store). `simhash64` is likewise faster
   (Counter + set-bit iteration, `2*S[bit] > N`) and bit-identical
   (proven on a 300-atom corpus sample).
5. **F2 decision counts differ by 1 atom from the follow-on
   dual-db integration run** (one-store: active 7,377 /
   needs_review 194 / superseded 44; dual-db run: active 7,376 /
   needs_review 194 / superseded 45). Root cause: the decision
   rule breaks ties between equally-scored candidates by pick
   order, and dual-db iterates a Python `set` (order varies run
   to run) while one-store iterates sorted ids (deterministic).
   A tie between a same-normalised-hash candidate and another
   candidate with equal Jaccard/Hamming can flip one atom between
   auto-merge and flag. The rule itself is identical; the
   tie-break is unspecified in both. One-store's counts are
   deterministic across runs (same input → same counts); dual-db's
   are not. Worth a follow-up: pin the tie-break in the rule
   (e.g. prefer the same-norm-hash candidate).

## Near-duplicate + conflict handling (F2/F3) and entities (F1)

Same rules as dual-db, same thresholds, same tables — see
`near_dup.py` / `entities.py` (standalone copies) and the dual-db
README's "Follow-ons" section. Auto-merge: Jaccard ≥ 0.95 or
identical normalised hash. Flag: Jaccard ≥ 0.80 or SimHash Hamming
≤ 3. SimHash alone never auto-merges. Nothing is ever auto-deleted.
`status` (`active` / `superseded` / `contradicted` /
`needs_review`), `supersedes`, `valid_from` / `valid_to`,
typed links (`supersedes` / `contradicts` / `related` /
`alias-of`), human review via `mark_superseded` /
`mark_contradicted`, review queue via `review`.

## What the tests prove

Run: `python3 -m unittest discover -s tests -v` → **44/44 pass**
(17m26s on the Dec 8 run; the full-corpus tests dominate the time —
the core + parity + cutover suites run in ~1 min).

| Suite | Tests | Result |
|---|---|---|
| `tests/test_one_store.py` | 19 | 19 pass |
| `tests/test_parity.py` | 6 | 6 pass |
| `tests/test_migration.py` | 7 | 7 pass |
| `tests/test_cutover.py` | 12 | 12 pass |
| **Total** | **44** | **44 pass** |

Full-corpus proofs (in `tests/test_migration.py`): fresh
re-extraction ingests 7,615 / 7,615 with 0 duplicates; re-ingest
stores 0; ledger valid (7,861 events on the decisions-on path:
7,615 `atom_stored` + 8 `ingest` + 44 `atom_merged` + 194
`near_duplicate_flagged`); read-back correct on first / last /
both defensive atoms (content hash and id re-verified against the
canonical rule); FTS `XOVEI` returns the same count as the pair;
migration end to end passes V-1..V-10 (V-12 live re-ingest proof:
`stored_new: 0`, `skipped_duplicate: 7,615`); pre-gate JSONL is
rejected by the migration; the pair's fingerprints are unchanged
after migration; backup/restore drill passes on the migrated store;
`onestore-1 → onestore-2` round-trip (additive column, backfill,
version stamp, history row, chain still valid, re-apply no-op, gap
refused).

## Still open / not done here

* **Canonical legacy state (C-673) / legacy importers (C-199):**
  unchanged from dual-db — needs the Lenovo audit and a legacy DB
  to map from. This module defines the one-store schema; it does
  not bless a legacy state or read any legacy schema.
* **No merge with handoff-core `agios/db.py`** — separate store,
  UUID atom ids; a merge would have to re-key every handoff-core
  atom (the RC-2 problem). The dual-db README's stance stands.
* **Downstream consumers of the pair** (graph engine, XOVEI router
  work, anything opening the pair by path) need their input path
  updated from `--dir` (pair) to the single file. The graph
  engine's `build` now accepts `--store FILE` (Dec 8, 2026 — a
  local SQLite read of the store's `atoms` table, proven equal to
  the JSONL build on the same atoms); other consumers are still
  on the pair. Cutover itself is implemented (`cutover` /
  `rollback`, pointer file, manifest — see `CUTOVER_2026-12-08.md`)
  but NOT executed against the staged store; that needs the
  coordinator's call.
* **F2 decisions on the migrated store** (see Divergence 2): the
  migrated store is all-active; the 44 merges / 194 flags the
  normal path would take are not applied by the migration. The
  ledger-recorded step that applies them now exists
  (`apply-decisions`, rule version `f2-1.0`, proven on a small
  migrated store and measured on a copy of the staged store — see
  `CUTOVER_2026-12-08.md`) but has NOT been run against the
  staged store; that needs the coordinator's call.
* **F2 tie-break** (see Divergence 5): pin the tie-break in the
  decision rule so dual-db and one-store agree atom-for-atom.
* **Scale beyond 7,615:** proven at this run's scale. The
  42,704-row RSOS library and multi-GB phone DBs are still
  unloaded into any canonical schema; bulk-load cost is now
  measured for the near-dup index (the count-based
  `find_candidates` + fast `simhash64` are the fixes that made
  the 7,615 ingest finish), but the 42,704 rebuild-vs-migrate
  call is unchanged.
* **Single file, single point of failure:** one file can corrupt
  (two files could break independently). Mitigation is the
  existing backup discipline (backup API + restore drill, V-11)
  and the preserved pair as rollback artifact; the backup cadence
  for the single file should be stated when the store goes live.
* **`/tmp` is a 512 MB tmpfs on this VM** — too small for a
  full-corpus store (a few hundred MB with WAL). The migration
  tests put their temp dirs on the workspace disk
  (`~/.one-store-test-tmp`, set via `TMPDIR` in
  `tests/test_migration.py`); anyone running the migration
  should keep the destination and scratch on the workspace disk,
  not `/tmp`.
