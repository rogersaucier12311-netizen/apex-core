#!/usr/bin/env python3
"""Regression tests for the RSOS safe-run guard fix (RC-1 / C-704) and the
source-change detector fix (C-709).

What these tests prove, against the real 2026-05-21 RSOS code
(package_20260521_103818, the local copies under
~/workspace/agios-drive-inventory/work/dbx-b002/):

RC-1: rsos_safe_run.sh's active_rsos_processes() matched the runner's
own command line (its argv contains "bash bin/run_pipeline_stage_N.sh",
which matches the 'bash .*run_pipeline_stage' pattern), so every
guarded stage refused itself. The fix excludes the runner itself
(substring filter for rsos_safe_run.sh + explicit $$ PID filter).
  T1  the ORIGINAL function matches its own invocation (bug reproduced)
  T2  the FIXED function does not match its own invocation
  T3  the FIXED function also excludes an ancestor "bash -lc" wrapper
      that invoked it (substring filter, not just the PID filter)
  T4  the FIXED function still detects a real conflicting process
  T5  the FIXED script runs a trivial stage end-to-end (exit 0, lock
      removed, history record written)
  T6  the FIXED script refuses when a real conflicting process runs
  T7  the FIXED script refuses when a live lock file exists

C-709: source_change_detector.py computed deleted = old_paths - new_paths,
but current_sources() never lists files outside ALLOWED_EXTENSIONS while
the old table holds them with status "skipped_extension" — so every
skipped file was reported "deleted" (441 false "deleted" on 2026-05-21),
forcing FULL_STAGE_1_REQUIRED on a phantom change. The fix only calls
a file deleted when it no longer exists on disk, and reports present
skipped files separately.
  T8  the ORIGINAL detector reports a present skipped-extension file
      as deleted (bug reproduced)
  T9  the FIXED detector reports only the truly deleted file, and the
      skipped file under "skipped"
  T10 the FIXED detector recommends FAST_REFRESH_ONLY when the only
      differences are skipped files (end-to-end main() run)

Stdlib only. Run from the safe-run/ directory:
    python3 -m unittest discover -s tests -v
"""

import difflib
import hashlib
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAFE_RUN = HERE.parent
FIXED_GUARD = SAFE_RUN / "bin" / "rsos_safe_run.sh"
FIXED_DETECTOR = SAFE_RUN / "engines" / "intake" / "source_change_detector.py"

ORIGINAL_ROOT = Path(os.environ.get(
    "RSOS_ORIGINAL_TREE",
    str(Path.home() / "workspace" / "agios-drive-inventory" / "work" /
        "dbx-b002" / "rsos_103818" / "package_20260521_103818")))
ORIGINAL_GUARD = ORIGINAL_ROOT / "bin" / "rsos_safe_run.sh"
ORIGINAL_DETECTOR = ORIGINAL_ROOT / "engines" / "intake" / "source_change_detector.py"

# These tests reproduce RC-1 / C-709 against the ORIGINAL 2026-05-21
# tree, which lives in a Dropbox package outside the repository. When it
# is absent the tests are evidence-for-hire, not a code check, and must
# skip with a reason instead of erroring (audit finding 4.3). Point
# RSOS_ORIGINAL_TREE at the package to run them.
ORIGINAL_TREE_PRESENT = (ORIGINAL_GUARD.is_file()
                         and ORIGINAL_DETECTOR.is_file())
NEEDS_ORIGINAL = unittest.skipUnless(
    ORIGINAL_TREE_PRESENT,
    "original 2026-05-21 RSOS package not present at %s (set "
    "RSOS_ORIGINAL_TREE); these tests regenerate the historical bug, "
    "they do not exercise this repo's code" % ORIGINAL_ROOT)

STAGE_CMD = ["bash", "bin/run_pipeline_stage_4.sh"]


def extract_function(script_path, dest_path):
    """Extract the active_rsos_processes() function body from a guard script."""
    lines = Path(script_path).read_text(encoding="utf-8").splitlines(keepends=True)
    start = next(i for i, l in enumerate(lines)
                 if l.startswith("active_rsos_processes() {"))
    end = next(i for i in range(start + 1, len(lines))
               if lines[i].rstrip() == "}")
    Path(dest_path).write_text("".join(lines[start:end + 1]), encoding="utf-8")
    return dest_path


def load_detector_module(name, path, env_root):
    """Import a detector copy with RSOS_PROJECT pointed at env_root."""
    env = dict(os.environ)
    env["RSOS_PROJECT"] = str(env_root)
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    old_env = dict(os.environ)
    os.environ.clear()
    os.environ.update(env)
    try:
        spec.loader.exec_module(module)
    finally:
        os.environ.clear()
        os.environ.update(old_env)
    return module


def make_detector_project(tmp, rows):
    """Build a fake RSOS project dir: config + dropbox files + continuity.db.

    rows: list of dicts with keys path, filename, extension, size_bytes,
    sha256, status — written into source_files.
    """
    root = Path(tmp) / "rsos_apex_builder"
    dropbox = root / "dropbox"
    dropbox.mkdir(parents=True)
    config = {
        "system": "test",
        "paths": {
            "dropbox_target": str(dropbox),
            "export_target": str(root / "export"),
            "continuity_db": str(root / "continuity.db"),
            "atomic_db": str(root / "atomic.db"),
        },
    }
    (root / "config").mkdir(parents=True)
    (root / "config" / "rsos_config.json").write_text(
        json.dumps(config), encoding="utf-8")
    db = sqlite3.connect(config["paths"]["continuity_db"])
    db.execute("""CREATE TABLE source_files
        (path TEXT, filename TEXT, extension TEXT, size_bytes INTEGER,
         sha256 TEXT, discovered_at TEXT, processed_at TEXT,
         status TEXT, error TEXT)""")
    for r in rows:
        db.execute(
            "INSERT INTO source_files VALUES (?,?,?,?,?,?,?,?,?)",
            (r["path"], r["filename"], r["extension"], r["size_bytes"],
             r["sha256"], "2026-05-21T00:00:00+00:00", None,
             r["status"], ""))
    db.commit()
    db.close()
    return root, dropbox, config


@NEEDS_ORIGINAL
class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmp.name)
        self.orig_func = extract_function(
            ORIGINAL_GUARD, self.tmpdir / "func_orig.sh")
        self.fixed_func = extract_function(
            FIXED_GUARD, self.tmpdir / "func_fixed.sh")
        self.driver = HERE / "guard_driver.sh"

    def tearDown(self):
        self.tmp.cleanup()

    def run_driver(self, func_file, driver_path=None, wrapper=False):
        """Run the driver with the real runner's argv shape.

        driver_path: path used as the driver's $0 (default guard_driver.sh).
        wrapper: wrap the invocation in `bash -lc '...'` so an ancestor
        process also carries the stage command in its argv.
        """
        driver = str(driver_path or self.driver)
        argv = ["bash", driver, str(func_file)] + STAGE_CMD
        if wrapper:
            argv = ["bash", "-lc", " ".join(argv)]
        result = subprocess.run(argv, capture_output=True, text=True,
                                timeout=30)
        return result.stdout

    def test_T1_original_function_matches_itself(self):
        """RC-1 reproduced: the 2026-05-21 guard matches its own argv."""
        out = self.run_driver(self.orig_func)
        self.assertIn("run_pipeline_stage_4.sh", out,
                      "original guard should match its own invocation")

    def test_T2_fixed_function_ignores_itself(self):
        """RC-1 fixed: the guard no longer matches its own argv (PID filter)."""
        out = self.run_driver(self.fixed_func)
        self.assertEqual(out.strip(), "",
                         f"fixed guard must print nothing for its own run, got: {out!r}")

    def test_T3_fixed_function_ignores_wrapper_ancestor(self):
        """RC-1 fixed: an ancestor 'bash -lc' wrapper carrying the stage
        command is also excluded (substring filter, not just the PID)."""
        copy = self.tmpdir / "rsos_safe_run.sh"
        copy.write_bytes(self.driver.read_bytes())
        out = self.run_driver(self.fixed_func, driver_path=copy, wrapper=True)
        self.assertNotIn("rsos_safe_run.sh", out)
        self.assertEqual(out.strip(), "",
                         f"fixed guard must ignore itself and its wrapper, got: {out!r}")

    def test_T4_fixed_function_still_detects_real_conflict(self):
        """The guard still catches a genuinely conflicting process."""
        sleeper = subprocess.Popen(
            ["bash", "-c", 'exec -a "python3 scan_intake.py" sleep 30'])
        try:
            time.sleep(0.5)
            out = self.run_driver(self.fixed_func)
        finally:
            sleeper.terminate()
            sleeper.wait(timeout=5)
        self.assertIn("scan_intake", out,
                      "fixed guard must still list a real conflicting process")
        self.assertNotIn("run_pipeline_stage_4.sh", out,
                         "fixed guard must not list itself alongside the conflict")


class SafeRunEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = Path(self.tmp.name) / "rsos_apex_builder"
        self.project.mkdir(parents=True)
        self.env = dict(os.environ, RSOS_PROJECT=str(self.project))

    def tearDown(self):
        self.tmp.cleanup()

    def run_guard(self, *args):
        return subprocess.run(
            ["bash", str(FIXED_GUARD), *args],
            capture_output=True, text=True, timeout=60, env=self.env)

    def test_T5_trivial_stage_succeeds(self):
        result = self.run_guard("test_stage", "echo", "hello")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("SAFE RUN COMPLETE", result.stdout)
        lock = self.project / "data" / "locks" / "current_stage.lock"
        self.assertFalse(lock.exists(), "lock must be removed after the run")
        history = self.project / "outputs" / "manifests" / "stage_run_history.jsonl"
        records = [json.loads(l) for l in
                   history.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["status"], "success")
        self.assertEqual(records[0]["stage"], "test_stage")

    def test_T6_refuses_real_conflicting_process(self):
        sleeper = subprocess.Popen(
            ["bash", "-c", 'exec -a "python3 scan_intake.py" sleep 30'])
        try:
            time.sleep(0.5)
            result = self.run_guard("test_stage", "echo", "hello")
        finally:
            sleeper.terminate()
            sleeper.wait(timeout=5)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Refusing to start another stage", result.stdout)

    def test_T7_refuses_when_live_lock_exists(self):
        lockdir = self.project / "data" / "locks"
        lockdir.mkdir(parents=True)
        (lockdir / "current_stage.lock").write_text(
            f"stage=other_stage\npid={os.getpid()}\n", encoding="utf-8")
        result = self.run_guard("test_stage", "echo", "hello")
        self.assertEqual(result.returncode, 1)
        self.assertIn("appears locked/running", result.stdout)


class DetectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmp.name)
        self.root, self.dropbox, self.config = self._build_project(
            with_gone=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _build_project(self, with_gone, subdir="setup"):
        dropbox_files = {
            "keep.txt": b"unchanged content\n",
            "skip.xyz": b"present but ineligible extension\n",
        }
        root, dropbox, config = make_detector_project(
            self.tmpdir / subdir, [])
        rows = []
        for name, data in dropbox_files.items():
            p = dropbox / name
            p.write_bytes(data)
            rows.append({
                "path": str(p), "filename": name,
                "extension": p.suffix, "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "status": "skipped_extension" if name == "skip.xyz"
                          else "discovered",
            })
        if with_gone:
            rows.append({
                "path": str(dropbox / "gone.txt"), "filename": "gone.txt",
                "extension": ".txt", "size_bytes": 123,
                "sha256": "deadbeef", "status": "discovered",
            })
        db = sqlite3.connect(config["paths"]["continuity_db"])
        for r in rows:
            db.execute(
                "INSERT INTO source_files VALUES (?,?,?,?,?,?,?,?,?)",
                (r["path"], r["filename"], r["extension"], r["size_bytes"],
                 r["sha256"], "2026-05-21T00:00:00+00:00", None,
                 r["status"], ""))
        db.commit()
        db.close()
        return root, dropbox, config

    def _patched_original(self):
        """Copy the original detector with ONLY the ROOT line repointed
        at the temp project; assert the diff is exactly that one line."""
        orig_text = ORIGINAL_DETECTOR.read_text(encoding="utf-8")
        patched_text = orig_text.replace(
            'ROOT = Path("/root/rsos_apex_builder")',
            f'ROOT = Path("{self.root}")', 1)
        self.assertNotEqual(orig_text, patched_text)
        diff = list(difflib.unified_diff(
            orig_text.splitlines(), patched_text.splitlines(), lineterm=""))
        changed = [l for l in diff if l.startswith(("+", "-"))
                   and not l.startswith(("+++", "---"))]
        self.assertEqual(len(changed), 2, f"expected exactly one line changed, got: {changed}")
        dest = self.tmpdir / "detector_orig.py"
        dest.write_text(patched_text, encoding="utf-8")
        return dest

    @NEEDS_ORIGINAL
    def test_T8_original_reports_skipped_as_deleted(self):
        """C-709 reproduced: the original detector calls a present
        skipped-extension file 'deleted'."""
        module = load_detector_module(
            "detector_orig", self._patched_original(), self.root)
        old = module.existing_sources()
        new = module.current_sources()
        diff = module.detect_changes(old, new)
        deleted = [r["path"] for r in diff["deleted"]]
        self.assertIn(str(self.dropbox / "skip.xyz"), deleted)
        self.assertIn(str(self.dropbox / "gone.txt"), deleted)

    def test_T9_fixed_reports_only_real_deletions(self):
        """C-709 fixed: only the file actually gone from disk is deleted;
        the skipped file is reported separately as skipped."""
        module = load_detector_module(
            "detector_fixed", FIXED_DETECTOR, self.root)
        old = module.existing_sources()
        new = module.current_sources()
        diff = module.detect_changes(old, new)
        deleted = [r["path"] for r in diff["deleted"]]
        skipped = [r["path"] for r in diff["skipped"]]
        self.assertEqual(deleted, [str(self.dropbox / "gone.txt")])
        self.assertEqual(skipped, [str(self.dropbox / "skip.xyz")])
        payload = {"added_count": 0, "changed_count": 0,
                   "deleted_count": len(diff["deleted"])}
        self.assertEqual(
            module.recommendation(payload)["action"], "FULL_STAGE_1_REQUIRED",
            "a real deletion still requires a full stage 1")

    def test_T10_skipped_only_is_fast_refresh(self):
        """End-to-end main() run: when the only differences are skipped
        files, the detector recommends FAST_REFRESH_ONLY."""
        root, dropbox, config = self._build_project(with_gone=False, subdir="e2e")
        module = load_detector_module(
            "detector_fixed_e2e", FIXED_DETECTOR, root)
        module.main()
        report = json.loads(
            (root / "outputs" / "manifests" / "source_change_report.json")
            .read_text(encoding="utf-8"))
        self.assertEqual(report["deleted_count"], 0)
        self.assertEqual(report["skipped_count"], 1)
        self.assertEqual(report["skipped"][0]["path"], str(dropbox / "skip.xyz"))
        self.assertEqual(report["recommendation"]["action"], "FAST_REFRESH_ONLY")


if __name__ == "__main__":
    unittest.main(verbosity=2)
