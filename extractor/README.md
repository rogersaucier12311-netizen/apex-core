# AGIOS Atomic Extractor — repaired (RC-2 fix)

Stdlib-only Python. Extracts atoms from source files into a JSONL atom
library, with stable content-addressed IDs and cross-run dedup.

This is **Step 1** of the AGIOS V1 build plan
(`~/workspace/goals/agios-v1-core-build/V1_BUILD_PLAN_2026-12-01.md`
§4 Step 1). It is a new additive module beside `handoff-core/`; no
handoff-core file was modified, and nothing here is pushed to GitHub
(staging only).

## What it is

```
extractor/
  __init__.py            package marker
  __main__.py            `python3 -m extractor` entry point
  extractor.py           the extractor: readers, splitting, typing,
                         quality, checkpoint, CLI
  pdf_text.py            pure-stdlib PDF text extraction
  quality_gate.py        producer-boundary quality gate (F5): validates
                         every atom before emission; EXTRACTOR_VERSION
  quarantine.py          quarantine store (F5): SQLite table for
                         gate-failed records, never silently dropped
  tests/
    test_extractor.py    26 tests (see below; the hand-built PDF
                         fixture is embedded as base64 in the test)
    test_quality_gate.py 10 tests: gate rules, version/confidence on
                         every emitted atom, quarantine round-trip
                         and list-by-version, gate wiring
```

Run from `~/workspace/github-apex-core/`:

```bash
python3 -m extractor extract <paths...> --out atoms.jsonl \
    --checkpoint checkpoint.json [--report report.json] [--run-id ID] \
    [--quarantine quarantine.db]
```

`<paths...>` are files and/or directories (directories are walked
recursively). `--out` is **appended to** — new atoms only; a second run
over unchanged input appends nothing. `--checkpoint` is a JSON file
holding the seen atom IDs and per-file source hashes; it is the dedup
memory — if it is deleted, the next run re-emits (see "Still open").
`--report` writes the per-file run report (status `ok` / `partial` /
`failed` per file, new-atom count, failure reasons). `--quarantine`
is the SQLite quarantine DB for gate-failed atoms (default:
`<checkpoint dir>/quarantine.db`); it is only created when a record
actually fails the gate.

Exit code is 0 when the run completes (even if individual files
failed — their failures are in the report); non-zero only for CLI
misuse or an unreadable input path.

## The RC-2 fix

The RSOS original (`work/dbx-b002/rsos_103818/package_20260521_103818/
bin/extract_atomic.py`) deduped by content hash **within a run only**
and minted IDs as `atom_<uuid4 hex[:16]>` — a fresh random ID per atom,
per run. A second run therefore appended a full duplicate set:

```
42,704 = 2 x 21,350 + 4   (only 21,350 distinct ids vs 21,354 distinct
                           content hashes — the shipped library is a
                           doubled library, not 42,704 distinct atoms)
```

This module fixes the defect class three ways:

1. **Content-addressed IDs.** `id = "atom_" + sha256_hex(canonical_text)[:16]`,
   where `canonical_text` is the text stripped with internal whitespace
   collapsed to single spaces. Identical text = identical ID, in every
   run, on every machine. The `atomic_store.py` deterministic
   `atom_<sha256[:16]>` pattern is the same idea; the moto v6 pattern
   (stable SHA-256 IDs + checkpoint) is the documented fix shape.
2. **Cross-run dedup via checkpoint.** A JSON checkpoint persists the
   set of seen atom IDs plus each file's SHA-256. Unchanged files are
   skipped outright; changed files re-extract but only genuinely new
   atoms are emitted. (Divergence from moto v6: moto checkpointed
   *file paths*, so a renamed/moved file re-emitted; this checkpoints
   *atom IDs*, so a rename still dedups and only real content changes
   emit.)
3. **No atom is ever minted from an error.** The RSOS `read_docx` /
   `read_odt` returned `"[DOCX_EXTRACTION_ERROR] ..."` *as content*,
   which then became atoms; its PDF branch returned the literal stub
   `"[PDF_DETECTED] PDF text extraction will be added in a later
   batch."`, which is how 302 PDFs were recorded as extracted with
   zero real content. Here every reader raises on failure and the
   file is reported `failed` instead.

Test `test_legacy_rsos_minting_doubles` reproduces the old behaviour
(with the RSOS minting rule copied into the test) and shows it
doubling, then shows the repaired extractor emitting 0 new atoms on
the second run over the same fixture.

## The atom contract (fixed — other V1 pieces build against this)

```json
{
  "id": "atom_5b23f177643dba4f",
  "content": "The router scores each atom and picks a bucket. ...",
  "content_hash": "5b23f177643dba4f... (full sha256 hex of canonical_text)",
  "atom_type": "DEFINITION",
  "source_path": "/path/to/notes.md",
  "source_sha256": "195f26cc... (sha256 of the source file)",
  "source_offset": 0,
  "run_id": "d72e767407a7457ca8ce51137c0388ff",
  "extracted_at": "2026-12-02T04:17:45.598715Z",
  "quality": {"defensive": false, "reason": null},
  "extractor_version": "extractor/1.1",
  "confidence": 1.0
}
```

- `id`: `"atom_" + sha256_hex(canonical_text)[:16]`.
- `content`: the atom text as split (paragraph breaks preserved);
  `content_hash` is the full SHA-256 hex of `canonical_text`.
- `atom_type`: one of handoff-core's 12 types — `CLAIM`,
  `REQUIREMENT`, `DECISION`, `OBSERVATION`, `DEFINITION`, `FORMULA`,
  `HYPOTHESIS`, `ASSUMPTION`, `PROCEDURE`, `CORRECTION`, `EVENT`,
  `SPECIFICATION` — where the content maps to one, else `"text"`.
  Mapping is conservative and content-based (see `detect_atom_type`
  in `extractor.py`: `must`/`shall` → REQUIREMENT, `is defined as` /
  `stands for` → DEFINITION, `Step N` / numbered steps → PROCEDURE,
  `decided`/`approved` → DECISION, `observed`/`measured` →
  OBSERVATION, `hypothesis`/`assume` → HYPOTHESIS/ASSUMPTION,
  `equation`-shaped `X = ...` → FORMULA, etc.). Everything else is
  `"text"`. This replaces the RSOS keyword classifier (`engine_atom`,
  `schema_atom`, ...), whose labels exist nowhere in handoff-core and
  cannot be consumed by the store.
- `source_offset`: character offset of the chunk within the cleaned
  full text of its source file (`null` only when not computable).
- `run_id`: one random hex per run (a run identifier, not an atom ID).
- `extracted_at`: ISO-8601 UTC.
- `quality`: `{"defensive": bool, "reason": str | null}` — see below.
- `extractor_version`: the extractor version that minted the atom
  (`quality_gate.EXTRACTOR_VERSION`, currently `"extractor/1.1"`).
  Bump it whenever extraction, splitting, typing, or quality logic
  changes in a way that could change atom content. The store indexes
  it, so one query lists every atom a bad version produced, for
  re-extraction (`dual_db.list_by_version` / `dual_db list-version`).
- `confidence`: extraction-fidelity confidence in [0, 1]
  (`quality_gate.compute_confidence`: 1.0 on a clean read, −0.05 per
  failed PDF stream, floor 0.5). A defensive quality flag does NOT
  lower confidence — the garbage was read faithfully, and `quality`
  already carries the flag.

**Divergence from handoff-core, stated:** handoff-core's *types* are
reused verbatim, but its `intake.create_atom` mints fresh random IDs
(`atm_<uuid4>`) — the same RC-2 class of defect this module fixes.
Its ID minting is deliberately NOT reused. A future step should either
teach `intake.create_atom` to accept a caller-supplied content-hashed
ID, or route all atom creation through this extractor.

## Text splitting

The RSOS rule is kept where it was sound: split on markdown headings
and blank lines, accumulate sections into chunks up to 1800 chars; a
single section longer than that is hard-split. Two changes:

- Hard splits now fall on a word boundary where one exists within the
  last 100 characters of the cut point, instead of slicing mid-word
  (RSOS sliced mid-word).
- Chunks shorter than 20 characters are not atoms (kept from RSOS);
  if every chunk of a file is too short, the file is `failed` with
  reason `no_extractable_text`, not stored as a stub atom.

## Quality flag (replaces the RSOS keyword defensive-flagging)

The RSOS rule flagged ~95% of atoms by keyword. The replacement is a
stated, deterministic, content-based rule (`assess_quality`): an atom
is defensive only when it is

- `encoding_garbage` — >2% U+FFFD replacement chars, or >5%
  control/non-printable characters; or
- `boilerplate` — >50% of its lines identical, or a single token
  repeated; or
- `overlong` — >4000 chars after splitting (a split failure); or
- `symbol_soup` — <15% alphabetic characters (dumped table borders,
  binary bleed).

Ordinary prose, code, and lists pass: on normal text this flags ~0%.
A defensive atom is still emitted (with the flag and reason) — the
flag is a signal for downstream review, not a deletion.

## Per-file status

- `ok` — at least one atom emitted, nothing failed.
- `partial` — atoms emitted, but part of the file failed (e.g. some
  PDF streams undecodable, or some chunks dropped as too short).
- `failed` — zero atoms emitted: empty/too-short file, unsupported
  extension, undecodable file, encrypted PDF, corrupt DOCX/ODT, or a
  PDF with no extractable text (e.g. image-only). Failed files are
  re-checked on every run (a later run may succeed if the file
  changes); they never produce atoms.

## PDF extraction (`pdf_text.py`, stdlib only)

**Handles:** plain (uncompressed) content streams; FlateDecode
streams (zlib); text-showing operators `Tj`, `TJ`, `'`, `"`; literal
strings `(...)` with PDF escapes (including octal) and hex strings
`<...>` (Latin-1, or UTF-16BE when BOM'd); ToUnicode CMaps
(`beginbfchar` / `beginbfrange`, including array form), applied
per font where the file lets the font be identified (`/F-name size
Tf` + page `/Font` resource map + the font's `/ToUnicode` reference),
with all CMaps merged as a fallback when no font is in effect.

**Cannot handle:** encrypted PDFs (raises `PdfEncryptedError`, file
reported `failed` with reason `pdf_encrypted`); non-Flate filters
(DCTDecode, JPXDecode, JBIG2Decode, LZWDecode, ASCII85Decode,
RunLengthDecode, CCITTFaxDecode — the stream is counted failed, never
silently treated as empty); fonts with no ToUnicode entry (glyph codes
fall back to raw byte values, which usually read as garbage and trip
the encoding-garbage quality rule); image-only/scanned PDFs (no text
layer, no OCR — reported `failed`); text in annotations, form fields,
or embedded files; a PDF whose fonts map the same glyph code to
different characters and whose `Tf` operators cannot be resolved
(a few characters may decode wrongly — the merged-fallback case).

**Verified against real PDFs** (in addition to the hand-built PDF
embedded in the test file, which covers Flate + plain streams and
`Tj` + `TJ`): `laneb.pdf` (48 KB, 10/10 streams, now reads
"Feb 21, 2026, 10:47:01 AM Lane B Personal Finance App Features …"),
`triladderal.pdf` (14/14), `building_autonomous.pdf` (26/26,
43,941 chars), `codex168651.pdf` / `codex168654.pdf` (13/13 each),
`meta_timestamp_cycle.pdf` (935/935, 248,124 chars),
`gpt_cht_1.pdf` (999/999, 1,246,300 chars). All seven extract with
zero failed streams.

Two performance defects found and fixed during that verification
(they matter because the corpus has multi-MB PDFs):
- the TJ-span containment check was quadratic in the number of `Tj`
  ops (~25 s on a 300 KB PDF) — now a binary search;
- the stream-dictionary lookup rescanned the file prefix before every
  stream (quadratic, hung on a 4.7 MB PDF) — object starts are now
  computed once and bisected.

## What the RSOS original did (recorded for the store/DB agents)

Read at `work/dbx-b002/rsos_103818/package_20260521_103818/bin/
extract_atomic.py`. Real behaviour, verified by reading the code:

- Splitting: headings/blank lines, 1800-char budget, mid-word
  hard splits; chunks <20 chars skipped silently.
- Dedup: content-hash set **within a run only**; `INSERT OR REPLACE`
  keyed on fresh random UUIDs, so a rerun appended duplicates.
- IDs: `atom_<uuid4 hex[:16]>`.
- PDF: stub string, recorded as extracted.
- DOCX/ODT: real readers, but errors returned *as content*.
- Scoring/typing: keyword-substring engine hints, vector tags, and
  atom types (`engine_atom`, `schema_atom`, `business_atom`,
  `implementation_atom`, `doctrine_atom`, `knowledge_atom`) — none of
  which exist in handoff-core; the 1.0–10.0 `score_atom` is not
  carried over (no W-score exists yet; scoring belongs to Step 3).
- It also wrote to SQLite (`atomic_units`, `source_files`,
  `continuity_events`) and read a manifest — this module does not:
  it writes JSONL atoms + a checkpoint only. The DB landing is
  Step 2's job; the store agent should read `atoms.jsonl` and key on
  `id` (content-hash, so `INSERT OR IGNORE` / upsert by `id` is safe
  and a rerun is a no-op).

The moto v6 fix pattern was read at
`work/drv-b010/36_moto_extractor.py` (also 37, 39, 59 and
`work/dbx-b008/files/11_moto_extractor.py`): stable SHA-256 IDs +
checkpoint. Moto v6 itself is not runnable as-is (hardcoded
`/storage/...` paths, every atom mislabelled `ethereum_dropbox`,
phone-only logging path) — the pattern was taken, not the code.

## Quality gate + quarantine (F5 follow-on, 2026-12-02)

Every atom passes the producer-boundary quality gate
(`quality_gate.gate_atom`) before it is emitted. The gate checks
exactly three things: required fields present; source pointer present
(non-empty `source_path` + 64-hex `source_sha256`); confidence present
and in [0, 1]. A record that fails is **quarantined, never stored as
an atom and never silently dropped**: it goes to the quarantine SQLite
table (`quarantine.py`: `quarantine_atoms` — raw payload, failure
reasons, extractor version, run id) and its id stays out of the
checkpoint's seen set, so a fixed rerun can still emit it. The run
report carries a `quarantined` count per file and in total; a file
whose atoms were all quarantined is reported `failed` with reason
`all_atoms_quarantined`.

In practice the extractor builds its own atoms, so its own gate
failures should be rare — the gate exists to catch producer bugs
loudly (a reader returning a record without a source pointer, a
confidence outside [0, 1]) instead of letting malformed atoms reach
the store. The store re-checks the contract on ingest
(`dual_db.validate_atom`, which also requires `extractor_version` and
`confidence`); the gate is the producer-side half of the same rule.

## Tests

```bash
cd ~/workspace/github-apex-core
python3 -m unittest discover -s extractor/tests -v
```

**36/36 pass** (0.5 s): the original 26, plus 10 in
`tests/test_quality_gate.py` — gate passes a valid atom and rejects
each missing field, a missing/bad source pointer, and confidence
missing/out-of-range/non-numeric; `compute_confidence` spot checks
(clean 1.0, PDF streams −0.05 each floor 0.5, defensive does not
lower it); every emitted atom carries `extractor_version` +
`confidence` in [0, 1]; quarantine round-trip + list-by-version
filter; a forced gate failure quarantines the record (0 atoms
written, 1 row in quarantine with its reasons) and the fixed rerun
emits the atom; a clean run reports `quarantined: 0` and creates no
quarantine DB.

The original 26 prove:

- (a) stable IDs — same input twice gives identical IDs (including
  across whitespace variants that canonicalise identically);
- (b) cross-run dedup — second run over the same files emits 0 new
  atoms; a changed file re-extracts only its new atoms; and the
  legacy RSOS minting rule, reproduced in the test, doubles the set
  while the repaired extractor does not;
- (c) PDF text actually extracted — hand-built fixture (Flate +
  plain streams, `Tj` + `TJ`) and the real corpus `laneb.pdf`
  (skipped if the corpus is absent);
- (d) empty/failed files reported, not stored — empty file, too-short
  file, unsupported extension, image-only PDF, corrupt DOCX, and a
  run report counting the failures;
- (e) CLI end-to-end — `python3 -m extractor extract ...` twice over
  a mixed corpus (md/txt/PDF/empty), second run prints
  `new atoms: 0` and the output file is byte-identical.

Also covered: the full atom-contract field set, source SHA-256,
quality-rule spot checks (prose/code pass; garbage/boilerplate/
symbol-soup/overlong flagged), atom-type mapping spot checks,
word-boundary hard splits, and real DOCX extraction.

## Live demo (2026-12-01, this machine)

```bash
python3 -m extractor extract /tmp/ext-demo/corpus \
    --out /tmp/ext-demo/atoms.jsonl \
    --checkpoint /tmp/ext-demo/checkpoint.json
# Run 1: files: 4 total, 3 ok, 0 partial, 1 failed, new atoms: 5
#   quarantined: 0
#   FAILED .../empty.txt (no_extractable_text)
# Run 2: files: 4 total, 0 ok, 0 partial, 1 failed,
#   3 skipped-unchanged, new atoms: 0  quarantined: 0
# 5 atoms total, 5 unique ids, 0 defensive-flagged, 4 from real PDFs.
```

## Still open

- **Checkpoint loss = re-emission.** If `checkpoint.json` is deleted
  (or the output is moved to a machine without it), the next run
  re-emits all atoms. The IDs are still identical (content-hash), so
  a store keyed on `id` dedups them — but a bare JSONL consumer would
  see duplicates. If the store agent wants belt-and-braces, it should
  dedup on `id` at import (it should anyway).
- **Checkpoint is local state, not shared.** Two machines extracting
  the same corpus with different checkpoints each emit a full set;
  again, `id`-keyed import is the backstop.
- **Rebuild-vs-migrate for the shipped 42,704 DBs** (plan §4 Step 1
  open decision) is untouched by this module — it produces a clean
  atom set; what happens to the duplicated legacy DBs is a Step 2
  decision (Roger / coordinator call).
- **PDF coverage is best-effort.** See the "Cannot handle" list
  above. A corpus-wide PDF sweep (how many of the 302 PDFs yield real
  text now) has not been run — that belongs with Step 2's canonical
  extraction run, not with this module's tests.
- **`run_id` is random per run.** Two runs over the same input
  produce atoms with different `run_id`/`extracted_at` but identical
  `id`/`content_hash` — that is by design (identity lives in the
  content hash, provenance in the run fields).
- **Handoff-core `intake.create_atom` still mints random IDs.**
  Anything creating atoms through handoff-core bypasses this fix
  until it accepts caller-supplied content-hashed IDs.
