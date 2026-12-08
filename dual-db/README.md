# AGIOS V1 — Canonical Dual-Database (Step 2)

**Status: BUILT + TESTED — 105/105 tests pass** (`python3 -m unittest discover -s tests -v`).
Staged under `~/workspace/github-apex-core/dual-db/` only. **NOT pushed to GitHub.**
Stdlib-only Python (`sqlite3`, `json`, `hashlib`, `argparse`). No secrets anywhere.

Follow-ons built 2026-12-02 (F1/F2/F3/F5): near-duplicate + conflict
handling (`near_dup.py`), stable entity identity (`entities.py`),
extractor version + confidence on every atom with a list-by-version
query, and a human-review queue. See "Follow-ons" below.

This is the canonical persistence pair for V1: `atomic_library.db` (atoms) +
`continuity.db` (provenance ledger + links), with **read-back working** —
the blocker the RSOS pair never solved (see "The read-back solution" below).

## Files

| File | What it is |
|---|---|
| `dual_db.py` | The whole module: schema, ingest, ledger, readback, verify, search, links, backup, CLI |
| `near_dup.py` | Near-duplicate detection (F2): normalisation, 5-word shingles + Jaccard, 64-bit SimHash, SQLite-indexed candidates, auto-merge / needs-review decisions |
| `entities.py` | Stable entity identity (F1): `uuid5(namespace, normalised_name)`, entity + mention tables |
| `tests/test_dual_db.py` | 10 tests proving (a)–(f) below + links, supersedes, contract rejection, CLI |
| `tests/test_near_dup.py` | 28 tests: normalisation, shingles/Jaccard, SimHash, indexed candidates, assess decisions, Batch 0 cleaning / cap / batched-fetch equivalence |
| `tests/test_review_queue.py` | 15 tests: needs-review queue ageing, escalation, bulk review |
| `dedup.py` | File-level content-hash dedup (Batch 3 / 7 gate): SHA-256 each file, report duplicate groups + unique files/bytes; read-only, no delete capability |
| `tests/test_dedup.py` | 29 tests: hashing, tree walk, grouping, report figures, CLI, read-only safety (disk snapshot unchanged) |
| `review_queue.py` | Needs-review queue: ageing, escalation, bulk review (see its tests) |
| `tests/test_entities.py` | 9 tests: uuid5 determinism, normalisation variants, store round-trip |
| `tests/test_followons.py` | 14 tests: list-by-version, auto-merge / flag flows, supersede / contradict, reindex, migration, CLI |

## The problem it answers

The RSOS pair ran 2026-05-20 (42,704 rows — a doubled library, RC-2:
42,704 = 2 × 21,350 + 4) but is fragmented across three
`atomic_library.db` states (C-673) and ≥8 incompatible `continuity.db`
schemas (C-199), with atomic-unit read-back a known unresolved blocker
(plan §1–§3; `L2_DRAFT_dualdb_atoms.md` §5). This module does not pick
one of the three legacy states and does not read any legacy schema —
no legacy DB was available to import (Lenovo audit not run), so that
choice and the read-only legacy importers (plan Step 2 (a), (d), (e))
are still open. What it does: define the **one canonical schema** going
forward, with read-back proven by test.

## Schema — `atomic_library.db` (schema `dualdb-1`)

```sql
atoms(id TEXT PRIMARY KEY, content TEXT, content_hash TEXT,
      atom_type TEXT, source_path TEXT, source_sha256 TEXT,
      source_offset INTEGER,           -- int or NULL
      run_id TEXT, extracted_at TEXT,  -- ISO-8601 UTC
      defensive INTEGER, quality_reason TEXT,
      supersedes TEXT REFERENCES atoms(id),
      extractor_version TEXT,          -- e.g. "extractor/1.1"
      confidence REAL,                 -- [0, 1]
      norm_hash TEXT,                  -- sha256 of normalised text (F2)
      status TEXT,                     -- active/superseded/contradicted/
                                       -- needs_review (F3)
      valid_from TEXT, valid_to TEXT)  -- temporal validity (F3)
sources(source_sha256 TEXT, source_path TEXT,
        first_seen TEXT, last_seen TEXT, atom_count INTEGER,
        PRIMARY KEY(source_sha256, source_path))
atoms_fts  -- FTS5 virtual table over atoms.content (external content,
           -- kept in sync by INSERT/DELETE/UPDATE triggers)
atom_shingles(atom_id TEXT, shingle TEXT,
              PRIMARY KEY(atom_id, shingle))   -- F2 shingle index
atom_simhash(atom_id TEXT PRIMARY KEY, simhash INTEGER,
             b0, b1, b2, b3 INTEGER)           -- F2 SimHash + 4 LSH bands
entities(id TEXT PRIMARY KEY, name TEXT, normalised_name TEXT)  -- F1
atom_entities(atom_id TEXT, entity_id TEXT, mention TEXT,
              PRIMARY KEY(atom_id, entity_id, mention))        -- F1
-- indexes: atom_type, source_sha256, run_id, supersedes,
--   extractor_version, norm_hash, status
```

## Schema — `continuity.db` (schema `dualdb-1`)

```sql
events(id TEXT UNIQUE, seq INTEGER PRIMARY KEY,  -- gap-free, 1..n
       ts TEXT, kind TEXT, payload TEXT,          -- payload: canonical JSON
       prev_hash TEXT, hash TEXT)
links(from_atom TEXT, to_atom TEXT, relation TEXT, created_at TEXT,
      PRIMARY KEY(from_atom, to_atom, relation))
```

Ledger event kinds: `ingest` (one batch summary per ingest),
`atom_stored` (one per newly stored atom), `extraction` (extractor hook
via `record_extraction()`), `link_added`. Hash envelope (same shape as
handoff-core's `events.py`, different table):

```
hash = sha256(canonical_json({id, seq, ts, kind, payload, prev_hash}))
```

First event's `prev_hash` is `"GENESIS"`. `seq` is assigned explicitly as
`max(seq)+1` inside the write transaction, so the chain is gap-free and
`verify_chain()` can check contiguity as well as hashes.

## The fixed atom contract

Exactly the contract the extractor agent builds to — do not redesign it:

```json
{"id": "atom_" + sha256_hex(content)[:16],
 "content": "...", "content_hash": sha256_hex(content),
 "atom_type": "...", "source_path": "...",
 "source_sha256": "<64 hex>", "source_offset": 0,
 "run_id": "...", "extracted_at": "2026-12-01T23:00:00Z",
 "quality": {"defensive": false, "reason": null},
 "extractor_version": "extractor/1.1",
 "confidence": 1.0}
```

Notes on the two points the contract leaves implicit:

* `canonical_text` in the id formula is the atom `content` — the only
  self-consistent reading given the fields (`content_hash` is the full
  sha256 of the same text). Ingest **validates** both: a wrong id or a
  wrong `content_hash` rejects the whole file before any write.
* `supersedes` is an **optional extension** (not in the fixed contract):
  a corrected atom may carry the old atom's id. It must reference an
  existing atom or the batch fails.
* `extractor_version` and `confidence` are **required** at ingest
  (F5): the extractor's producer-boundary gate stamps both on every
  atom. `confidence` must be a number in [0, 1]; `extractor_version`
  a non-empty string. Atoms ingested before versions were stamped
  carry NULL in the column (honest: their producer is unknown) and
  never appear under any version in `list_by_version`.

## Dedup and append-only

* Dedup is by `id`: `INSERT OR IGNORE`. Re-ingesting the same atoms
  adds **0 rows** (proven by test (b)); the re-ingest still writes one
  `ingest` ledger event recording `stored_new: 0` — the attempt itself
  is provenance, the atoms are not duplicated. Sources' `atom_count`
  only increments for newly stored atoms.
* Atoms are **never updated in place**. A corrected atom is a new row
  (new content → new deterministic id) with `supersedes` pointing at
  the old id. `readback()` reports `supersedes` and `superseded_by`;
  `superseded_by(id)` lists corrections. The old row is untouched.
* Single-writer discipline: one `connect()` factory — WAL mode,
  `synchronous=NORMAL`, `busy_timeout=30000`, `foreign_keys=ON`.
  All writes go through `BEGIN IMMEDIATE` transactions.

## The read-back solution (the former blocker)

`readback(atom_id, lib_path, cont_path)` — one call, one attached
connection, returns the atom **and** its sources **and** its ledger
events **and** its links:

```python
{"atom": {...},                       # full atoms row (+ quality object)
 "sources": [{...}],                  # the source row it came from
 "events": [{...}],                   # atom_stored + link events for it
                                      # + ingest/extraction events for its run_id
 "links": {"outgoing": [...], "incoming": [...]},
 "supersedes": "<id>" | None,
 "superseded_by": ["<id>", ...]}
```

Unknown id → `{"atom": None, ...}` with empty lists, no exception
(CLI exits 1). The reason the RSOS pair could not do this was
fragmentation (three states, ≥8 schemas, random-UUID ids that made the
same atom unfindable across runs — RC-2). The fix is structural, not a
clever query: deterministic content-hash ids + one canonical schema +
one attached connection that can see both files. The join across the
two files happens in this one call; nothing else needs to know the
pair exists.

## Ingest

`ingest <atoms.jsonl>` (or `ingest_file(path, lib, cont, batch_size=None)`):

1. Parse + validate the **whole file up front** against the contract —
   a violation rejects the file before any write.
2. Write in batches (`batch_size`, default = whole file). Each batch is
   **ONE transaction across both DBs**: the library connection ATTACHes
   `continuity.db`, so atom rows + source upserts + ledger events commit
   or roll back together. A failed batch rolls back cleanly from both
   files (proven by test (d)).
3. Returns `{received, stored_new, skipped_duplicate, batches, sources}`.

## Commands

```bash
python3 dual_db.py init     --dir DIR
python3 dual_db.py ingest   atoms.jsonl --dir DIR [--batch-size N]
python3 dual_db.py readback atom_1b8e7fdac30d8f73 --dir DIR [--json]
python3 dual_db.py verify   --dir DIR            # exit 1 if chain broken
python3 dual_db.py search   "ladder atoms" --dir DIR [--limit N]
python3 dual_db.py link     <from> <to> <relation> --dir DIR
python3 dual_db.py backup   --dir DIR --dest DEST [--no-check]
python3 dual_db.py stats    --dir DIR
python3 dual_db.py list-version extractor/1.1 --dir DIR
python3 dual_db.py review   --dir DIR            # atoms awaiting human review
python3 dual_db.py mark-superseded <id> --dir DIR [--by <id>]
python3 dual_db.py mark-contradicted <id> --dir DIR [--by <id>]
python3 dual_db.py reindex  --dir DIR            # rebuild near-dup index
python3 dual_db.py entity   <atom_id> <name> --dir DIR [--mention TEXT]
```

`--dir` holds `atomic_library.db` + `continuity.db` (created on demand).
`search` splits the query into words, quotes each as an FTS5 phrase and
OR-combines them, so arbitrary input cannot break MATCH syntax; FTS5
`unicode61` tokenises exactly (no stemming: `"atoms"` ≠ `"atom"`).

## Verify

`verify_chain(cont_path)` replays the ledger end to end and returns
`{valid, events, head, failed_seq, reason}`. It fails on the first bad
link: a `prev_hash` mismatch, a stored hash that does not match the
recomputed hash, or a gap in `seq`. Test (c) tampers with one payload
in place and `verify` reports `valid: false, failed_seq: 2`.

## Backup

`backup` uses `sqlite3.Connection.backup()` for each file (never `cp`
a live DB; WAL is checkpointed first) and, by default, restores the
backups to a temp directory and runs `verify_chain` + a counts check +
a sample `readback` there. The report carries `restore_check.passed`.

## Relation to handoff-core `agios/db.py`

Handoff-core (`handoff-core/agios/db.py`, schema v1) is a **separate,
single-file** store: `events` / `sources` / `atoms` / `approvals` /
`tasks` / `graph_nodes` / `graph_edges` in one file, `synchronous=FULL`,
millisecond timestamps, UUID ids (`evt_…`, `atom_id` minted fresh by
`intake.create_atom`). It reads/writes **none** of the legacy schemas,
and this module reads/writes **none** of handoff-core's tables either.
The two are intentionally not merged:

| | handoff-core `db.py` | this module (`dual_db.py`) |
|---|---|---|
| Files | one file, all tables | canonical pair: library + continuity |
| Atom ids | fresh UUID per mint (RC-2 class of problem) | deterministic `atom_<sha256(content)[:16]>` |
| Ledger | `events` with hash chain, `event_type`/`subject_id` | `events` with hash chain, `kind` + JSON payload |
| Search | none | FTS5 over content |
| Sources | `source_id` + path/sha/size/media_type | `(source_sha256, source_path)` + counts |
| Sync | `synchronous=FULL` | WAL + `synchronous=NORMAL` |

Overlap is deliberate and small (both have an event ledger and a source
registry — the same provenance idea, different schemas for different
jobs). A future migration adapter could map handoff-core atoms into
this pair, but it would have to **re-key** every atom to its
deterministic id (handoff-core's UUID ids cannot be preserved as ids —
that is exactly the RC-2 duplication the deterministic id fixes), so
no such adapter is attempted here. `record_extraction()` is the hook
the extractor uses to log extraction runs in this ledger.

## N-04 — one-store decision: APPROVED 2026-12-02

Roger approved the one-store model (N-04, open since 2026-11-15) on
2026-12-02, with the store left open to future upgrades, updates, and
other modifications from future data or decisions. The migration is
therefore a **migration** of this module's contract (same atom JSON,
same ledger envelope, one file instead of two) — not a rewrite of the
atom contract, the ingest path, or the read-back API — and the
one-store schema stays versioned and migratable, never frozen.
Migration work is queued behind the follow-on work currently in this
module.

## Follow-ons (F1/F2/F3/F5, 2026-12-02)

### Near-duplicate + conflict handling (F2/F3) — `near_dup.py`

Three layers at ingest, cheapest first. Layer (a) exact (same source
+ offset) is the pre-existing checkpoint/id dedup. Layer (b)
normalised SHA-256 (Unicode NFC, case-fold, punctuation removed,
whitespace collapsed): a normalised-hash match is deterministic
identity, so it auto-merges. Layer (c) near-duplicate: 5-word shingles
+ Jaccard ≥ 0.80, or 64-bit SimHash (word-unigram features) with
Hamming ≤ 3. Shingles capture phrasing/order; SimHash captures
vocabulary regardless of order. Candidates come from SQLite indexes
(a shingle index + four 16-bit SimHash bands, LSH-style), never from
an O(N²) pairwise scan.

**Auto-merge threshold: Jaccard ≥ 0.95 (or identical normalised
hash).** With 5-word shingles, ≥ 0.95 means at most ~1 shingle in 20
differs — for a typical 100-word atom, ≤ 4 shingles: a typo fix or
one clause reworded. Merging loses nothing: the merged row stays
stored with its own content and points at the canonical atom via
`supersedes` + an `alias-of` link and an `atom_merged` ledger event.
SimHash alone never auto-merges (it is a probabilistic sketch — it
flags, Jaccard decides). Below 0.95 the atom is stored as
`needs_review` with a `related` link and a `near_duplicate_flagged`
event; a human resolves it (`review` lists the queue,
`mark-superseded` / `mark-contradicted` resolve it). **Nothing is
ever auto-deleted on similarity.**

Conflict/supersession model: `status` (`active` / `superseded` /
`contradicted` / `needs_review`), `supersedes`, `valid_from` /
`valid_to`. A correction atom sets the old atom's `valid_to` to the
new atom's `extracted_at` and its own `valid_from` to the same
instant. A merged duplicate gets neither (it was never a distinct
valid fact). A contradicted atom gets `valid_to` = the time it was
disputed. Typed links: `supersedes` / `contradicts` / `related` /
`alias-of` (the links table still accepts older free-form relations).
`reindex` rebuilds the shingle/SimHash index for atoms ingested
before this change; it re-runs no decisions.

### Batch 0 (2026-12-08) — ingest-cost fix, `near_dup.py`

The 2026-12-05 ChatGPT run (544 PDFs → 4,568 atoms) took ~12.5 h
cumulative wall time; batch commits grew 1→58 min as the corpus
grew. Root cause: the near-dup check's candidate fan-out, driven by
the print footer shared by nearly every atom. Three changes, all in
`near_dup.py` (thresholds and `assess_near_dup` semantics unchanged):

1. **Boilerplate-stripped near-dup indexing** — `clean_for_index()`
   strips the print footer, page markers, and speaker labels before
   shingling/SimHash. The catch, found by measurement: in atom
   content the boilerplate is *glued* to surrounding words
   ("...again.Take your curiosity furtherScan to get the ChatGPT
   app\n1 / 31Move..."), never on standalone lines — a line-only
   cleaner is a no-op on real atoms (the first fixed run proved it
   by indexing the footer shingles anyway). So the footer phrases
   are removed as substrings, markers at line starts, and the
   "YouChatGPT" label pair as a literal; the 48 mid-line "N / M"
   hits are real fractions ("$59 / 20-30 day", "8.5 / 10") and are
   preserved, as is glued "Your". Stored content and the layer-(b)
   `norm_hash` are untouched — cleaning applies to the index only.
   `reindex` picks the new indexing up for already-stored atoms
   (verified: a 1,000-atom DB reindexed 213,266 → 200,256 shingles,
   footer shingles 353 → 0, statuses unchanged).
2. **Candidate cap** — `MAX_CANDIDATES = 100`: shingle candidates
   ranked by shared-shingle count (`GROUP BY` over the shingle
   index); only the capped set gets exact Jaccard/Hamming. Exact
   norm-hash matches and SimHash-band matches are always scored.
3. **Batched candidate fetch** — one `WHERE id IN (...)` query per
   atom instead of one query per candidate.

Measured A/B, first 1,000 atoms of the ChatGPT run, `--batch-size
250`, fresh DBs (full numbers in `processing-run-2026-12-08/
batch0-test/BATCH0_FIX_REPORT.md`): old code 1,786 s total
(1.786 s/atom; batches 104 / 309 / 513 / 860 s, growing with corpus
size); full fix 35.7 s on the workspace mount, 31.9 s on /tmp
(0.036 / 0.032 s/atom; batches 4.5 / 6.9 / 9.9 / 14.4 s — still
growing mildly with corpus size, at a ~50× lower level).
Cap+fetch alone (cleaning accidentally a no-op in that run) gave
426 s / 473 s — cleaning is the dominant win (~12× on top of the
cap's ~4×). Decisions on the same 1,000 atoms changed for 16 atoms:
11 `needs_review` → `superseded` (footer shingles had diluted real
Jaccard below 0.95; e.g. 0.916 → 1.000), 4 `active` →
`needs_review` (real matches previously diluted below 0.80), 1
`needs_review` → `active` (a footer-only false flag gone) —
final counts 971 active / 11 needs_review / 18 superseded vs the
old 974 / 19 / 7. Residual cost is pure-Python text work
(`normalize_text` per-character loop + the 64-bit `simhash64`
loop, ~4× per atom) — the next lever if ingest needs to go faster.
No version string was bumped.

### File-level content-hash dedup (Batch 3 / Batch 7 gate, 2026-12-08)

Batch 2 proved the corpus is ~half duplicate at the file level
(4,085 of 8,372 atoms, 49%, exact duplicates skipped at ingest;
slice 02: 86%). `dedup.py` is the pre-extraction gate: SHA-256 every
file in a batch tree, report duplicate groups (paths + size), unique
file count and unique bytes, and the exact extract set
(`unique_paths`: one representative per hash + all singletons).
Read-only by construction — no delete/move/rename capability exists
in the module; a test proves a run leaves the disk byte-identical
(including mtimes). The gate procedure (full design note in the
module docstring): run `dedup.py <batch-root> --json
dedup-<batch>.json`, extract only `unique_paths`, log the other paths
as covered-by-hash. Exact content only — near-duplicates still go
through `near_dup.py` at ingest, and size is never a dedup key
(Batch 5 proved same-size DB copies can be non-identical). Sample
measurement on real text-layer files
(`work/drv_b006/text`, 105 files / 2,148,479 B): 95 unique /
2,045,557 B, 10 duplicate groups (10 files, 102,922 B, 4.8%) — a
smaller duplicate share than Batch 2's PDFs, as expected for a
different slice. This is the tool + design, not the run: the full
~19.31 GiB remainder has not been deduped yet.

### Stable entity identity (F1) — `entities.py`

`entity_id = "ent_" + uuid5(namespace, normalised_name)`, namespace
`uuid5(NAMESPACE_DNS, "agios.entity/v1")` =
`1af4119a-05c8-5819-84d4-783a48431ee4`. Normalisation: NFC,
case-fold, surrounding punctuation stripped, whitespace collapsed.
Mentions are recorded explicitly (`add_entity_mention` / `dual_db
entity`) — this module does NOT guess which strings in an atom are
entities; mention extraction is a future extractor pass. Two entities
are merged by an `alias-of` link, never by deleting a row. Atoms keep
their content-hash ids (unchanged).

### Extractor version + confidence (F5)

`extractor_version` and `confidence` are required atom fields at
ingest (the extractor's gate stamps them; see `extractor/
quality_gate.py` + `quarantine.py`). `list_by_version(version)` /
`dual_db list-version` returns exactly that version's atoms — the
re-extraction set after a bad version. `stats` reports `by_status`
and `by_version` counts. A Step-2-era library DB (no new columns)
migrates on `init`/`ingest` via `ALTER TABLE ADD COLUMN`
(`_migrate_lib`); pre-version atoms carry NULL and never appear
under any version.

## What the tests prove

Run: `python3 -m unittest discover -s tests -v` → **105/105 pass**.

| # | Test | Result |
|---|---|---|
| (a) | `test_ingest_then_readback_roundtrip` — 3 atoms, every field, source row, `atom_stored` + `ingest` events, empty links; unknown id → `atom: None` | pass |
| (b) | `test_reingest_adds_zero_rows` — same file twice: 0 new atoms, 0 new sources, 0 new FTS rows, `SUM(atom_count)` still 3; same content under a different `run_id` still dedups | pass |
| (c) | `test_ledger_verifies_and_tamper_detected` — 4 events verify; tampered `seq=2` payload → `valid: false, failed_seq: 2` | pass |
| (d) | `test_failed_batch_rolls_back` — bad `content_hash` mid-file → `IngestError`, 0 atoms / 0 sources / 0 events; DBs still usable after | pass |
| (e) | `test_backup_restore_verify` — backup files exist, restore check passes (ledger valid, counts match, sample readback ok); backups open + verify independently | pass |
| (f) | `test_fts_search` — `XOVEI` → 1 atom, `atoms` → 2 atoms, absent word → `[]`, hostile MATCH syntax → `[]` not an exception | pass |
| + | `test_links_roundtrip_and_ledger` — link appears in both endpoints' readback + as a `link_added` event; duplicate link is a no-op; unknown endpoint refused | pass |
| + | `test_supersedes_is_append_only` — corrected atom is a new row, old row untouched, `superseded_by` lists it; superseding a ghost fails the batch | pass |
| + | `test_contract_violations_rejected` — 7 bad atoms (wrong id/hash, non-bool defensive, string offset, bad sha, bad timestamp, missing field) all rejected; bad file ingests 0 rows | pass |
| + | `test_cli_end_to_end` — `init`/`ingest`/`readback`/`verify` via subprocess; unknown id exits 1 | pass |

New in `tests/test_near_dup.py` (15 tests): normalised hash catches
case/punctuation/whitespace variants (incl. NFC) and not different
text; shingle Jaccard 0.833 on a one-word change in 48 words, 0.0 on
different text; SimHash Hamming 2 on the near-duplicate, 12 on
different text, 0 on reordered words (Jaccard 0.0 there — the two
signals are complementary); indexed candidates find the near atom and
not the different one; `assess_near_dup` auto-merges identical
normalised text and Jaccard 0.960, flags 0.833 and the reordered text,
returns none for different text.

New in `tests/test_entities.py` (9 tests): uuid5 deterministic for
the same normalised name (incl. case/spacing/punctuation/NFC
variants), different for different names, id shape `ent_` + 32 hex,
empty name has no identity; store round-trip (same entity across two
atoms and two spellings, re-record is a no-op, unknown atom refused,
first-seen spelling is the display name).

New in `tests/test_followons.py` (14 tests): `list_by_version`
returns exactly that version's atoms (and none for an unknown
version); contract rejects missing version / bad confidence and a bad
file stores nothing; normalised-hash and Jaccard-0.960 variants
auto-merge (status superseded, `supersedes` set, `alias-of` link,
`atom_merged` event, canonical atom untouched, row count unchanged);
Jaccard-0.833 and reordered-words variants go to `needs_review`
(`related` link, `near_duplicate_flagged` event); different text is
never flagged; producer supersedes sets `valid_to`/`valid_from` and
`superseded_by`; `mark_contradicted` / `mark_superseded` set status +
`valid_to` + typed link + ledger event and refuse a second marking;
nothing is ever deleted (3 atoms, 3 statuses, all readable);
`reindex` restores candidacy for pre-follow-on atoms; a Step-2-era DB
migrates on init and then ingests + lists by version; CLI
`list-version` and `review` work via subprocess.

Live CLI smoke run (2026-12-02, temp dir, 2 atoms extracted by the
gated extractor): ingest `stored_new: 2`, `list-version
extractor/1.1` returns both, `stats` shows `by_status: {active: 2}`
and `by_version: {extractor/1.1: 2}`, `verify` valid (3 events),
`review` empty.

Live CLI smoke run (2026-12-01, temp dir, 2 atoms): ingest `stored_new: 2`,
`search XOVEI` found the atom, `verify` valid (3 events), `backup`
restore check passed, `stats` shows `integrity: ok` on both files.

## Still open / not done here

* **Canonical legacy state (C-673):** which of the three RSOS
  `atomic_library.db` states is canonical — needs the Lenovo audit
  (DB locations) and a stated-criteria choice. This module defines the
  canonical *schema*; it does not bless a legacy *state*.
* **Legacy importers (C-199):** read-only adapters mapping the ≥8
  `continuity.db` schemas to this pair — needs a legacy DB to map from.
* **N-04:** one-store approval — APPROVED 2026-12-02 (see above).
* **Scale:** tested on fixture-scale data (3 atoms in the original
  suite; the follow-on tests add up to 250-word atoms). The 42,704-row
  RSOS library / multi-GB phone DBs have not been loaded into this
  schema; bulk-load performance and the rebuild-vs-migrate call for
  the duplicated 42,704 are still open (plan Step 1/2). The near-dup
  index is built per atom at ingest with indexed lookups only, and
  its bulk-load cost has now been measured on 1,000 real atoms
  (Batch 0, 2026-12-08: 0.036 s/atom, ~50× faster than the
  pre-fix 1.786 s/atom) — but not yet at RSOS scale.
* **Cross-DB referential integrity:** SQLite foreign keys cannot span
  two files, so atom↔event↔link references are enforced by this
  module's code paths, not by the schema. A future one-store migration
  (N-04) would let real FKs enforce them.
* **Extractor interop:** the extractor agent builds to the same fixed
  contract; the first real extractor-output ingest (not fixtures) has
  not happened yet. If its `canonical_text` ever differs from raw
  `content`, the id-validation rule in `validate_atom()` is the place
  that will surface it — by design, loudly, before any write.
  (Update: the 2026-12-02 smoke run ingested real extractor output —
  2 atoms, `extractor/1.1`, verified — but not the 7,615-atom corpus
  set. A full-corpus re-ingest under the new contract is still open.)
* **Entity mention extraction:** mentions are recorded explicitly;
  nothing in this module decides which strings in an atom's content
  are entities. That heuristic (capitalised phrases, `[[links]]`, a
  registry lookup) belongs to a future extractor pass, not guessed here.
* **Near-dup review queue:** `needs_review` atoms accumulate until a
  human resolves them; there is no ageing, escalation, or bulk-review
  command yet. The auto-merge line (Jaccard ≥ 0.95) is reasoned, not
  calibrated — no labelled near-duplicate data exists yet to fit it.
