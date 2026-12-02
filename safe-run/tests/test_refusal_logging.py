#!/usr/bin/env python3
"""Tests for safe-run refusal logging (calibration safe_run_check gap).

What these tests prove:

  R1  the guard logs a lock-held refusal (event=guard_refusal,
      reason_code=lock_held) with stage name + report id, and still
      refuses with exit 1 and the same message as before
  R2  the guard logs an active-process refusal (reason_code=
      active_process) with the detected processes in the detail, and
      still refuses with exit 1
  R3  a stale lock is removed, the run proceeds (exit 0), and the
      removal is logged as stale_lock_removed — not as a refusal
  R4  a successful stage writes no refusal lines (logging adds
      records only for refusals/removals/reports, never for runs)
  R5  every log line is valid JSON carrying the fields the
      calibrator's safe_run_check source requires (stage, report_id,
      created_at), and summarize_events() counts refusals by reason
      and by stage
  R6  the detector appends one detector_report line per run carrying
      all count fields + the recommendation, and summarize_events()
      counts it
  R7  the log reader skips (and counts) malformed lines instead of
      dying, and is_valid_record() rejects a record with no report id
      and a detector report missing its count fields

Guard behaviour itself is unchanged: refusal conditions, exit codes
and stdout are exactly the ones test_safe_run.py proves (T5–T7).
Logging is best-effort — a logging failure never changes a refusal
into a run or vice versa.

Stdlib only. Run from the safe-run/ directory:
    python3 -m unittest discover -s tests -v
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAFE_RUN = HERE.parent
FIXED_GUARD = SAFE_RUN / "bin" / "rsos_safe_run.sh"
FIXED_DETECTOR = SAFE_RUN / "engines" / "intake" / "source_change_detector.py"
LOG_MODULE = SAFE_RUN / "engines" / "intake" / "safe_run_log.py"

# Reuse the detector-project fixture builder from test_safe_run.
sys.path.insert(0, str(HERE))
from test_safe_run import make_detector_project  # noqa: E402


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_detector_module(name, path, env_root):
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


class GuardLoggingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = Path(self.tmp.name) / "rsos_apex_builder"
        self.project.mkdir(parents=True)
        self.env = dict(os.environ, RSOS_PROJECT=str(self.project))
        self.log_path = (self.project / "outputs" / "manifests"
                         / "safe_run_events.jsonl")
        self.log_mod = load_module("safe_run_log", LOG_MODULE)

    def tearDown(self):
        self.tmp.cleanup()

    def run_guard(self, *args):
        return subprocess.run(
            ["bash", str(FIXED_GUARD), *args],
            capture_output=True, text=True, timeout=60, env=self.env)

    def read_log(self):
        if not self.log_path.exists():
            return []
        return [json.loads(l) for l in
                self.log_path.read_text(encoding="utf-8").splitlines()
                if l.strip()]

    def test_R1_lock_held_refusal_is_logged(self):
        lockdir = self.project / "data" / "locks"
        lockdir.mkdir(parents=True)
        (lockdir / "current_stage.lock").write_text(
            "stage=other_stage\npid=%d\n" % os.getpid(),
            encoding="utf-8")
        result = self.run_guard("test_stage", "echo", "hello")
        self.assertEqual(result.returncode, 1)
        self.assertIn("appears locked/running", result.stdout)
        records = self.read_log()
        self.assertEqual(len(records), 1)
        rec = records[0]
        self.assertEqual(rec["event"], "guard_refusal")
        self.assertEqual(rec["reason_code"], "lock_held")
        self.assertEqual(rec["stage"], "test_stage")
        self.assertTrue(rec["report_id"].startswith("rep_"))
        self.assertIn("created_at", rec)
        self.assertIn("other_stage", rec["detail"])

    def test_R2_active_process_refusal_is_logged(self):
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
        records = self.read_log()
        self.assertEqual(len(records), 1)
        rec = records[0]
        self.assertEqual(rec["event"], "guard_refusal")
        self.assertEqual(rec["reason_code"], "active_process")
        self.assertEqual(rec["stage"], "test_stage")
        self.assertTrue(rec["report_id"].startswith("rep_"))
        self.assertIn("scan_intake", rec["detail"])

    def test_R3_stale_lock_removal_is_logged_not_a_refusal(self):
        lockdir = self.project / "data" / "locks"
        lockdir.mkdir(parents=True)
        (lockdir / "current_stage.lock").write_text(
            "stage=other_stage\npid=99999999\n", encoding="utf-8")
        result = self.run_guard("test_stage", "echo", "hello")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("SAFE RUN COMPLETE", result.stdout)
        records = self.read_log()
        self.assertEqual(len(records), 1)
        rec = records[0]
        self.assertEqual(rec["event"], "stale_lock_removed")
        self.assertEqual(rec["reason_code"], "stale_lock_removed")
        self.assertEqual(rec["stage"], "test_stage")
        self.assertTrue(rec["report_id"].startswith("rep_"))
        summary = self.log_mod.summarize_events(self.log_path)
        self.assertEqual(summary["refusals"], 0)
        self.assertEqual(summary["stale_lock_removals"], 1)

    def test_R4_successful_stage_writes_no_refusal(self):
        result = self.run_guard("test_stage", "echo", "hello")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        records = self.read_log()
        self.assertEqual(records, [])
        history = (self.project / "outputs" / "manifests"
                   / "stage_run_history.jsonl")
        self.assertTrue(history.exists(),
                        "stage history is still written on success")

    def test_R5_log_shape_and_summary_counts(self):
        # Two refusals (one per reason) + one stale removal, built by
        # running the guard three times.
        lockdir = self.project / "data" / "locks"
        lockdir.mkdir(parents=True)
        (lockdir / "current_stage.lock").write_text(
            "stage=other_stage\npid=%d\n" % os.getpid(),
            encoding="utf-8")
        self.assertEqual(
            self.run_guard("stage_a", "echo", "hi").returncode, 1)
        (lockdir / "current_stage.lock").write_text(
            "stage=other_stage\npid=99999999\n", encoding="utf-8")
        self.assertEqual(
            self.run_guard("stage_b", "echo", "hi").returncode, 0)
        sleeper = subprocess.Popen(
            ["bash", "-c", 'exec -a "python3 scan_intake.py" sleep 30'])
        try:
            time.sleep(0.5)
            self.assertEqual(
                self.run_guard("stage_a", "echo", "hi").returncode, 1)
        finally:
            sleeper.terminate()
            sleeper.wait(timeout=5)
        records, malformed = self.log_mod.read_events(self.log_path)
        self.assertEqual(malformed, 0)
        self.assertEqual(len(records), 3)
        for rec in records:
            self.assertTrue(self.log_mod.is_valid_record(rec), rec)
        summary = self.log_mod.summarize_events(self.log_path)
        self.assertEqual(summary["refusals"], 2)
        self.assertEqual(summary["refusals_by_reason"],
                         {"lock_held": 1, "active_process": 1})
        self.assertEqual(summary["refusals_by_stage"],
                         {"stage_a": 2})
        self.assertEqual(summary["stale_lock_removals"], 1)
        self.assertEqual(summary["detector_reports"], 0)


class DetectorLoggingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmp.name)
        self.root, self.dropbox, self.config = make_detector_project(
            self.tmpdir / "log", [])
        self.log_path = (self.root / "outputs" / "manifests"
                         / "safe_run_events.jsonl")
        self.log_mod = load_module("safe_run_log", LOG_MODULE)

    def tearDown(self):
        self.tmp.cleanup()

    def test_R6_detector_report_is_logged_with_counts(self):
        module = load_detector_module(
            "detector_logged", FIXED_DETECTOR, self.root)
        module.main()
        records, malformed = self.log_mod.read_events(self.log_path)
        self.assertEqual(malformed, 0)
        self.assertEqual(len(records), 1)
        rec = records[0]
        self.assertEqual(rec["event"], "detector_report")
        self.assertEqual(rec["stage"], "source_change_detector")
        self.assertTrue(rec["report_id"].startswith("rep_"))
        for field in ("added_count", "changed_count", "deleted_count",
                      "skipped_count", "unchanged_count"):
            self.assertIn(field, rec, "detector report lacks %s" % field)
        self.assertIn(rec["recommendation"],
                      ("FAST_REFRESH_ONLY", "FULL_STAGE_1_REQUIRED"))
        self.assertTrue(self.log_mod.is_valid_record(rec))
        summary = self.log_mod.summarize_events(self.log_path)
        self.assertEqual(summary["detector_reports"], 1)
        self.assertEqual(summary["refusals"], 0)

    def test_R7_reader_skips_malformed_lines(self):
        self.log_path.parent.mkdir(parents=True)
        self.log_path.write_text(
            '{"event": "guard_refusal", "stage": "s1", '
            '"created_at": "2026-12-02T00:00:00+00:00", '
            '"report_id": "rep_x", "reason_code": "lock_held", '
            '"reason": "r", "detail": ""}\n'
            'not json at all\n'
            '\n'
            '{"event": "guard_refusal", "stage": "s1", '
            '"created_at": "2026-12-02T00:00:00+00:00", '
            '"report_id": "rep_y", "reason_code": "active_process", '
            '"reason": "r", "detail": ""}\n',
            encoding="utf-8")
        records, malformed = self.log_mod.read_events(self.log_path)
        self.assertEqual(malformed, 1)
        self.assertEqual(len(records), 2)
        summary = self.log_mod.summarize_events(self.log_path)
        self.assertEqual(summary["refusals"], 2)
        self.assertEqual(summary["malformed_lines"], 1)
        # Validation: missing report id, and a detector report missing
        # its count fields, are both invalid (registry disqualify_if).
        self.assertFalse(self.log_mod.is_valid_record(
            {"event": "guard_refusal", "stage": "s1",
             "created_at": "2026-12-02T00:00:00+00:00"}))
        self.assertFalse(self.log_mod.is_valid_record(
            {"event": "detector_report", "stage": "source_change_detector",
             "created_at": "2026-12-02T00:00:00+00:00",
             "report_id": "rep_z", "added_count": 0}))
        with self.assertRaises(ValueError):
            self.log_mod.new_record("bogus_kind", "s1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
