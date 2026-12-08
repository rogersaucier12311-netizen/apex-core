"""Tests for membership join/leave, clearance default-deny, and
handoff records (WF2-05, Batch 2).

Stdlib only. Run from the repo root
(``~/workspace/github-apex-core``)::

    python3 -m unittest discover -s workspaces/tests -v

Every test uses a fresh temporary root.
"""

import hashlib
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APEX_DIR = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, APEX_DIR)

from workspaces import clearance, factory, handoff, membership, workers  # noqa: E402
from workspaces.registry import WorkforceDB  # noqa: E402

NOW = "2026-12-08T19:00:00+00:00"
LATER = "2026-12-09T19:00:00+00:00"


def _root(test_case):
    tmp = tempfile.TemporaryDirectory()
    test_case.addCleanup(tmp.cleanup)
    return os.path.join(tmp.name, "wsroot")


def _wreg(root):
    return os.path.join(root, "registry", "workers.json")


def _make_ws(test_case, root):
    workers.register_worker(_wreg(root), "wf2-01", "W-GW-HTTP",
                            created_by="test", status="active", now=NOW)
    factory.create_workspace(
        root, {"name": "lab-a", "kind": "lab", "lanes": ["gateway"],
               "members": [{"worker_id": "wf2-01",
                            "role": "W-GW-HTTP"}]},
        worker_registry_path=_wreg(root), now=NOW)
    return os.path.join(root, "lab-a")


def _db(ws):
    return WorkforceDB(os.path.join(ws, "registry", "workforce.db"))


class TestMembershipJoinLeave(unittest.TestCase):
    def test_join_then_leave_logged_and_manifest_updated(self):
        root = _root(self)
        ws = _make_ws(self, root)
        workers.register_worker(_wreg(root), "wf2-02", "W-GW-SEC",
                                created_by="test", status="active", now=NOW)
        entry = membership.join_team(
            ws, _wreg(root), "lab-a-gateway", "wf2-02",
            granted_by="owner", grant_lab_enter=True, now=LATER)
        self.assertEqual(entry["event"], "member_joined")
        self.assertEqual(entry["agent_id"], "wf2-02")
        self.assertEqual(entry["team_id"], "lab-a-gateway")
        self.assertTrue(membership.is_member(ws, "lab-a-gateway", "wf2-02",
                                             now=LATER))
        # Per-team clearance granted on join.
        self.assertTrue(clearance.can_work_in_team(
            _db(ws), "wf2-02", "lab-a-gateway", now=LATER))
        # Manifest shows the new member.
        manifest = factory.load_manifest(root, "lab-a")
        member = [m for m in manifest["members"]
                  if m["worker_id"] == "wf2-02"]
        self.assertEqual(len(member), 1)
        self.assertEqual(member[0]["status"], "active")
        # Leave: log entry, clearance revoked, manifest updated.
        left = membership.leave_team(
            ws, "lab-a-gateway", "wf2-02", reason="task done",
            removed_by="owner", now=LATER)
        self.assertEqual(left["event"], "member_left")
        self.assertEqual(left["left_reason"], "task done")
        self.assertFalse(membership.is_member(ws, "lab-a-gateway", "wf2-02",
                                              now=LATER))
        self.assertFalse(clearance.can_work_in_team(
            _db(ws), "wf2-02", "lab-a-gateway", now=LATER))
        manifest = factory.load_manifest(root, "lab-a")
        member = [m for m in manifest["members"]
                  if m["worker_id"] == "wf2-02"][0]
        self.assertEqual(member["status"], "left")
        # The log is append-only history: join then leave, both kept.
        log = membership.list_membership_log(ws)
        events = [(e["event"], e["agent_id"]) for e in log]
        self.assertEqual(events, [
            ("member_joined", "wf2-01"),   # factory-created member
            ("member_joined", "wf2-02"),
            ("member_left", "wf2-02"),
        ])

    def test_join_refused_without_registration(self):
        root = _root(self)
        ws = _make_ws(self, root)
        with self.assertRaises(ValueError):
            membership.join_team(ws, _wreg(root), "lab-a-gateway",
                                 "ghost", grant_lab_enter=True, now=LATER)

    def test_join_refused_for_standby_worker(self):
        root = _root(self)
        ws = _make_ws(self, root)
        workers.register_worker(_wreg(root), "wf2-03", "W-GW-SEC",
                                created_by="test", status="standby", now=NOW)
        with self.assertRaises(ValueError):
            membership.join_team(ws, _wreg(root), "lab-a-gateway",
                                 "wf2-03", grant_lab_enter=True, now=LATER)

    def test_join_refused_without_lab_enter(self):
        root = _root(self)
        ws = _make_ws(self, root)
        workers.register_worker(_wreg(root), "wf2-04", "W-GW-SEC",
                                created_by="test", status="active", now=NOW)
        with self.assertRaises(ValueError):
            membership.join_team(ws, _wreg(root), "lab-a-gateway",
                                 "wf2-04", now=LATER)
        # Granting lab.enter as part of the join is the allowed path.
        membership.join_team(ws, _wreg(root), "lab-a-gateway", "wf2-04",
                             grant_lab_enter=True, now=LATER)
        self.assertTrue(membership.is_member(ws, "lab-a-gateway", "wf2-04",
                                             now=LATER))

    def test_double_join_and_leave_without_membership_refused(self):
        root = _root(self)
        ws = _make_ws(self, root)
        with self.assertRaises(ValueError):
            membership.join_team(ws, _wreg(root), "lab-a-gateway",
                                 "wf2-01", grant_lab_enter=True, now=LATER)
        with self.assertRaises(ValueError):
            membership.leave_team(ws, "lab-a-gateway", "wf2-99",
                                  reason="nope", now=LATER)

    def test_removal_keeps_work_and_rows(self):
        root = _root(self)
        ws = _make_ws(self, root)
        membership.leave_team(ws, "lab-a-gateway", "wf2-01",
                              reason="reassigned", removed_by="owner",
                              voluntary=False, now=LATER)
        # wf_memberships keeps both rows (append-only history).
        rows = _db(ws).list_memberships(team_id="lab-a-gateway")
        self.assertEqual([r["status"] for r in rows],
                         ["active", "removed"])
        self.assertEqual(rows[1]["left_reason"], "reassigned")
        # Re-join after removal is allowed (new active row).
        membership.join_team(ws, _wreg(root), "lab-a-gateway", "wf2-01",
                             grant_lab_enter=True, now=LATER)
        rows = _db(ws).list_memberships(team_id="lab-a-gateway")
        self.assertEqual([r["status"] for r in rows],
                         ["active", "removed", "active"])

    def test_expired_membership_denied(self):
        root = _root(self)
        ws = _make_ws(self, root)
        workers.register_worker(_wreg(root), "wf2-05", "W-GW-SEC",
                                created_by="test", status="active", now=NOW)
        membership.join_team(ws, _wreg(root), "lab-a-gateway", "wf2-05",
                             grant_lab_enter=True,
                             expires_at="2026-12-08T20:00:00+00:00",
                             now=NOW)
        self.assertTrue(membership.is_member(ws, "lab-a-gateway", "wf2-05",
                                             now="2026-12-08T19:30:00+00:00"))
        self.assertFalse(membership.is_member(ws, "lab-a-gateway", "wf2-05",
                                              now="2026-12-08T20:00:00+00:00"))


class TestClearanceDefaultDeny(unittest.TestCase):
    def test_unknown_agent_and_clearance_deny(self):
        root = _root(self)
        ws = _make_ws(self, root)
        db = _db(ws)
        self.assertFalse(clearance.check_clearance(db, "ghost",
                                                   "lab.enter"))
        self.assertFalse(clearance.check_clearance(db, "wf2-01",
                                                   "nope.clearance"))
        self.assertFalse(clearance.can_enter_review(db, "wf2-01"))
        self.assertFalse(clearance.can_enter_restricted(db, "wf2-01"))
        self.assertFalse(clearance.can_move_into_lab(db, "wf2-01"))

    def test_lab_enter_alone_does_not_imply_team_access(self):
        root = _root(self)
        ws = _make_ws(self, root)
        workers.register_worker(_wreg(root), "wf2-06", "W-GW-SEC",
                                created_by="test", status="active", now=NOW)
        db = _db(ws)
        db.grant_clearance("wf2-06", "lab.enter", scope="*",
                           granted_by="owner", now=NOW)
        self.assertTrue(clearance.can_enter_lab(db, "wf2-06", now=NOW))
        # No inheritance: lab.enter does not imply any team clearance.
        self.assertFalse(clearance.can_work_in_team(
            db, "wf2-06", "lab-a-gateway", now=NOW))

    def test_review_restricted_needs_both_clearances(self):
        root = _root(self)
        ws = _make_ws(self, root)
        workers.register_worker(_wreg(root), "rev-1", "W-GW-SEC",
                                created_by="test", status="active", now=NOW)
        db = _db(ws)
        db.grant_clearance("rev-1", "review.enter", scope="*",
                           granted_by="owner", now=NOW)
        self.assertTrue(clearance.can_enter_review(db, "rev-1", now=NOW))
        self.assertFalse(clearance.can_enter_restricted(db, "rev-1",
                                                        now=NOW))
        db.grant_clearance("rev-1", "review.restricted", scope="*",
                           granted_by="owner",
                           justification="sensitive security review",
                           now=NOW)
        self.assertTrue(clearance.can_enter_restricted(db, "rev-1",
                                                       now=NOW))
        # Revoking review.enter also closes the restricted area.
        db.revoke_clearance("rev-1", "review.enter", scope="*",
                            revoked_by="owner", now=LATER)
        self.assertFalse(clearance.can_enter_review(db, "rev-1", now=LATER))
        self.assertFalse(clearance.can_enter_restricted(db, "rev-1",
                                                        now=LATER))
        # Revocation is sticky and retained: the row stays.
        rows = db.list_clearances(agent_id="rev-1",
                                  status="revoked")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["clearance"], "review.enter")

    def test_expired_grant_denies(self):
        root = _root(self)
        ws = _make_ws(self, root)
        db = _db(ws)
        db.grant_clearance("wf2-01", "review.enter", scope="*",
                           granted_by="owner",
                           expires_at="2026-12-08T20:00:00+00:00", now=NOW)
        self.assertTrue(clearance.can_enter_review(
            db, "wf2-01", now="2026-12-08T19:00:00+00:00"))
        self.assertFalse(clearance.can_enter_review(
            db, "wf2-01", now="2026-12-08T20:00:00+00:00"))

    def test_missing_table_fails_closed(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        empty_db = os.path.join(tmp.name, "empty.db")
        self.assertFalse(clearance.check_clearance(empty_db, "anyone",
                                                   "lab.enter"))


class TestHandoffRecords(unittest.TestCase):
    def _submission(self):
        return {
            "deliverable_path": "teams/lab-a-gateway/out.py",
            "content_sha256": hashlib.sha256(b"out").hexdigest(),
            "task_id": "task-1",
            "workstream": "AGIOS_CORE",
            "producer_agent_id": "wf2-01",
            "producer_team_id": "lab-a-gateway",
            "acceptance_criteria": ["tests pass"],
            "test_command": ["python3", "-m", "unittest", "discover"],
            "expected_result": "all tests pass",
        }

    def test_submission_round_trip(self):
        root = _root(self)
        ws = _make_ws(self, root)
        stored = handoff.write_handoff(ws, "submission",
                                       self._submission())
        self.assertIn("handoff_id", stored)
        self.assertEqual(stored["kind"], "submission")
        self.assertEqual(handoff.read_handoff(ws, stored["handoff_id"]),
                         stored)
        self.assertEqual(
            [r["handoff_id"] for r in handoff.list_handoffs(ws)],
            [stored["handoff_id"]])

    def test_submission_missing_field_refused(self):
        root = _root(self)
        ws = _make_ws(self, root)
        bad = self._submission()
        del bad["content_sha256"]
        with self.assertRaises(ValueError):
            handoff.write_handoff(ws, "submission", bad)
        self.assertEqual(handoff.list_handoffs(ws), [])

    def test_submission_bad_hash_refused(self):
        root = _root(self)
        ws = _make_ws(self, root)
        bad = self._submission()
        bad["content_sha256"] = "not-a-sha256"
        with self.assertRaises(ValueError):
            handoff.write_handoff(ws, "submission", bad)

    def test_report_pass_with_failing_criterion_refused(self):
        root = _root(self)
        ws = _make_ws(self, root)
        report = {
            "case_id": "case-1",
            "deliverable_id": "deliv-1",
            "snapshot_sha256": hashlib.sha256(b"snap").hexdigest(),
            "reviewer_agent_id": "rev-1",
            "verdicts": [{"criterion": "tests pass", "verdict": "fail",
                          "evidence": "3 failures"}],
            "overall_verdict": "pass",
        }
        with self.assertRaises(ValueError):
            handoff.write_handoff(ws, "report", report)
        report["overall_verdict"] = "fail"
        stored = handoff.write_handoff(ws, "report", report)
        self.assertEqual(stored["overall_verdict"], "fail")

    def test_rework_record(self):
        root = _root(self)
        ws = _make_ws(self, root)
        stored = handoff.write_handoff(ws, "rework", {
            "case_id": "case-1", "task_id": "task-1",
            "requested_changes": ["fix the timeout in test_x"],
        })
        self.assertEqual(stored["kind"], "rework")
        self.assertEqual(
            handoff.list_handoffs(ws, kind="rework")[0]["handoff_id"],
            stored["handoff_id"])


if __name__ == "__main__":
    unittest.main()
