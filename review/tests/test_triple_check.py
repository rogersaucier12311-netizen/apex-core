"""Tests: triple-check orchestration (review/triple_check.py)."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from review.triple_check import TripleCheck, TripleCheckError  # noqa: E402

GOOD = {
    "change": "Replace the Lenovo failing HDD with an SSD",
    "target_host": "lenovo-aio",
    "rationale": "HDD SMART errors; boot times over 4 minutes",
    "expected_benefit": "Faster boot, no data-loss risk from the drive",
    "risk": "Cloning may fail mid-copy; the replacement SSD could be DOA",
    "rollback": "Swap the old HDD back in and restore from the clone image",
    "research_refs": ["hardware/audit.py profile for lenovo-aio"],
    "submitted_by": "WF2-03",
}


class TestTripleCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.flow = TripleCheck(os.path.join(self.tmp.name, "review-root"))
        for reviewer in ("rev-a", "rev-b"):
            self.flow.clearance.grant(reviewer, "review.enter",
                                      granted_by="owner")
            self.flow.clearance.grant(reviewer, "review.hw",
                                      granted_by="owner")

    def tearDown(self):
        self.tmp.cleanup()

    def _submit(self, **overrides):
        data = dict(GOOD)
        data.update(overrides)
        return self.flow.submit(data)

    def _start(self, proposal_id, reviewers=("rev-a", "rev-b")):
        return self.flow.start_review(proposal_id, list(reviewers),
                                      coordinator="pax")

    def test_full_flow_approves(self):
        proposal = self._submit()
        pid = proposal["proposal_id"]
        self._start(pid)
        v_a = self.flow.record_verdict(
            pid, "rev-a",
            sandbox_command=[sys.executable, "-c", "print('verify ok')"])
        self.assertTrue(v_a["all_passed"])
        self.assertEqual(v_a["sandbox_result"], "pass")
        self.assertIsNotNone(v_a["sandbox_run_id"])
        v_b = self.flow.record_verdict(pid, "rev-b")
        self.assertTrue(v_b["all_passed"])
        approval = self.flow.finalize(pid, actor="roger",
                                      rationale="Risk and rollback sound.")
        self.assertEqual(approval["proposal_id"], pid)
        self.assertEqual(self.flow.proposals.get(pid)["status"], "approved")
        # Issued finding exists.
        finding = json.load(open(
            self.flow.workspace.findings_path(pid), encoding="utf-8"))
        self.assertEqual(finding["verdict"], "approved")
        # Sandbox run log has the reviewer's run.
        runs = self.flow.sandbox.read_log()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["kind"], "review_verify")

    def test_snapshot_created_read_only_at_start(self):
        proposal = self._submit()
        pid = proposal["proposal_id"]
        self._start(pid)
        snap = (self.flow.workspace.case_dir(pid, hardware=True)
                / "snapshot" / "proposal.json")
        self.assertTrue(snap.exists())
        self.assertEqual(oct(snap.stat().st_mode & 0o777), "0o444")
        with open(snap, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["proposal_id"], pid)

    def test_proposer_cannot_review_own_proposal(self):
        proposal = self._submit()
        with self.assertRaises(TripleCheckError):
            self._start(proposal["proposal_id"],
                        reviewers=("WF2-03", "rev-b"))

    def test_reviewers_must_be_distinct(self):
        proposal = self._submit()
        with self.assertRaises(TripleCheckError):
            self._start(proposal["proposal_id"],
                        reviewers=("rev-a", "rev-a"))

    def test_reviewer_without_hw_clearance_refused(self):
        self.flow.clearance.grant("rev-c", "review.enter",
                                  granted_by="owner")
        proposal = self._submit()
        with self.assertRaises(TripleCheckError):
            self._start(proposal["proposal_id"],
                        reviewers=("rev-a", "rev-c"))

    def test_unassigned_reviewer_cannot_record_verdict(self):
        proposal = self._submit()
        pid = proposal["proposal_id"]
        self._start(pid)
        self.flow.clearance.grant("rev-c", "review.enter",
                                  granted_by="owner")
        self.flow.clearance.grant("rev-c", "review.hw",
                                  granted_by="owner")
        with self.assertRaises(TripleCheckError):
            self.flow.record_verdict(pid, "rev-c")

    def test_finalize_blocked_until_both_verdicts(self):
        proposal = self._submit()
        pid = proposal["proposal_id"]
        self._start(pid)
        self.flow.record_verdict(pid, "rev-a")
        with self.assertRaises(TripleCheckError):
            self.flow.finalize(pid, actor="roger", rationale="ok")
        self.assertEqual(self.flow.proposals.get(pid)["status"],
                         "under_review")

    def test_finalize_blocked_on_failed_check(self):
        proposal = self._submit(risk="none")
        pid = proposal["proposal_id"]
        self._start(pid)
        self.flow.record_verdict(pid, "rev-a")
        self.flow.record_verdict(pid, "rev-b")
        with self.assertRaises(TripleCheckError):
            self.flow.finalize(pid, actor="roger", rationale="ok")
        self.assertEqual(self.flow.proposals.get(pid)["status"],
                         "under_review")

    def test_finalize_blocked_on_failed_sandbox_run(self):
        proposal = self._submit()
        pid = proposal["proposal_id"]
        self._start(pid)
        self.flow.record_verdict(
            pid, "rev-a",
            sandbox_command=[sys.executable, "-c",
                             "import sys; sys.exit(1)"])
        self.flow.record_verdict(pid, "rev-b")
        with self.assertRaises(TripleCheckError):
            self.flow.finalize(pid, actor="roger", rationale="ok")

    def test_reject_with_written_reason(self):
        proposal = self._submit()
        pid = proposal["proposal_id"]
        self._start(pid)
        self.flow.record_verdict(pid, "rev-a")
        updated = self.flow.reject(pid, by="rev-a",
                                   reason="Rollback is not credible.")
        self.assertEqual(updated["status"], "rejected")
        finding = json.load(open(
            self.flow.workspace.findings_path(pid), encoding="utf-8"))
        self.assertEqual(finding["verdict"], "rejected")
        self.assertIn("Rollback", finding["reason"])

    def test_reject_needs_reason(self):
        proposal = self._submit()
        pid = proposal["proposal_id"]
        self._start(pid)
        with self.assertRaises(TripleCheckError):
            self.flow.reject(pid, by="rev-a", reason="  ")

    def test_cannot_start_review_twice(self):
        proposal = self._submit()
        pid = proposal["proposal_id"]
        self._start(pid)
        with self.assertRaises(TripleCheckError):
            self._start(pid)

    def test_status_reports_proposal_review_approvals(self):
        proposal = self._submit()
        pid = proposal["proposal_id"]
        status = self.flow.status(pid)
        self.assertEqual(status["proposal"]["status"], "proposed")
        self.assertIsNone(status["review"])
        self.assertEqual(status["approvals"], [])
        self._start(pid)
        status = self.flow.status(pid)
        self.assertIsNotNone(status["review"])
        self.assertEqual(status["review"]["reviewers"], ["rev-a", "rev-b"])

    def test_unknown_proposal_status_refused(self):
        with self.assertRaises(TripleCheckError):
            self.flow.status("hwc-nope00000000001")


if __name__ == "__main__":
    unittest.main()
