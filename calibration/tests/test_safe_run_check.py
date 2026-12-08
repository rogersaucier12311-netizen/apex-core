"""Tests for the safe_run_check branch in checker.judge_health.

Run from the apex-core repo root::

    python3 -m unittest calibration.tests.test_safe_run_check -v

Payload shape under test is one safe_run_log.py record
(safe-run/engines/intake/safe_run_log.py), recorded as one evidence
item via store.record_evidence(source_id="safe_run_check",
kind=<event>):

    common:   "event", "stage", "report_id", "reason_code",
              "reason", "created_at", "detail"
    stage:    "stage_status" ("success" | "fail"), "duration_s"
    detector: "added_count", "changed_count", "deleted_count",
              "skipped_count", "unchanged_count" (ints),
              "recommendation" ("FAST_REFRESH_ONLY" |
              "FULL_STAGE_1_REQUIRED")

Discipline (same as the other branches): missing fields mean the
item cannot be judged (unknown), never a fail. The safe-run source
is monitoring-only (registry may_change: ["gates"]) — its verdicts
inform gates via REVIEW, never an auto-applied parameter change —
and the safe-run loop is NOT calibrated by these tests.

All tests use a fresh temporary database; nothing touches the real
state.
"""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

APEX_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(APEX_DIR))

from calibration import checker as checker_mod  # noqa: E402
from calibration import store as store_mod  # noqa: E402


def _base(event, stage="stage_4", report_id="rep_0123456789abcdef"):
    """Minimal valid record for ``event``."""
    return {"event": event, "stage": stage, "report_id": report_id,
            "reason_code": None, "reason": "",
            "created_at": "2026-12-08T00:00:00+00:00", "detail": ""}


def _detector(added=0, changed=0, deleted=0, skipped=0, unchanged=10,
              recommendation="FAST_REFRESH_ONLY", **extra):
    payload = _base("detector_report", stage="source_change_detector")
    payload.update({"added_count": added, "changed_count": changed,
                    "deleted_count": deleted, "skipped_count": skipped,
                    "unchanged_count": unchanged,
                    "recommendation": recommendation})
    payload.update(extra)
    return payload


def _judge(payload):
    return checker_mod.judge_health("safe_run_check", "health", payload)


class SafeRunTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "test.db")
        store_mod.initialize(self.db)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _check_one(self, payload, kind="detector_report"):
        store_mod.record_evidence(
            self.db, "safe_run_check", "detector_report",
            payload.get("report_id", "rep_x"), kind, payload,
            actor_id="tester")
        summary = checker_mod.check_new(self.db)
        self.assertEqual(summary["evidence_checked"], 1)
        rows = store_mod.list_evidence(self.db, status="checked")
        disq = store_mod.list_evidence(self.db, status="disqualified")
        return summary, rows, disq


class TestSafeRunPass(SafeRunTestBase):
    def test_explained_refusal_lock_held_passes(self):
        payload = _base("guard_refusal")
        payload.update({"reason_code": "lock_held",
                        "reason": "lock held by an active run"})
        verdict, reason = _judge(payload)
        self.assertEqual(verdict, "pass")
        self.assertIn("lock_held", reason)

    def test_explained_refusal_active_process_passes(self):
        payload = _base("guard_refusal")
        payload.update({"reason_code": "active_process",
                        "reason": "stage process still running"})
        verdict, _ = _judge(payload)
        self.assertEqual(verdict, "pass")

    def test_explained_stale_lock_removal_passes(self):
        payload = _base("stale_lock_removed")
        payload.update({"reason_code": "stale_lock_removed",
                        "reason": "lock older than the stale limit"})
        verdict, _ = _judge(payload)
        self.assertEqual(verdict, "pass")

    def test_detector_fast_refresh_with_only_skipped_passes(self):
        # Golden T10 shape: skipped-only differences, fast refresh.
        verdict, _ = _judge(_detector(
            skipped=1, recommendation="FAST_REFRESH_ONLY"))
        self.assertEqual(verdict, "pass")

    def test_detector_full_stage_with_real_deletion_passes(self):
        # Golden T9 shape: a real deletion still needs a full stage 1.
        verdict, _ = _judge(_detector(
            deleted=1, skipped=1,
            recommendation="FULL_STAGE_1_REQUIRED"))
        self.assertEqual(verdict, "pass")

    def test_detector_full_stage_with_added_files_passes(self):
        verdict, _ = _judge(_detector(
            added=3, recommendation="FULL_STAGE_1_REQUIRED"))
        self.assertEqual(verdict, "pass")

    def test_detector_no_changes_fast_refresh_passes(self):
        verdict, _ = _judge(_detector(
            unchanged=42, recommendation="FAST_REFRESH_ONLY"))
        self.assertEqual(verdict, "pass")

    def test_stage_success_passes(self):
        payload = _base("guard_refusal", stage="stage_1")
        payload.pop("event")
        payload.update({"stage_status": "success", "duration_s": 12})
        verdict, _ = _judge(payload)
        self.assertEqual(verdict, "pass")


class TestSafeRunFail(SafeRunTestBase):
    def test_unexplained_refusal_fails(self):
        payload = _base("guard_refusal")
        payload.update({"reason_code": "mystery",
                        "reason": "refused for an unknown reason"})
        verdict, reason = _judge(payload)
        self.assertEqual(verdict, "fail")
        self.assertIn("unexplained", reason)

    def test_fast_refresh_with_changed_files_fails(self):
        verdict, reason = _judge(_detector(
            changed=2, recommendation="FAST_REFRESH_ONLY"))
        self.assertEqual(verdict, "fail")
        self.assertIn("fast refresh", reason)

    def test_fast_refresh_with_deletions_fails(self):
        verdict, reason = _judge(_detector(
            deleted=1, recommendation="FAST_REFRESH_ONLY"))
        self.assertEqual(verdict, "fail")
        self.assertIn("deleted", reason)

    def test_full_stage_with_no_changes_fails(self):
        verdict, reason = _judge(_detector(
            unchanged=10, recommendation="FULL_STAGE_1_REQUIRED"))
        self.assertEqual(verdict, "fail")
        self.assertIn("no changes", reason)

    def test_c709_skipped_only_demanding_full_stage_fails(self):
        # Golden C-709 shape: skipped-only run demanding a full
        # stage 1 is the misclassification recurring.
        verdict, reason = _judge(_detector(
            skipped=3, recommendation="FULL_STAGE_1_REQUIRED"))
        self.assertEqual(verdict, "fail")
        self.assertIn("C-709", reason)

    def test_deleted_spike_fails(self):
        verdict, reason = _judge(_detector(
            deleted=10, recommendation="FULL_STAGE_1_REQUIRED"))
        self.assertEqual(verdict, "fail")
        self.assertIn("deleted spike", reason)

    def test_stage_failure_fails(self):
        payload = _base("guard_refusal", stage="stage_2")
        payload.pop("event")
        payload.update({"stage_status": "fail", "duration_s": 3})
        verdict, reason = _judge(payload)
        self.assertEqual(verdict, "fail")
        self.assertIn("failed", reason)

    def test_lock_removed_for_unexpected_reason_fails(self):
        payload = _base("stale_lock_removed")
        payload.update({"reason_code": "lock_held",
                        "reason": "lock removed while held"})
        verdict, reason = _judge(payload)
        self.assertEqual(verdict, "fail")
        self.assertIn("unexpected reason", reason)


class TestSafeRunUnknown(SafeRunTestBase):
    def test_missing_stage_is_unknown_not_fail(self):
        payload = _detector()
        payload.pop("stage")
        verdict, _ = _judge(payload)
        self.assertEqual(verdict, "unknown")

    def test_missing_report_id_is_unknown_not_fail(self):
        payload = _detector()
        payload.pop("report_id")
        verdict, _ = _judge(payload)
        self.assertEqual(verdict, "unknown")

    def test_missing_stage_and_report_id_is_unknown(self):
        payload = {"event": "guard_refusal",
                   "reason_code": "lock_held"}
        verdict, _ = _judge(payload)
        self.assertEqual(verdict, "unknown")

    def test_detector_missing_one_count_field_is_unknown(self):
        payload = _detector(changed=1)
        payload.pop("deleted_count")
        verdict, reason = _judge(payload)
        self.assertEqual(verdict, "unknown")
        self.assertIn("deleted_count", reason)

    def test_detector_missing_recommendation_is_unknown(self):
        payload = _detector(changed=1)
        payload.pop("recommendation")
        verdict, reason = _judge(payload)
        self.assertEqual(verdict, "unknown")
        self.assertIn("recommendation", reason)

    def test_detector_unrecognised_recommendation_is_unknown(self):
        verdict, _ = _judge(_detector(
            recommendation="PROCEED"))
        self.assertEqual(verdict, "unknown")

    def test_refusal_with_no_reason_code_is_unknown(self):
        # A refusal that records no reason at all cannot be judged:
        # missing content is unknown, never a fail.
        payload = _base("guard_refusal")
        verdict, reason = _judge(payload)
        self.assertEqual(verdict, "unknown")
        self.assertIn("no reason", reason)

    def test_stale_lock_with_no_reason_code_is_unknown(self):
        payload = _base("stale_lock_removed")
        verdict, _ = _judge(payload)
        self.assertEqual(verdict, "unknown")

    def test_non_integer_count_is_unknown(self):
        payload = _detector(changed=1)
        payload["changed_count"] = "1"
        verdict, _ = _judge(payload)
        self.assertEqual(verdict, "unknown")

    def test_empty_payload_is_unknown(self):
        verdict, _ = _judge({})
        self.assertEqual(verdict, "unknown")

    def test_unrecognised_event_with_no_fields_is_unknown(self):
        payload = _base("something_else")
        verdict, _ = _judge(payload)
        self.assertEqual(verdict, "unknown")


class TestSafeRunDisqualification(SafeRunTestBase):
    def _reason(self, payload):
        return checker_mod.disqualified_reason(
            "safe_run_check", {"created_at_ms": 0}, payload)

    def test_missing_stage_disqualifies(self):
        payload = _detector()
        payload.pop("stage")
        reason = self._reason(payload)
        self.assertIsNotNone(reason)
        self.assertIn("stage", reason)

    def test_missing_report_id_disqualifies(self):
        payload = _detector()
        payload.pop("report_id")
        reason = self._reason(payload)
        self.assertIsNotNone(reason)
        self.assertIn("report id", reason)

    def test_detector_missing_count_fields_disqualifies(self):
        payload = _detector()
        payload.pop("added_count")
        payload.pop("unchanged_count")
        reason = self._reason(payload)
        self.assertIsNotNone(reason)
        self.assertIn("added_count", reason)
        self.assertIn("unchanged_count", reason)

    def test_valid_detector_is_not_disqualified(self):
        self.assertIsNone(self._reason(_detector(changed=1)))

    def test_valid_refusal_is_not_disqualified(self):
        payload = _base("guard_refusal")
        payload["reason_code"] = "lock_held"
        self.assertIsNone(self._reason(payload))

    def test_non_detector_missing_counts_is_not_disqualified(self):
        # Count fields are only required of detector reports.
        payload = _base("guard_refusal")
        payload["reason_code"] = "active_process"
        self.assertIsNone(self._reason(payload))

    def test_disqualified_item_excluded_by_check_new(self):
        payload = _detector()
        payload.pop("report_id")
        summary, rows, disq = self._check_one(payload)
        self.assertEqual(summary["disqualified"], 1)
        self.assertEqual(summary["evidence_checked"], 1)
        self.assertEqual(len(disq), 1)
        self.assertIn("report id", disq[0]["verdict_reason"])


class TestSafeRunCheckNew(SafeRunTestBase):
    def test_pass_fail_and_unknown_route_through_check_new(self):
        passing = _detector(skipped=1,
                            recommendation="FAST_REFRESH_ONLY")
        failing = _detector(skipped=3,
                            recommendation="FULL_STAGE_1_REQUIRED")
        # Unknown (not disqualified: its count fields are present,
        # but the recommendation cannot be judged).
        unknown = _detector(recommendation="PROCEED")
        for index, payload in enumerate((passing, failing, unknown)):
            store_mod.record_evidence(
                self.db, "safe_run_check", "detector_report",
                "rep_case_%d" % index, "detector_report", payload,
                actor_id="tester")
        summary = checker_mod.check_new(self.db)
        self.assertEqual(summary["evidence_checked"], 3)
        self.assertEqual(summary["pass"], 1)
        self.assertEqual(summary["fail"], 1)
        self.assertEqual(summary["unknown"], 1)
        # Idempotent: a second check changes nothing.
        summary2 = checker_mod.check_new(self.db)
        self.assertEqual(summary2["evidence_checked"], 0)

    def test_refusal_logged_by_guard_judges_pass(self):
        # A guard_refusal record in the safe_run_log.py shape.
        payload = _base("guard_refusal", stage="stage_4")
        payload.update({"reason_code": "lock_held",
                        "reason": "lock held by an active run",
                        "detail": "stage_4 refused"})
        summary, rows, _ = self._check_one(payload, kind="guard_refusal")
        self.assertEqual(summary["pass"], 1)
        self.assertEqual(rows[0]["verdict"], "pass")


class TestOtherBranchesUnchanged(unittest.TestCase):
    """Regression: every pre-existing judge_health / disqualified_reason
    branch behaves exactly as before the safe_run_check branch."""

    def test_extractor_check(self):
        verdict, _ = checker_mod.judge_health(
            "extractor_check", "health",
            {"atoms_valid": 96, "atoms_extracted": 100,
             "duplicate_rate": 0.0, "pdfs_real_content": 10,
             "pdfs_total": 10})
        self.assertEqual(verdict, "pass")
        verdict, _ = checker_mod.judge_health(
            "extractor_check", "health",
            {"atoms_valid": 50, "atoms_extracted": 100})
        self.assertEqual(verdict, "fail")
        verdict, _ = checker_mod.judge_health(
            "extractor_check", "health", {})
        self.assertEqual(verdict, "unknown")

    def test_db_health(self):
        verdict, _ = checker_mod.judge_health(
            "db_health", "health",
            {"integrity_ok": True, "readback_ok": True})
        self.assertEqual(verdict, "pass")
        verdict, _ = checker_mod.judge_health(
            "db_health", "health", {"integrity_ok": False})
        self.assertEqual(verdict, "fail")
        verdict, _ = checker_mod.judge_health(
            "db_health", "health", {})
        self.assertEqual(verdict, "unknown")

    def test_ledger_pattern(self):
        verdict, _ = checker_mod.judge_health(
            "ledger_pattern", "health", {"chain_valid": True})
        self.assertEqual(verdict, "pass")
        verdict, _ = checker_mod.judge_health(
            "ledger_pattern", "health", {"chain_valid": False})
        self.assertEqual(verdict, "fail")
        verdict, _ = checker_mod.judge_health(
            "ledger_pattern", "health", {})
        self.assertEqual(verdict, "unknown")

    def test_audit_finding(self):
        verdict, _ = checker_mod.judge_health(
            "audit_finding", "health",
            {"passed": True, "summary": "ok"})
        self.assertEqual(verdict, "pass")
        verdict, _ = checker_mod.judge_health(
            "audit_finding", "health",
            {"passed": False, "summary": "bad"})
        self.assertEqual(verdict, "fail")
        verdict, _ = checker_mod.judge_health(
            "audit_finding", "health", {})
        self.assertEqual(verdict, "unknown")

    def test_user_override(self):
        verdict, _ = checker_mod.judge_health(
            "user_override", "health", {})
        self.assertEqual(verdict, "correct")

    def test_benchmark(self):
        verdict, _ = checker_mod.judge_health(
            "benchmark", "health", {"correct": 5, "total": 5})
        self.assertEqual(verdict, "pass")
        verdict, _ = checker_mod.judge_health(
            "benchmark", "health", {"correct": 4, "total": 5})
        self.assertEqual(verdict, "fail")
        verdict, _ = checker_mod.judge_health(
            "benchmark", "health", {})
        self.assertEqual(verdict, "unknown")

    def test_unknown_source_still_unknown(self):
        verdict, reason = checker_mod.judge_health(
            "not_a_source", "health", {})
        self.assertEqual(verdict, "unknown")
        self.assertIn("no health rule", reason)

    def test_other_disqualifications_unchanged(self):
        row = {"created_at_ms": 0}
        self.assertEqual(
            checker_mod.disqualified_reason(
                "extractor_check", row, {}),
            "extractor run has no run id")
        self.assertIsNone(checker_mod.disqualified_reason(
            "extractor_check", row, {"run_id": "r1"}))
        self.assertEqual(
            checker_mod.disqualified_reason(
                "db_health", row, {}),
            "db_health check names no database state")
        self.assertEqual(
            checker_mod.disqualified_reason(
                "benchmark", row, {}),
            "benchmark provenance unknown")
        self.assertIsNone(checker_mod.disqualified_reason(
            "ledger_pattern", row, {"chain_valid": True}))
        self.assertEqual(
            checker_mod.disqualified_reason(
                "ledger_pattern", row, {"chain_valid": False}),
            "ledger chain failed verification over the window")


if __name__ == "__main__":
    unittest.main()
