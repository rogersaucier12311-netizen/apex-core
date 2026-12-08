"""Tests: review workspace layout + entry (review/workspace.py)."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from review.clearance import ClearanceRegistry  # noqa: E402
from review.workspace import (ReviewWorkspace, WorkspaceError,  # noqa: E402
                              create_layout)


class TestLayout(unittest.TestCase):
    def test_layout_creates_all_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = create_layout(os.path.join(tmp, "review-root"))
            for key in ("cases", "hw_cases", "findings", "sub",
                        "registry", "sandboxes"):
                self.assertTrue(paths[key].is_dir(), key)
            # Idempotent: a second call leaves everything in place.
            create_layout(os.path.join(tmp, "review-root"))
            self.assertTrue(paths["hw_cases"].is_dir())


class TestEntry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "ws")
        self.reg = ClearanceRegistry(
            os.path.join(self.tmp.name, "clearances.db"))
        self.ws = ReviewWorkspace(self.root, clearance_registry=self.reg)

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_deny_no_registry_clearance(self):
        self.assertFalse(self.ws.enter("rev-a", "review"))
        self.assertFalse(self.ws.enter("rev-a", "hw"))

    def test_review_area_needs_review_enter(self):
        self.reg.grant("rev-a", "review.enter", granted_by="owner")
        self.assertTrue(self.ws.enter("rev-a", "review"))
        self.assertFalse(self.ws.enter("rev-a", "hw"))

    def test_hw_area_needs_enter_plus_hw(self):
        self.reg.grant("rev-a", "review.enter", granted_by="owner")
        self.reg.grant("rev-a", "review.hw", granted_by="owner")
        self.assertTrue(self.ws.enter("rev-a", "hw"))
        self.assertTrue(self.ws.enter("rev-a", "review"))

    def test_sub_area_needs_restricted(self):
        self.reg.grant("rev-a", "review.enter", granted_by="owner")
        self.reg.grant("rev-a", "review.hw", granted_by="owner")
        self.assertFalse(self.ws.enter("rev-a", "sub"))
        self.reg.grant("rev-a", "review.restricted", granted_by="owner",
                       justification="sensitive case")
        self.assertTrue(self.ws.enter("rev-a", "sub"))

    def test_unknown_area_denies(self):
        self.assertFalse(self.ws.enter("rev-a", "lab"))

    def test_require_entry_raises_on_denial(self):
        with self.assertRaises(WorkspaceError):
            self.ws.require_entry("rev-a", "hw")

    def test_no_clearance_registry_attached_denies(self):
        ws = ReviewWorkspace(os.path.join(self.tmp.name, "ws2"))
        self.assertFalse(ws.enter("rev-a", "review"))


class TestCases(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = ReviewWorkspace(os.path.join(self.tmp.name, "ws"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_hw_case_dir_under_hw(self):
        case = self.ws.case_dir("hwc-case0000000001", hardware=True)
        self.assertIn("hw", case.parts)
        self.assertTrue((case / "snapshot").is_dir())
        self.assertTrue((case / "report").is_dir())

    def test_non_hw_case_dir_under_cases(self):
        case = self.ws.case_dir("hwc-case0000000002", hardware=False)
        self.assertIn("cases", case.parts)
        self.assertNotIn("hw", case.parts)

    def test_snapshot_is_read_only_and_round_trips(self):
        proposal = {"proposal_id": "hwc-snap0000000001",
                    "status": "proposed", "change": "x"}
        snap = self.ws.store_snapshot("hwc-snap0000000001", proposal,
                                      hardware=True)
        self.assertTrue(snap.exists())
        import json
        with open(snap, "r", encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["proposal_id"],
                             "hwc-snap0000000001")
        # Read-only: mode bits have no write bit for anyone.
        self.assertEqual(oct(snap.stat().st_mode & 0o777), "0o444")

    def test_findings_path(self):
        path = self.ws.findings_path("hwc-find0000000001")
        self.assertEqual(path.name, "hwc-find0000000001.json")


if __name__ == "__main__":
    unittest.main()
