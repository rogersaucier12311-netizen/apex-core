# AGIOS V1 — One-Store Cutover Readiness Verification (Dec 8, 2026)

**Workforce agent WF-10 — verification report. READ-ONLY work.**

**Verdict: READY TO CUT OVER on verification grounds — but CUTOVER WAS NOT
EXECUTED.** C-1..C-10 all pass, in both store states (as-migrated and
decisions-applied, each verified on a copy). The F2 apply-decisions
divergence is now pinned to exact atoms and a precise mechanism, with a
version-bump + re-measure plan below. Executing cutover needs the
coordinator/Roger call (see §6); nothing in this report performs it.

## 0. Method and integrity proof

* **Staged store untouched.** sha256 of
  `one-store/agios_store.db` before checks:
  `6c06d055fdab4201de2ca4796e8b60c793b1d6f526871264d262c9f7ed85ad4f`;
  after all checks: **identical** (`6c06d055…ad4f`). Size 293,974,016
  bytes, unchanged.
* **Why copies:** `one_store.connect()` sets `PRAGMA journal_mode=WAL`,
  and `verify_cutover`'s C-8 FK probe performs real (rolled-back)
  INSERT/DELETE attempts and C-4 runs the FTS5 `integrity-check`
  command. Rolled back or not, that is not a read-only open, so no
  verification function was ever pointed at the staged file. All
  `verify_cutover` and `apply-decisions` runs below were on copies in
  `~/workspace/.wf10-cutover-check/` (copy sha256 verified equal to the
  staged file first). Direct reads of the staged file used only
  `sqlite3` URI `mode=ro` SELECTs plus `PRAGMA integrity_check`.
* **Pair identified by fingerprint, not by guess:** the migration pair
  is `~/workspace/goals/agios-v1-core-build/hidden_files/processing-run-2026-12-01/db/`
  — `atomic_library.db` sha256 `58852c3a…c02e5` and `continuity.db`
  sha256 `02749427…0542`, both matching `migration_run_2026-12-02.json`
  exactly. (Other run dirs were checked and do not match.)
* **Tests re-run:** `one-store/tests/test_cutover.py` **12/12 pass**
  (125 s, Dec 8, this verification run).
* **No pointer, no manifest:** `CANONICAL_STORE.json` does not exist at
  the repo root; `one-store/cutover.json` does not exist. The store is
  not canonical.

## 1. Staged store state (direct read-only read, mode=ro)

| Item | Value |
|---|---|
| Atoms / sources / events / links | 7,615 / 36 / 7,618 / 0 |
| Status | all `active` (7,615); `needs_review` 0; `superseded` 0 |
| Ledger head | `7627fc2c450aca3c55eeebfa110e54f5f4b91adda00bf835c8e2dda0c873609b` (= migration event, seq 7,618) |
| Head before migration event | `0cdaad1c…` = pair head |
| FTS5 docsize rows | 7,615 |
| `PRAGMA integrity_check` | `ok` |
| Schema version | `onestore-1` |
| `near_dup_decision_applied` events | 0 — F2 decisions not yet applied to the staged store |

## 2. C-1..C-10 checklist — both states, all PASS

`verify_cutover` was run twice on copies: once on the as-migrated copy
(7,618 events, no decisions) and once on a decisions-applied copy
(§3). Full detail JSONs:
`~/workspace/.wf10-cutover-check/verify_no_decisions.json` and
`verify_with_decisions.json`.

### 2a. As-migrated state (the state cutover would run against if decisions are NOT applied first)

| Check | Result | Detail |
|---|---|---|
| C-1 row counts vs pair | PASS | atoms 7,615 / sources 36 / events 7,618 / links 0; pair 7,615 / 36 / 7,617 / 0 |
| C-2 atom identity, both directions | PASS | 0 missing, 0 extra; 7,615 ids |
| C-3 no duplicates | PASS | 7,615 distinct ids, 7,615 distinct content hashes |
| C-4 FTS5 intact | PASS | docsize 7,615; FTS5 integrity-check clean; XOVEI search 1,217 ids, identical to pair, 0 diff |
| C-5 source counters reconcile | PASS | 0 mismatched sources; SUM(atom_count) = 7,615 |
| C-6 ledger valid, migration present | PASS | chain valid; migration seq 7,618; head before migration = pair head `0cdaad1c…` |
| C-7 payload references resolve | PASS | 0 dangling |
| C-8 FK enforcement | PASS | `foreign_key_check` 0 rows; ghost link, ghost source-at-commit, delete-of-indexed-atom all blocked |
| C-9 read-back sample vs pair | PASS | 16/16 sampled, 0 problems |
| C-10 integrity + status counts | PASS | `ok`; by_status `{active: 7615}` sums to 7,615 |

Cutover does **not** gate on decisions being applied (per
`CUTOVER_2026-12-08.md` §2), so this state is already cutover-eligible.

### 2b. Decisions-applied state (copy; `apply-decisions` re-run Dec 8)

`apply-decisions --expected-head 7627fc2c…` on the copy (7m17s):
assessed 7,615, auto-merged **43**, needs_review **196**, unchanged
7,376; 239 decision events + 1 summary event (seq 7,858); ledger
valid; new head `c444a88e417684cc34de7ec0f5dbff910ff3f025f298079abbff163b7a918535`.

* **Head differs from W4's run (`73d2bb15…`) with identical counts.**
  That is expected, not a discrepancy: ledger events carry timestamps,
  so the head is not reproducible across runs — the *decision set* is
  deterministic, the head is not. (Copy sha256 after decisions:
  `8e77016d…`, 294,387,712 bytes; W4 reported `8551c94c…`,
  294,383,616 bytes — same cause.)
* C-1..C-10 on this copy: **ALL PASS**. Key details: events 7,858;
  links 239 (`alias-of` 43, `related` 196); by_status
  `{active: 7376, needs_review: 196, superseded: 43}`; head before
  migration still pair head `0cdaad1c…`; XOVEI 1,217 = pair; 0
  dangling; FK probe clean; read-back 16/16.

## 3. F2 divergence — now pinned to exact atoms (new evidence)

The known divergence: decisions-on ingest gives 44 merged / 194
flagged; `apply-decisions` replay gives 43 / 196. Previously this was
recorded only as counts plus a "tie-break class" hypothesis. This
verification reproduced **both** paths per-atom and classified every
difference.

### 3a. How the ingest path was reproduced

No stored per-atom record of the ingest path's decisions exists: the
pair's own ledger has no F2 decision events at all (its
`continuity.db` holds only 7,615 `atom_stored` + 2 `ingest` events;
0 atoms with `supersedes` set), and the 44/194 figures come from
`tests/test_migration.py::test_full_ingest_7615_atoms_zero_duplicates`,
which runs `ingest_file` with decisions on over the fresh
`re-extract-2026-12-02/atoms.jsonl` in a temp store. So the ingest
path was re-simulated: `~/workspace/.wf10-cutover-check/simulate_ingest.py`
walks `atoms.jsonl` in file order, calls the one-store copy's
`assess_near_dup` against an index built from only the atoms seen
earlier, records the decision, then indexes the atom (33m14s). Result:
**43 auto-merge / 194 needs_review / 7,378 unchanged** — one merge
short of the test's 44. The missing merge is explained in §3c; it is
not a simulation error.

### 3b. Per-atom diff: ingest-order vs sorted-id replay

Replay decisions (239, from the copy's ledger events) vs simulated
ingest-order decisions (237). Only **98 atoms agree exactly** (same
decision, same candidate). The 223 differences classify completely,
with no residue:

| Class | Count | Mechanism (verified for every atom in the class) |
|---|---|---|
| Exact agreement | 98 | Same decision, same candidate |
| Sim-only (ingest decides, replay doesn't) | 82 (64 flag + 18 merge) | **All 82** have a candidate with a *larger id* than the atom — invisible to replay's `candidate id < atom id` filter |
| Replay-only (replay decides, ingest doesn't) | 84 (65 flag + 19 merge) | **All 84** have a candidate *later in JSONL* than the atom — not yet ingested when ingest assessed it |
| Same decision, different candidate | 56 | Candidate sets differ, so the best pick differs; 51 where the ingest pick is earlier in JSONL, 5 where the replay pick is |
| Different decision (merge vs flag) | 1 | `atom_7e7bf01a6e557aae`: ingest auto-merges (Jaccard 0.974 vs candidate at JSONL 4,075); replay flags it (Jaccard 0.000, Hamming 3 vs a different candidate at JSONL 4,074) |

Net count reconciliation: merges 43 = 43 (sim) − 1 (the diff-decision
atom) − 18 (sim-only merges) + 19 (replay-only merges) + 1 (cycle
atom, §3c, ingest only); flags 196 = 194 + 1 (diff-decision) − 64 +
65. Cluster-level view: distinct canonical atoms 175 (ingest) vs 179
(replay), only 84 shared — **the canonical atom chosen per near-dup
cluster differs most of the time, even though the counts nearly agree.**
Any pin that only reconciles counts is insufficient; it must pin
canonical selection.

### 3c. The 44th ingest merge is a MUTUAL MERGE CYCLE — batch-visibility leak (proven)

The two same-`norm_hash` groups in the corpus:

* Group 1 (`56e05f74…`): `atom_a1ce01ef5c9ad10c` (JSONL 878, batch 0),
  `atom_cf3675bf86a9ea99` (JSONL 1,889, batch 1) — later merges into
  earlier in both paths. Clean.
* Group 2 (`7b3cc4f1…`): `atom_0dfa6bd8078bc026` (JSONL 7,290, batch 7),
  `atom_a574280c4666b587` (JSONL 7,323, batch 7) — **same batch**.

Root cause: `_write_batch` INSERTs **all** atoms of a batch into the
`atoms` table first, then loops `index_atom` → assess per atom. But
`find_candidates`' exact-match source is `SELECT id FROM atoms WHERE
norm_hash = ?` — it reads the **atoms table**, not the shingle/SimHash
index. So when the earlier atom (7,290) is assessed, the later atom
(7,323) is already in the table though not yet indexed, and is returned
as a same-`norm_hash` candidate. The earlier atom auto-merges into the
later one; when the later atom is assessed, the earlier one (now
indexed) is returned the same way, and it auto-merges back. **Both
atoms end superseded, each pointing at the other.**

Proven by micro-test (scratch store, 2-atom JSONL, same order, same
batch — `~/workspace/.wf10-cutover-check/micro2.db`):
both atoms `superseded`, `0dfa… supersedes a574…` and
`a574… supersedes 0dfa…`, with two `atom_merged` events
("identical normalised text", Jaccard 1.0, Hamming 0, each direction).
That is ingest merge #44, and it is a **cycle**: following
`supersedes` from either atom returns to it. The replay cannot
reproduce it by construction (its `supersedes` always points at a
smaller id, so cycles are impossible) — hence replay 43 vs ingest 44.
My simulation assessed before inserting (strictly-earlier visibility),
so it correctly shows 43 and isolates this atom as the entire
merge-count gap.

This is NOT a tie-break. It is a candidate-visibility leak in the
ingest path, and it is the only merge-count difference. (The dual-db
45 vs one-store 44 gap, README divergence 5, is the separate
set-iteration-order class documented in the migration report §3 and
was not re-measured here.)

### 3d. Genuine tie-breaks exist too — and are decided by set membership, not pick order

Example: `atom_09c322df7bbabe89` is flagged in both paths with
(Jaccard 0.000, Hamming 2) — an exact score tie between two
candidates — but ingest picks `atom_3a3621e343c4e49d` (JSONL 188) and
replay picks `atom_025ed8d64db85d30` (JSONL 6,707). `find_candidates`
sorts by (−Jaccard, Hamming) with a stable sort over sorted ids, so
among exact ties the smallest id wins *within the available set* — but
the two paths offer different sets, so different tied candidates win.
The pin must therefore define the candidate *set*, not just the sort
key.

## 4. F2 tie-break pin design (NEAR_DUP_RULE_VERSION bump plan)

### 4a. Where the version lives (correction to the brief)

`NEAR_DUP_RULE_VERSION = "f2-1.0"` lives in
`one_store/one_store.py:151` — **not** in either `near_dup.py`.
Neither `dual-db/near_dup.py` nor `one-store/near_dup.py` defines a
rule version at all. The pin therefore starts by making the version
real: add `NEAR_DUP_RULE_VERSION` to **both** `near_dup.py` copies as
the single source of truth, imported by `one_store.py` (and by
`dual_db.py` for its copy), so a rule change cannot ship in one copy
without the other.

Related drift found: the two `near_dup.py` copies have diverged —
`dual-db/near_dup.py` has the Dec 8 Batch 0 fix (`clean_for_index`,
`MAX_CANDIDATES = 100`, batched candidate fetch; 15 hits for those
names) while `one-store/near_dup.py` has **zero** occurrences of
either. The Batch 0 change is input-affecting (it changes shingles /
SimHash, hence scores and decisions). Any version bump must state
which copy it applies to; the pin below is written for the one-store
copy as the cutover-relevant one, and the copies must be re-synced
(or the divergence explicitly versioned) before `f2-2.0` is cut.

### 4b. The pin — three rules (all testable, all in `near_dup.py` + `one_store.py`)

**P1 — Candidate visibility is the index only (fixes the §3c leak and
the cycle).** `find_candidates`' exact-match source must not read the
`atoms` table. Restrict the `norm_hash` lookup to atoms present in
the near-dup index (`JOIN atom_simhash ON atom_simhash.atom_id =
atoms.id`, or equivalent). Effect: an atom is a candidate only once
indexed, in both paths; a same-batch later atom is invisible to the
earlier atom's assessment, exactly as the shingle/SimHash sources
already behave. The mutual-merge cycle becomes impossible on the
ingest path as well as the replay path. Regression test: the §3c
2-atom micro-test must yield exactly **one** merge (later into
earlier), not two.

**P2 — Canonical selection is a pinned total order over the full
candidate set (fixes the §3b re-picking).** Define, in `near_dup.py`
docstring + code, the decision order as: (1) `same_norm_hash` first;
(2) Jaccard desc; (3) Hamming asc; (4) **atom id asc** as the final
tie-break — and require `find_candidates` to return candidates in
exactly that order (it already sorts by (−Jaccard, Hamming) over
sorted ids; the pin makes the id tie-break explicit and adds a test
with a constructed exact tie). This does **not** make ingest and
replay agree per-atom — they cannot, because their candidate sets
differ by construction (§3b: earlier-in-JSONL vs smaller-id) — and
the pin must say so. What it pins is: *given the same candidate set,
the pick is unique and reproducible*, which is currently true by
accident of a stable sort and must become true by specification.
Document the residual, expected divergence: ingest and replay can
differ only on atoms whose qualifying candidate is earlier in one
ordering and later in the other; the §3b classification is the
acceptance test for that claim (every differing atom must fall in one
of the sim-only / replay-only / diff-candidate classes, with the
stated order relation — 223/223 did).

**P3 — Replay candidate set stays `id < atom id` (keep), and the
ingest path keeps JSONL order (keep).** No change to either order.
The alternative — making ingest assess in sorted-id order — is
impossible at ingest time (atoms arrive over time), and making replay
use JSONL order is impossible after migration (ingest order is not
stored). The pin is therefore P1 + P2 plus an explicit statement that
a ±1-cluster count difference between the paths is expected and
bounded, with §3b as the measured bound for this corpus.

### 4c. Version bump procedure

1. Implement P1 + P2 (+ regression tests: §3c micro-test expecting 1
   merge; an exact-tie test expecting the smaller id; the §3b
   classification test on the full corpus expecting the same class
   structure with the cycle atom removed).
2. Bump `NEAR_DUP_RULE_VERSION`: `"f2-1.0"` → `"f2-2.0"` in
   `near_dup.py` (new home) and remove the constant from
   `one_store.py` (import it instead). Do the same in the dual-db
   copy if it is re-synced at the same time; otherwise record the
   dual-db copy as still `f2-1.0` (pre-Batch-0 inputs) and do not
   claim one version covers both.
3. `apply-decisions` already refuses a run under a different rule
   version after a run completed (tested: `test_cutover.py`,
   `test_apply_decisions_other_rule_version_refused`), and refuses a
   wrong expected head — so a `f2-2.0` re-measure can only run on a
   fresh copy at the migration head, never over the top of a `f2-1.0`
   run. No code change needed for that guard.

### 4d. Re-measure plan (after the bump lands)

On a fresh copy of the staged store (never the staged file):

```bash
cd ~/workspace/github-apex-core/one-store
python3 one_store.py apply-decisions --db <copy>.db \
    --expected-head 7627fc2c450aca3c55eeebfa110e54f5f4b91adda00bf835c8e2dda0c873609b \
    --rule-version f2-2.0
python3 -c "from one_store import verify_cutover; ..."
```

Expected / acceptance criteria:

| Measure | Expected under f2-2.0 | Why |
|---|---|---|
| Auto-merged | **43** (unchanged) | The cycle atom no longer double-merges; but the other merge was already counted once — net merges stay 43. If it comes out 44, the P1 fix did not take |
| Flagged | **196** (unchanged) | P1/P2 do not change flag thresholds or the replay candidate set |
| Decision events | 239 + 1 summary; 7,858 events total | Same as f2-1.0 replay |
| Cycle check | 0 atoms whose `supersedes` target supersedes them back | Direct SQL on the copy |
| `verify_cutover` | C-1..C-10 all PASS | Same as §2b |
| Ingest-path re-check | `test_migration.py` full-ingest test: **43** superseded / 194 flagged (was 44/194) | P1 removes the cycle merge from the ingest path too; the test's 44 must be updated to 43 with a comment citing this report §3c |
| Tests | `test_cutover.py` 12/12, `test_migration.py` full suite green, `test_parity.py` green | Parity between the near_dup copies must be re-proven if they are re-synced |

Then update `one-store/CUTOVER_2026-12-08.md` §1 with the new table
and bump the rule version recorded there, and record the new
(decision-set, not head — heads vary run to run, §2b) in this report's
successor. **Do not re-measure against the staged file** — the staged
store must stay at the migration head until cutover is approved, so
any future `apply-decisions` can still use `--expected-head
7627fc2c…`.

## 5. What cutover execution would do (not done)

For the record, the two commands the coordinator would run, in order,
against the staged store:

```bash
cd ~/workspace/github-apex-core/one-store
python3 one_store.py apply-decisions --db agios_store.db \
    --expected-head 7627fc2c450aca3c55eeebfa110e54f5f4b91adda00bf835c8e2dda0c873609b
python3 one_store.py cutover --db agios_store.db \
    --lib ~/workspace/goals/agios-v1-core-build/hidden_files/processing-run-2026-12-01/db/atomic_library.db \
    --cont ~/workspace/goals/agios-v1-core-build/hidden_files/processing-run-2026-12-01/db/continuity.db
```

The second writes `one-store/cutover.json` and the repo-root
`CANONICAL_STORE.json` pointer. Rollback is pointer-only
(`one_store.py rollback --pointer ../CANONICAL_STORE.json …`); the
pair is preserved read-only either way. **None of this was run.**
(The `apply-decisions` step is optional for cutover — §2a shows the
as-migrated store already passes C-1..C-10 — but applying it first is
the documented order, and it is the step the F2 divergence attaches
to.)

## 6. What is still blocked / needs a decision

1. **Cutover execution — needs Roger / coordinator call.** All
   verification passes; the decision to run §5 (and whether to apply
   F2 decisions first) is the owner's, not this worker's. Nothing is
   blocked on verification.
2. **F2 pin (P1–P3) — needs the Batch 0 coordinator / owner call.**
   The pin is designed (§4) but not implemented; the `f2-2.0` bump
   and re-measure (§4d) are downstream of it. Cutover is not gated
   on the pin — the divergence is recorded, bounded, and
   classification-complete — but if the pin lands first, re-measure
   before cutting over.
3. **280 MB staged file cannot be pushed to GitHub as-is** (100 MB
   limit). Unchanged. Keep staged locally, move to Drive, use Git
   LFS, or rebuild on demand — separate decision, not a cutover
   blocker for local use.
4. **Near-dup copies drifted** (§4a): Batch 0 was never ported to
   `one-store/near_dup.py`. Until re-synced, the dual-db and
   one-store rules are different rules and must not share a version
   number.
5. **Graph engine / XOVEI consumers still open the pair by path**
   (except the graph engine's new `--store` option). Cutover changes
   the pointer, not the consumers; consumer migration is separate
   work.

## Appendix — evidence

* This report: `~/workspace/github-apex-core/one-store/CUTOVER_READINESS_2026-12-08.md`
* Scratch / evidence dir: `~/workspace/.wf10-cutover-check/`
  (`store-copy.db` = as-migrated copy, sha256-verified;
  `store-decisions.db` = decisions-applied copy;
  `atomic_library.db` + `continuity.db` = pair copies;
  `verify_no_decisions.json`, `verify_with_decisions.json` = full
  C-1..C-10 detail; `simulate_ingest.py` + `ingest_order_decisions.jsonl`
  = ingest-order reproduction; `sim-index.db` = its scratch index;
  `micro2.db` + `pair2.jsonl` = cycle proof.)
* Sources read: `one-store/CUTOVER_2026-12-08.md`,
  `one-store/MIGRATION_RUN_REPORT_2026-12-02.md`,
  `one-store/migration_run_2026-12-02.json`,
  `one-store/README.md`, `one-store/one_store.py`
  (`verify_cutover`, `_write_batch`, `_apply_near_dup_decision`,
  `_decide_for_apply`, `NEAR_DUP_RULE_VERSION`),
  `one-store/near_dup.py`, `dual-db/near_dup.py`,
  `one-store/tests/test_cutover.py` (12/12 re-run),
  `one-store/tests/test_migration.py` (44/194 provenance),
  `~/workspace/goals/agios-v1-core-build/hidden_files/AGIOS_BUILD_CONTINUATION_2026-12-08.md`
  (W4 section).
* Timings (this VM): `verify_cutover` ~8–16 s per run;
  `apply-decisions` 7m17s; ingest-order simulation 33m14s;
  `test_cutover.py` 125 s.
