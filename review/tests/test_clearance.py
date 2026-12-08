"""Tests: clearance default-deny (review/clearance.py)."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from review.clearance import ClearanceError, ClearanceRegistry  # noqa: E402


class TestClearance(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.reg = ClearanceRegistry(
            os.path.join(self.tmp.name, "clearances.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_deny_no_row(self):
        """No clearance row = no access."""
        self.assertFalse(self.reg.check("rev-a", "review.enter"))
        self.assertFalse(self.reg.check("rev-a", "review.hw"))
        self.assertFalse(self.reg.check("nobody", "review.enter"))

    def test_grant_then_check_passes(self):
        self.reg.grant("rev-a", "review.enter", granted_by="owner")
        self.assertTrue(self.reg.check("rev-a", "review.enter"))

    def test_no_inheritance_between_clearances(self):
        self.reg.grant("rev-a", "review.enter", granted_by="owner")
        self.assertFalse(self.reg.check("rev-a", "review.hw"))
        self.assertFalse(self.reg.check("rev-a", "review.restricted"))
        self.assertFalse(self.reg.check("rev-a", "review.move"))

    def test_scope_matching(self):
        self.reg.grant("rev-a", "review.hw", granted_by="owner",
                       scope="lenovo-aio")
        self.assertTrue(self.reg.check("rev-a", "review.hw",
                                       scope="lenovo-aio"))
        self.assertFalse(self.reg.check("rev-a", "review.hw",
                                        scope="moto-g"))
        self.reg.grant("rev-b", "review.hw", granted_by="owner", scope="*")
        self.assertTrue(self.reg.check("rev-b", "review.hw",
                                       scope="lenovo-aio"))
        self.assertTrue(self.reg.check("rev-b", "review.hw",
                                       scope="anything-else"))

    def test_self_grant_refused(self):
        with self.assertRaises(ClearanceError):
            self.reg.grant("rev-a", "review.enter", granted_by="rev-a")

    def test_unknown_clearance_refused(self):
        with self.assertRaises(ClearanceError):
            self.reg.grant("rev-a", "review.everything",
                           granted_by="owner")

    def test_restricted_needs_justification(self):
        with self.assertRaises(ClearanceError):
            self.reg.grant("rev-a", "review.restricted",
                           granted_by="owner")
        row = self.reg.grant("rev-a", "review.restricted",
                             granted_by="owner",
                             justification="credential-adjacent case")
        self.assertEqual(row["status"], "active")
        self.assertTrue(self.reg.check("rev-a", "review.restricted"))

    def test_revoke_is_sticky_and_retained(self):
        self.reg.grant("rev-a", "review.enter", granted_by="owner")
        self.assertTrue(self.reg.check("rev-a", "review.enter"))
        revoked = self.reg.revoke("rev-a", "review.enter",
                                  revoked_by="owner", reason="left team")
        self.assertEqual(revoked["status"], "revoked")
        self.assertFalse(self.reg.check("rev-a", "review.enter"))
        # The row is kept, not deleted.
        rows = self.reg.list(agent_id="rev-a")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "revoked")

    def test_revoke_nonexistent_refused(self):
        with self.assertRaises(ClearanceError):
            self.reg.revoke("rev-a", "review.enter", revoked_by="owner")

    def test_expired_grant_denies(self):
        self.reg.grant("rev-a", "review.enter", granted_by="owner",
                       expires_at="2020-01-01T00:00:00Z")
        self.assertFalse(self.reg.check("rev-a", "review.enter"))

    def test_future_expiry_allows(self):
        self.reg.grant("rev-a", "review.enter", granted_by="owner",
                       expires_at="2999-01-01T00:00:00Z")
        self.assertTrue(self.reg.check("rev-a", "review.enter"))

    def test_unknown_clearance_check_denies_not_raises(self):
        self.assertFalse(self.reg.check("rev-a", "not-a-clearance"))

    def test_grant_is_idempotent(self):
        first = self.reg.grant("rev-a", "review.enter",
                               granted_by="owner")
        second = self.reg.grant("rev-a", "review.enter",
                                granted_by="owner")
        self.assertEqual(first["clearance_id"], second["clearance_id"])
        self.assertEqual(len(self.reg.list(agent_id="rev-a")), 1)


if __name__ == "__main__":
    unittest.main()
