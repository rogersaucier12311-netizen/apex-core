# AGIOS V1 — Canonical Dual-Database (Step 2)

**Status: BUILT + TESTED — 10/10 tests pass** (`python3 -m unittest discover -s tests -v`).
Staged under `~/workspace/github-apex-core/dual-db/` only. **NOT pushed to GitHub.**
Stdlib-only Python (`sqlite3`, `json`, `hashlib`, `argparse`). No secrets anywhere.

This is the canonical persistence pair for V1: `atomic_library.db` (atoms) +
`continuity.db` (provenance ledger + links), with **read-back working** —
the blocker the RSOS pair never solved (see "The read-back solution" below).

## Files

| File | What it is |
|---|---|
| `dual_db.py` | The whole module: schema, ingest, ledger, readback, verify, search, links, backup, CLI |
| `tests/test_dual_db.py` | 10 tests proving (a)–(f) below + links, supersedes, contract rejection, CLI |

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
      supersedes TEXT REFERENCES atoms(id))
sources(source_sha256 TEXT, source_path TEXT,
        first_seen TEXT, last_seen TEXT, atom_count INTEGER,
        PRIMARY KEY(source_sha256, source_path))
atoms_fts  -- FTS5 virtual table over atoms.content (external content,
           -- kept in sync by INSERT/DELETE/UPDATE triggers)
-- indexes: atom_type, source_sha256, run_id, supersedes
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
 "quality": {"defensive": false, "reason": null}}
```

Notes on the two points the contract leaves implicit:

* `canonical_text` in the id formula is the atom `content` — the only
  self-consistent reading given the fields (`content_hash` is the full
  sha256 of the same text). Ingest **validates** both: a wrong id or a
  wrong `content_hash` rejects the whole file before any write.
* `supersedes` is an **optional extension** (not in the fixed contract):
  a corrected atom may carry the old atom's id. It must reference an
  existing atom or the batch fails.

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

## N-04 — one-store decision: still OPEN

Roger's formal approval of the one-store model (N-04, open since
2026-11-15) is **not decided** by this build. He directed the dual-DB
build, so the dual-DB is built as designed. If N-04 is later approved
for one store, that is a **migration** of this module's contract
(same atom JSON, same ledger envelope, one file instead of two) — not
a rewrite of the atom contract, the ingest path, or the read-back API.
Nothing in this module presumes the decision either way.

## What the tests prove

Run: `python3 -m unittest discover -s tests -v` → **10/10 pass**.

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
* **N-04:** one-store approval — open with Roger (see above).
* **Scale:** tested on fixture-scale data (3 atoms). The 42,704-row
  RSOS library / multi-GB phone DBs have not been loaded into this
  schema; bulk-load performance and the rebuild-vs-migrate call for
  the duplicated 42,704 are still open (plan Step 1/2).
* **Cross-DB referential integrity:** SQLite foreign keys cannot span
  two files, so atom↔event↔link references are enforced by this
  module's code paths, not by the schema. A future one-store migration
  (N-04) would let real FKs enforce them.
* **Extractor interop:** the extractor agent builds to the same fixed
  contract; the first real extractor-output ingest (not fixtures) has
  not happened yet. If its `canonical_text` ever differs from raw
  `content`, the id-validation rule in `validate_atom()` is the place
  that will surface it — by design, loudly, before any write.
