"""Tests: review checks + approval records
(review/checks.py, review/approval.py)."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from review import checks  # noqa: E402
from review.approval import ApprovalError, ApprovalStore, plan_digest  # noqa: E402

GOOD = {
    "proposal_id": "hwc-checks00000001",
    "change": "Replace the Lenovo failing HDD with an SSD",
    "target_host": "lenovo-aio",
    "rationale": "HDD SMART errors; boot times over 4 minutes",
    "expected_benefit": "Faster boot, no data-loss risk from the drive",
    "risk": "Cloning may fail mid-copy; the replacement SSD could be DOA",
    "rollback": "Swap the old HDD back in and restore from the clone image",
    "research_refs": ["hardware/audit.py profile for lenovo-aio"],
    "status": "under_review",
    "submitted_by": "WF2-03",
    "submitted_at": "2026-12-08T18:00:00Z",
}


def good(**overrides):
    data = dict(GOOD)
    data.update(overrides)
    return data


class TestChecks(unittest.TestCase):
    def test_all_checks_pass_on_good_proposal(self):
        results = checks.run_all_checks(good())
        self.assertEqual(len(results), 5)
        self.assertTrue(checks.all_passed(results))

    def test_schema_fails_on_missing_field(self):
        data = good()
        del data["risk"]
        result = checks.check_schema(data)
        self.assertEqual(result["result"], "fail")
        self.assertIn("risk", result["evidence"])

    def test_target_known_fails_on_placeholder(self):
        for target in ("TBD", "unknown", "n/a"):
            result = checks.check_target_known(good(target_host=target))
            self.assertEqual(result["result"], "fail", target)

    def test_risk_stated_fails_on_dismissal(self):
        result = checks.check_risk_stated(good(risk="none"))
        self.assertEqual(result["result"], "fail")
        result = checks.check_risk_stated(good(risk="short"))
        self.assertEqual(result["result"], "fail")

    def test_rollback_fails_without_undo_action(self):
        result = checks.check_rollback_present(
            good(rollback="We will figure it out later somehow"))
        self.assertEqual(result["result"], "fail")

    def test_refs_fails_on_empty(self):
        result = checks.check_refs_present(good(research_refs=[]))
        self.assertEqual(result["result"], "fail")

    def test_all_passed_false_when_any_fail(self):
        results = checks.run_all_checks(good(risk="none"))
        self.assertFalse(checks.all_passed(results))
        self.assertEqual(
            [r["name"] for r in results if r["result"] == "fail"],
            ["risk_stated"])


class TestApproval(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ApprovalStore(
            os.path.join(self.tmp.name, "approvals.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def _passing_checks(self):
        return checks.run_all_checks(good())

    def test_approval_recorded_with_digest(self):
        record = self.store.record(good(), ["rev-a", "rev-b"],
                                   self._passing_checks(), actor="roger",
                                   rationale="Rollback is sound.")
        self.assertEqual(record["decision"], "approved")
        self.assertEqual(record["proposal_id"], "hwc-checks00000001")
        self.assertEqual(record["reviewers"], ["rev-a", "rev-b"])
        self.assertEqual(record["actor"], "roger")
        self.assertEqual(
            record["plan_digest"],
            plan_digest("hwc-checks00000001", ["rev-a", "rev-b"],
                        self._passing_checks()))
        self.assertTrue(record["approval_id"].startswith("appr-"))

    def test_digest_changes_when_plan_changes(self):
        d1 = plan_digest("hwc-1", ["rev-a", "rev-b"],
                         self._passing_checks())
        d2 = plan_digest("hwc-1", ["rev-a", "rev-c"],
                         self._passing_checks())
        d3 = plan_digest("hwc-1", ["rev-a", "rev-b"],
                         [{"name": "schema", "result": "fail",
                           "evidence": "x"}])
        self.assertNotEqual(d1, d2)
        self.assertNotEqual(d1, d3)

    def test_approval_blocked_on_failed_check(self):
        """A proposal with a failed check cannot be approved."""
        failed = checks.run_all_checks(good(risk="none"))
        self.assertFalse(checks.all_passed(failed))
        with self.assertRaises(ApprovalError):
            self.store.record(good(), ["rev-a", "rev-b"], failed,
                              actor="roger", rationale="Approve anyway.")
        self.assertEqual(self.store.list_all(), [])

    def test_approval_needs_exactly_two_reviewers(self):
        with self.assertRaises(ApprovalError):
            self.store.record(good(), ["rev-a"], self._passing_checks(),
                              actor="roger", rationale="x")
        with self.assertRaises(ApprovalError):
            self.store.record(good(), ["rev-a", "rev-b", "rev-c"],
                              self._passing_checks(), actor="roger",
                              rationale="x")

    def test_approval_needs_distinct_reviewers(self):
        with self.assertRaises(ApprovalError):
            self.store.record(good(), ["rev-a", "rev-a"],
                              self._passing_checks(), actor="roger",
                              rationale="x")

    def test_proposer_cannot_be_reviewer(self):
        with self.assertRaises(ApprovalError):
            self.store.record(good(), ["WF2-03", "rev-b"],
                              self._passing_checks(), actor="roger",
                              rationale="x")

    def test_actor_cannot_be_reviewer(self):
        with self.assertRaises(ApprovalError):
            self.store.record(good(), ["rev-a", "rev-b"],
                              self._passing_checks(), actor="rev-a",
                              rationale="x")

    def test_approval_needs_actor_and_rationale(self):
        with self.assertRaises(ApprovalError):
            self.store.record(good(), ["rev-a", "rev-b"],
                              self._passing_checks(), actor="  ",
                              rationale="x")
        with self.assertRaises(ApprovalError):
            self.store.record(good(), ["rev-a", "rev-b"],
                              self._passing_checks(), actor="roger",
                              rationale="")

    def test_only_under_review_can_be_approved(self):
        with self.assertRaises(ApprovalError):
            self.store.record(good(status="proposed"), ["rev-a", "rev-b"],
                              self._passing_checks(), actor="roger",
                              rationale="x")

    def test_records_persist_and_list(self):
        self.store.record(good(), ["rev-a", "rev-b"],
                          self._passing_checks(), actor="roger",
                          rationale="ok")
        reloaded = ApprovalStore(os.path.join(self.tmp.name,
                                              "approvals.json"))
        self.assertEqual(len(reloaded.list_for("hwc-checks00000001")), 1)
        self.assertEqual(len(reloaded.list_for("hwc-other")), 0)


if __name__ == "__main__":
    unittest.main()
