# AMACG Storage Adapters — the storage locations behind the gateway

- **Date:** 2026-12-08
- **Worker:** WF2-01 (Batch 2, role: storage adapters)
- **Status:** STAGED CODE ONLY. No live credentials, no network calls,
  no live writes, no GitHub pushes, no production changes. Adapters
  run against local fixtures/facades only. A live backend is a future,
  owner-approved step, not this batch.
- **Test state:** amacg suite **302/302 pass** (baseline 216/216 +
  86 new storage tests), `python3 -m unittest discover -s tests`,
  amacg module, 2026-12-08. No existing gateway file was modified.
- **Triple-check status:** NOT verified. This deliverable awaits two
  independent checkers and Pax's final check (workforce spec §4).
  Do not present it as verified.

## 0. Owner ruling applied (Dec 8 ~14:00 EST)

1. **"Interphase" is a TYPO for "interface".** The spelling
   "interface" is used everywhere in this package's docs and code
   comments. (The repo's standing files — `AGENTS.md`, the DESIGN
   doc, the workforce spec — still carry the old spelling where
   they quote the corpus; this package does not rewrite them.)
2. **There are TWO distinct interfaces — do not merge them:**
   - (a) the **SIDED/SIDID interface**, part of the Tri-Ladderal
     system (a corpus concept; not built here, not the gateway);
   - (b) the **gateway/continuity interface** — how Roger's various
     assets (AI tools) access and work with the mechanisms and the
     backup/storage locations. **This package is (b).**
3. **The storage locations are NOT limited to the original four.**
   The set is expanded below (§2): the original four stay
   in-assignment, and four expansion locations are identified and
   staged as PROPOSED, pending owner approval. The design goal is
   **maximum access paths**: any asset keeps working from whichever
   location it can reach, work from, and update/upload into —
   including workarounds for assets that can only reach some
   locations (e.g. an asset that can reach Dropbox but not Drive
   still gets its records through the Dropbox adapter's
   skip-and-record path rather than failing the continuity write).

## 1. The 3-location determination (original assignment)

Determined from the authoritative inventory — worker-B,
`research-pw-2026-12-08/worker-B-backup-integration.md`, inventory
table B1–B20 + tiers §2.2 — read in full. The gateway's primary
store is Supabase (B1); the "3 other storage locations" are the
three remaining locations that hold continuity-relevant state and
are reachable as stores (as opposed to pointers, fixtures, or
unknowns). The task brief's "likely three" are confirmed exactly:

| # | Location | Inventory rows | Tier (§2.2) | Why this one |
|---|----------|----------------|-------------|--------------|
| 1 | **Local SQLite / one-store** | **B3** one-store `agios_store.db` (canonical local atom+ledger store, 293,974,016 B, WAL mode) + **B5** processing-run dual-DB pairs (5 runs; newest Dec 8: 4,287 atoms, 4,443 ledger events, restore check passed) | Tier 1 | The only local stores that hold atoms + ledgers in SQLite; the one-store backup API + V-11 drill already exist to build on |
| 2 | **Dropbox** | **B9** (corpus custody, 2,076 entries; every Supabase `artifact_registry.storage_uri` points here) | Tier 3 (source/pointer) | The artifact URIs make it part of the continuity mechanism already; live state is degraded (221.99% full, sync paused, uploads blocked) so its role is read/pointer, never backup destination (§2.2) |
| 3 | **Google Drive** | **B10** main account (1,142 entries; Nov 18 Takeout incomplete — archive 3 missing parts 001, 002, 004) + **B11** second account `apexoverlord147` (~900–950 items, 5.44 GB/15 GB, flat, no `.db` files) | Tier 3 (corpus custody) | Corpus custody for much of the corpus (roadmap A10); read-mostly; never delete (roadmap R-10) |

**Not the fourth location:** Supabase AGIOS-CONTINUITY-CORE (B1)
is the PRIMARY store — the authoritative shared state the adapters
back up / mirror — not one of the three "other" locations. It is
recorded in the registry as `supabase` (in-assignment) with no
adapter in this package: the gateway itself is its interface, and a
`SupabaseBackend` is a future, gated step.

**Why not the other inventory rows:** B2 is a dev/test fixture
(mirror seed, TEST-ONLY hashes — not a backup); B4 is a byte copy
of B3 (same location, not a new one); B6/B8 are legacy snapshots /
recovery manifests, not stores; B12/B13/B14/B15/B7 are the
expansions in §2; B16/B17/B18 are working-copy directories (see
§2.4); B19 is a proposed table that does not exist yet; B20 is
unknown (see §2.3).

## 2. The expanded set (owner ruling, Dec 8 ~14:00 EST)

### 2.1 Registry — one record per location

Every location is a record in `amacg/storage/common.py`
(`LOCATIONS`): adapter name, inventory rows, a one-line inventory
note, and an **approval status**. New locations join with
`register_location(name, adapter, inventory_refs, inventory_note,
approval_status="proposed")` — a record per location, no change to
the dispatch path. Backends bind to locations with
`amacg/storage/registry.py:register_backend(name, adapter)`.
Provenance on every record carries its location's approval status,
so a consumer can always tell staged/proposed data from
in-assignment data.

### 2.2 Approval-status table (the whole set)

| Location | Inventory | Adapter module | Approval status | Meaning |
|----------|-----------|----------------|-----------------|---------|
| `supabase` | B1 | *(none — gateway itself)* | **in-assignment** | Original four: primary store |
| `local` | B3, B5 | `local_sqlite.py` | **in-assignment** | Original four |
| `dropbox` | B9 | `dropbox.py` | **in-assignment** | Original four |
| `drive` | B10, B11 | `drive.py` | **in-assignment** | Original four |
| `github` | B14, B15 | `github.py` | **proposed** | Expansion — pending owner approval |
| `staged_payloads` | B13 | `staged_payloads.py` | **proposed** | Expansion — pending owner approval |
| `takeout` | B12 | `takeout.py` | **proposed** | Expansion — pending owner approval |
| `phone_lenovo` | B7 | `phone_lenovo.py` | **proposed** | Expansion — pending owner approval |
| `second_supabase` | B20 | *(none)* | **unknown** | Unreviewed — NO adapter; never a target until reviewed |

**Expansions are PROPOSED, not approved.** A staged adapter for a
proposed location is not a live connection and is not presented as
one. Nothing in this batch writes to a live GitHub repo, a live
Drive/Dropbox account, the phone, or the Lenovo.

### 2.3 The expansions, one by one

- **`github` (B14/B15).** GitHub repos as code / staged-payload
  stores. B14 `apex-core`: code + staged payloads; the ~280 MB
  `agios_store.db` is NOT in git (100 MB limit) — the repo backs up
  code, never the store. B15 `proof-of-work` (public): portfolio
  proof only, no continuity data. Adapter: stage-only — a record is
  staged as `staged-payloads/<record_id>.json`; there is no `push()`
  method at all (repo rule: no pushes without owner approval).
  Fixture: a local directory standing in for a checkout.
- **`staged_payloads` (B13).** Staged payload JSON files
  (`{"tasks": [...], "events": [...]}`), e.g. the 18-task/7-event
  AMACG file and the 24-task/5-event workforce batch-1 file.
  Worker-B is explicit: a staging file is NOT a backup — it is the
  only copy of its staged rows, so it must be *included* in the
  backup set, not mistaken for one. Adapter: new files only,
  content-addressed names (`<stem>-<sha256[:12]>.json`); an existing
  file with different content is refused, never overwritten; shape
  validated on read and write (unique ids, priorities in
  {100, 50, 25}).
- **`takeout` (B12).** Takeout zips + extracted Gemini/NotebookLM
  trees (1.8 GB on disk). Frozen snapshot, never restore-tested as
  a set. Adapter: **read-only** — list members / fetch member
  metadata + sha256; writes refused (`read_only_location`); members
  over 1 MiB return metadata only (never load a multi-GB archive
  into memory).
- **`phone_lenovo` (B7).** Live pair `apex_phone_build.db` 10.57 GB
  + `continuity.db` 3.05 GB (RSOS dual DB, 42,704 atomic units
  claimed), on the Moto G 2026 / Lenovo AIO via Syncthing — **not
  on this VM**, unverified (Lenovo audit not run). Adapter:
  subclasses the local adapter (same SQLite mechanics) with one
  difference: unreachable is **skip-and-record**
  (`phone_lenovo_unreachable`), never an exception, never a block.
  It records and snapshots; it never merges (the
  single-writer-vs-merge decision for these DBs is still open).
- **`second_supabase` (B20).** Project `jsmsnrhumbpiqfklnvih`:
  unknown, unreviewed, different account. **No adapter.** The
  registry record exists precisely so the "never a target until
  reviewed" rule is machine-readable: `get_backend` raises
  `storage_unavailable` for it.

### 2.4 Inventory rows with no adapter (identified, not expanded)

Recorded here so the expansion is honest about what it does not
cover. All are reachable through the same registry if the owner
approves them later (one `register_location` call + one adapter
each); none is presented as covered today.

| Row | What it is | Why no adapter in this batch |
|-----|-----------|------------------------------|
| B2 | AMACG local SQLite mirror (dev/test fixture, TEST-ONLY hashes, no `mirror.db` on disk) | It is the gateway's own dev fixture, not a storage location to replicate to |
| B4 | One-store backup copy (Dec 2 byte copy of B3) | Same location as B3, not a new location |
| B6 | RSOS legacy DB copies under `work/` (18 + 22 files, unexamined, never restore-tested) | Unexamined legacy snapshots; merge needs content-hash dedup + row diff first (worker-B Batch 5) |
| B8 | Phone manifests + phone originals (CSV manifests; files on the phone) | Recovery source, not a store; nothing fetched or verified |
| B16 | Local corpus working copy (`agios-drive-inventory/`, 14,448 files / ~19.31 GiB) | The working copy itself, on a single VM disk, with no backup of its own |
| B17 | `~/workspace/user/files/` (uploads, manifests, Takeouts) | Working uploads directory, no backup routine |
| B18 | Browser-task output dirs (544 ChatGPT PDFs + 9 others) | Source dumps for re-extraction, not backups |
| B19 | AMACG gateway audit log (proposed, not built) | Cannot back up what does not exist |

## 3. Per-adapter contract

Common to every adapter (see `amacg/storage/common.py`):

- **Provenance on every record:** location, inventory row(s),
  one-line inventory note, adapter + version (`0.1`),
  approval status (`in-assignment` / `proposed` / `unknown`),
  record id, content sha256 (canonical JSON), idempotency key,
  UTC timestamp.
- **Idempotency:** the gateway's own mechanism, reused — the
  `storage.*` dispatch stores/replays through
  `amacg.gateway.service`'s `amacg_idempotency_keys` table, and
  each adapter additionally keys its own writes on the same
  idempotency key (UNIQUE in SQLite; manifest-checked in the
  facades). No second key scheme is invented.
- **Manifest:** every write / skip / snapshot / quarantine /
  verification appends one canonical-JSON line to a JSONL manifest
  (file path or in-memory list). Append-only; entries are never
  rewritten or deleted.
- **Failure vocabulary (shared):** `storage_unavailable`,
  `storage_corrupt`, `dropbox_over_quota`, `dropbox_unreachable`,
  `drive_read_only`, `read_only_location`, `delete_refused`,
  `unsupported_location`, `validation_failed`.
- **Verdicts (`storage.verify`, worker-B §2.7):** CURRENT / BEHIND /
  STALE-DUMP / UNVERIFIED / FAIL. A copy that has never passed a
  restore/snapshot check is UNVERIFIED, never CURRENT.

| Adapter | Read | Write | Data format (per location's method) | Failure behaviour |
|---------|------|-------|-------------------------------------|-------------------|
| `local_sqlite` (B3/B5) | Read-only open (`mode=ro`), `integrity_check`, fetch from `storage_records` | Append to `storage_records` (append-only table; UNIQUE idempotency key; replay returns stored record) | SQLite rows; payload as canonical JSON + sha256 | Missing file 404; corrupt → `storage_corrupt` 503; snapshot copy that fails verification is quarantined (renamed `.QUARANTINED-<ts>`), never deleted |
| `local_sqlite` snapshot | — | `Connection.backup()` to `<label>-<ts>.db`, then verify copy (integrity + per-table counts vs source) | SQLite file | **Never `cp` a live WAL-mode DB** (proven by test: `cp` drops un-checkpointed WAL rows while passing `integrity_check`); source is never checkpointed by the adapter |
| `dropbox` (B9) | Facade `get`/`list`: metadata + content sha256 | Facade `put` of canonical-JSON bytes — **or skip-and-record** | File at a Dropbox path; canonical JSON bytes | Over-quota / uploads blocked / unreachable → `skipped` outcome (`dropbox_over_quota` / `dropbox_unreachable`) in manifest; `put` never attempted; never retries in a tight loop; never deletes to make room |
| `drive` (B10/B11) | Facade `get`/`list`: metadata + content sha256; Takeout paths carry `takeout_complete: false` | **Stage-only** via facade `stage()`; outcome `staged` | Staged canonical-JSON bytes (verifiable before any owner-approved upload) | Unreachable → `storage_unavailable`; delete refused; no live upload exists in this batch |
| `github` (B14/B15) | Facade `get_file`/`list_files`: content + sha256 | **Stage-only** as `staged-payloads/<record_id>.json` (canonical JSON); outcome `staged` | Repo files, as the repo holds them | No `push()` method exists; no commit; delete refused; `proof-of-work` records carry B15 |
| `staged_payloads` (B13) | Load + shape-validate one JSON file; counts returned | **New file only**, content-addressed name; identical content = replay; different content under an existing name = refused | Staged payload JSON (`tasks`/`events`, explicit UUIDs, hashes `TO_BE_COMPUTED_AT_INSERT`) | Unparsable / shape-invalid file → `storage_corrupt`; delete refused (the file is the only copy of its rows) |
| `takeout` (B12) | List members / fetch member metadata + sha256 (bytes only ≤ 1 MiB) | **Refused** (`read_only_location`) | ZIP archive members (`<archive.zip>/<member path>`) | Corrupt zip → `storage_corrupt` / verify FAIL; delete refused |
| `phone_lenovo` (B7) | Same as local; missing file → `storage_unavailable` | Same as local when a fixture/synced copy exists; **skip-and-record** (`phone_lenovo_unreachable`) when absent | SQLite rows, same as local | Absent store is the normal state on this VM; verify FAIL with the reason stated; never merges |

## 4. Gateway wiring (no existing gateway file modified)

- **New operations** (`amacg/storage/operations.py`):
  `storage.retrieve`, `storage.replicate`, `storage.snapshot`,
  `storage.verify` — same envelope, permission gate
  (`registry.check_permission`, explicit grant per operation),
  strict validation, one audit entry per call, as
  `amacg/gateway/operations.py`.
- **New dispatch** (`amacg/storage/dispatch.py`):
  `storage_dispatch(conn, agent_id, operation, params)` mirrors
  `service.dispatch` (unknown-op 404, UUID idempotency-key
  validation, permission check, dispatch-level replay, audit per
  call, error envelope). `service.py` is **unmodified** — its
  `OPERATIONS` table is still exactly the 12 core operations
  (asserted by a test).
- **Scope enforcement is NOT wired in** — same known gap as the
  core gateway (security review H2; `scope_enforcement.py`
  exists, not wired). Storage operations record the requested
  location in the audit detail; per-location scoping needs the
  registry schema change, not an operations-layer workaround.
- **Audit is not atomic with operations** — same known gap as the
  core gateway (security review M1 / handoff blocker 5). The
  manifest is the authoritative record of storage outcomes until
  blocker 5 is fixed; the audit log is best-effort for storage
  purposes. Recorded honestly, not hidden.

## 5. Files created (this batch)

New package `amacg/storage/` (12 files, 3,012 lines) and 5 new
test files. **No existing file was modified** (verified: only new
paths under `amacg/storage/` and `amacg/tests/test_storage_*.py`,
plus this design note).

| File | What it is |
|------|-----------|
| `amacg/storage/__init__.py` | Package doc (ruling, original four, expansions) + exports |
| `amacg/storage/common.py` | Location registry (`LOCATIONS` + `register_location`), provenance, manifest, failure kinds, verdicts |
| `amacg/storage/registry.py` | Backend bindings (`register_backend` / `get_backend` / `list_backends` / `clear_backends`) |
| `amacg/storage/local_sqlite.py` | Local SQLite adapter (B3/B5) + online-backup snapshot |
| `amacg/storage/dropbox.py` | Dropbox adapter (B9) + `FakeDropboxFacade` |
| `amacg/storage/drive.py` | Drive adapter (B10/B11) + `FakeDriveFacade` |
| `amacg/storage/github.py` | GitHub adapter (B14/B15, expansion) + `FakeRepoFacade` |
| `amacg/storage/staged_payloads.py` | Staged-payload adapter (B13, expansion) + shape validator |
| `amacg/storage/takeout.py` | Takeout adapter (B12, expansion, read-only) |
| `amacg/storage/phone_lenovo.py` | Phone/Lenovo adapter (B7, expansion; subclass of local) |
| `amacg/storage/operations.py` | The four `storage.*` operations |
| `amacg/storage/dispatch.py` | `storage_dispatch` entry point (reuses gateway idempotency) |
| `amacg/tests/test_storage_local_sqlite.py` | 17 tests |
| `amacg/tests/test_storage_dropbox.py` | 12 tests |
| `amacg/tests/test_storage_drive.py` | 12 tests |
| `amacg/tests/test_storage_dispatch.py` | 13 tests |
| `amacg/tests/test_storage_expansions.py` | 32 tests |
| `amacg/docs/STORAGE_ADAPTERS_2026-12-08.md` | This note |

## 6. Test results

- Baseline before this batch: **216/216** (verified at start).
- New storage tests: **86** (17 local + 12 Dropbox + 12 Drive +
  13 dispatch + 32 expansions).
- Full amacg suite after: **302/302 pass**,
  `python3 -m unittest discover -s tests`, 2026-12-08.

What the tests prove (not just cover):

- The backup-API rule, both directions, on fixtures: a snapshot
  taken while rows sit un-checkpointed in `-wal` contains them;
  a `cp` of the same live WAL-mode DB opens, passes
  `integrity_check`, and is **short** — the dangerous failure
  shape worker-B §3 E4 warns about.
- Dropbox over-quota (the live 221.99% state) yields a successful
  `skipped` outcome with zero `put` attempts and a manifest entry
  — the continuity write is never blocked.
- Drive writes stage only; nothing reaches `files` (no live upload
  path); Takeout writes are refused; phone/Lenovo writes skip and
  record when the store is absent (the normal state on this VM).
- Idempotent replay at both layers (dispatch-level replay never
  reaches the adapter; adapter-level replay writes nothing twice).
- `service.py`'s 12-operation table is unchanged; core dispatch
  still works.
- A count-mismatched snapshot is quarantined (file renamed, still
  on disk) and recorded — never deleted, never trusted.

## 7. What is still missing for a live backend

Each item needs an owner decision or an owner approval; none is
assumed, none is built here.

1. **Credentials.** No live credential is held anywhere in this
   package: no Dropbox/Drive API keys, no GitHub token, no
   Supabase `service_role` key. A live backend needs the owner to
   supply credentials through the approved secure flow, per
   location — the adapters are written so a live facade
   implementing the same 5 methods drops in without changing
   adapter code.
2. **Owner approvals for the expansions.** `github`,
   `staged_payloads`, `takeout`, `phone_lenovo` are PROPOSED
   (§2.2). Until Roger approves each, its adapter is staged-only
   (fixtures/facades) and must not be pointed at a live account.
3. **Dropbox quota (worker-B D4).** Dropbox is 221.99% full with a
   2027 deletion warning. Whether it ever becomes a write target
   again — and what, if anything, is deleted to make room — is
   Roger's decision. The adapter already implements the
   source-only posture.
4. **Lenovo audit (worker-B G-4).** The 10.57 GB + 3.05 GB live
   DBs are unverified; the Nov 29 audit script has not been run.
   Until it lands, the phone/Lenovo adapter's skip-and-record is
   the correct posture, not a gap to work around.
5. **Second Supabase project (B20 / worker-B D9).** Review under
   the correct (Google-signed-in) account before any adapter is
   even designed for it.
6. **Hash-chain policy (genesis-at-99, unapproved).** The adapters
   do not depend on it: provenance carries content sha256 values
   computed locally, never backfilled chain hashes. Manifest
   events (`gateway.backup_completed` / `gateway.backup_failed`,
   worker-B §2.3 step 5) still need the vocabulary amendment
   (worker-B D8).
7. **Scope wiring (H2) and audit atomicity (M1 / blocker 5).**
   Known gateway gaps, inherited by the storage operations (§4).
   Fix before any transport is bound beyond localhost — same
   sequencing as the core gateway.
8. **GitHub push path.** Deliberately absent. A push is an owner
   decision (repo AGENTS.md: no pushes without owner approval)
   and needs its own approval + staging-gate review.
9. **Tier 4 offline copy (worker-B §2.2).** No detached-media copy
   exists for any tier; the 3-2-1-1-0 score stays at FAIL until
   the owner picks the media (worker-B D5).

## 8. What must never happen

- **No live writes.** No adapter in this batch writes to a live
  account, repo, drive, phone, or database. Facades and scratch
  copies only.
- **No deletions.** There is no delete path for any location.
  Corrupt copies are quarantined (renamed), never deleted. Drive
  Takeouts are never deleted (roadmap R-10). Dropbox is never
  emptied to make room (worker-B D4).
- **No secrets in code, docs, or tests.** No API keys, tokens,
  passwords, or credentials of any kind. Facades hold fixture
  bytes only.
- **No `cp` of a live WAL-mode SQLite DB.** Snapshots use the
  online backup API only (§3, §6).
- **No fabricated hashes.** Content sha256 values are computed
  from bytes actually read; chain hashes are never backfilled;
  staged-payload hashes stay `TO_BE_COMPUTED_AT_INSERT`.
- **No merged interfaces.** The SIDED/SIDID interface (a) and the
  gateway/continuity interface (b) are distinct (§0). This
  package is (b) only; it does not reframe the gateway as, or
  merge it into, the SIDED/SIDID system.
- **No presenting expansions as approved.** Proposed locations
  carry `approval_status: "proposed"` in the registry and in
  every provenance record. A staged adapter is not a live
  connection.
- **No presenting V1 as working end-to-end.** It is not. These
  adapters are tested staged code for one integration seam.
