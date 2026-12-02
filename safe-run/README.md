# safe-run — RC-1 + C-709 fixes (staged 2026-12-01)

The first repair step toward a running AGIOS V1, following the fix order
in `AGGREGATED_MASTER_FILE_V1.md` §6.10: **(1) safe-run self-detection
fix + detector extension-filter fix** — before any extractor, router,
Tri-Ladderal, or acronym work.

## The two bugs (both PROVEN in the processed layer, not guessed)

**RC-1 / C-704 — the guarded pipeline refuses its own stages.**
`bin/rsos_safe_run.sh` is invoked as
`bash bin/rsos_safe_run.sh stage_4 bash bin/run_pipeline_stage_4.sh`,
so the runner's own command line contains `bash bin/run_pipeline_stage_4.sh`,
which matches its own `bash .*run_pipeline_stage` detection pattern.
All 8 guarded-stage refusal logs of 2026-05-21 show the detected
"active" processes as two copies of safe_run's own command line and
nothing else. The 2026-05-21 version carried a comment claiming
self-exclusion and a `python3 .*` / `bash .*` prefix change — but that
fix was already live by 07:45 and the 07:54+ refusals happened with it
in place, so the prefix change is PROVEN insufficient. The pipeline only
ran by bypassing the guard or via the unguarded `fast_refresh_no_reextract.sh`.
Provenance: `L1_DBX_B004.md` §4.5/§5; `AGGREGATED_MASTER_FILE_V1.md`
§6.10, §17; `PARTIALS_CLOSURE_L1.md` §5 (C-704).

**C-709 — the detector reports 441 present files as "deleted".**
`engines/intake/source_change_detector.py` computes
`deleted = old_paths - new_paths`, but `current_sources()` never lists
files outside `ALLOWED_EXTENSIONS` while the old `source_files` table
holds them with status `skipped_extension` (written by `scan_intake.py`).
Every skipped file therefore looked deleted, and the recommendation
flipped to `FULL_STAGE_1_REQUIRED` on a phantom change.
Provenance: `L1_DBX_B004.md` §5 (G-15); `AGGREGATED_MASTER_FILE_V1.md`
§6.10 (fix order item 1).

## What was changed (and only this)

Base files: the 2026-05-21 RSOS package `package_20260521_103818`
(local: `~/workspace/agios-drive-inventory/work/dbx-b002/rsos_103818/`).
Original SHA-256s are in `ORIGINAL_SHA256SUMS.txt`; the staged copies
differ from the originals only in the hunks below (verify with `diff`).

**`bin/rsos_safe_run.sh`** (fix RC-1):
- `active_rsos_processes()` now drops any `ps` line mentioning
  `rsos_safe_run.sh` (that process IS this guarded run, in any
  invocation form, including an ancestor `bash -lc` wrapper) and
  drops our own PID explicitly (`$$` was never filtered).
- A genuinely concurrent second guarded stage is still caught — by the
  lock file, not by this scan. The scan keeps its purpose: catching
  UNGUARDED heavy RSOS processes.
- `PROJECT` is now `${RSOS_PROJECT:-/root/rsos_apex_builder}` so the
  script can be tested without `/root`; the default is unchanged.

**`engines/intake/source_change_detector.py`** (fix C-709):
- `detect_changes()` only calls a file "deleted" when it no longer
  exists on disk (`Path(p).exists()`). Files that still exist are
  reported separately as "skipped" (present, ineligible extension),
  with a `skipped_count` in the JSON/Markdown report.
- The recommendation logic is unchanged and now correct: only real
  deletions (or additions/changes) force `FULL_STAGE_1_REQUIRED`.
- `ROOT` is now `${RSOS_PROJECT}`-overridable for tests; default unchanged.

## Layout

The staged tree mirrors the RSOS tree, so these two files are drop-in
replacements for the same paths in an RSOS package:

```
safe-run/
  README.md
  ORIGINAL_SHA256SUMS.txt
  bin/rsos_safe_run.sh
  engines/intake/source_change_detector.py
  tests/guard_driver.sh
  tests/test_safe_run.py
```

## Verify it yourself

```sh
cd safe-run
python3 -m unittest discover -s tests -v   # 10 tests, stdlib only
```

The suite proves both bugs against the original code (T1, T8 reproduce
them) and proves the fixes (T2–T7, T9–T10), including that the guard
still refuses a real conflicting process and a live lock file.

## What this does NOT yet prove

These fixes are verified in isolation on this machine, with fixture
data. They are NOT yet proven on the real RSOS pipeline: a guarded
stage run against the real RSOS tree on the Lenovo (or phone) is still
needed, and that needs the Lenovo audit to confirm where the RSOS data
landed after the Syncthing move. Until then, do not claim the pipeline
runs — claim only that the two proven defects are fixed and tested.

## Next after this

Fix order item (2): extractor stable IDs + real PDF extraction +
cross-run dedup (RC-2) — see `V1_BUILD_PLAN_2026-12-01.md` in the
`agios-v1-core-build` goal folder.
