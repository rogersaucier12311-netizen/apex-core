"""Tests: proposal schema + status transitions (review/proposal.py)."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from review import proposal as prop_mod  # noqa: E402
from review.proposal import (IllegalTransitionError, ProposalError,  # noqa: E402
                             ProposalStore, new_proposal, transition,
                             validate_proposal_fields)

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


def good(**overrides):
    data = dict(GOOD)
    data.update(overrides)
    return data


class TestSchema(unittest.TestCase):
    def test_valid_payload_accepted(self):
        fields = validate_proposal_fields(good())
        self.assertEqual(fields["target_host"], "lenovo-aio")
        self.assertEqual(fields["research_refs"],
                         ["hardware/audit.py profile for lenovo-aio"])

    def test_missing_field_rejected(self):
        for field in ("change", "target_host", "rationale",
                      "expected_benefit", "risk", "rollback",
                      "submitted_by"):
            data = good()
            del data[field]
            with self.assertRaises(ProposalError, msg=field):
                validate_proposal_fields(data)

    def test_empty_text_field_rejected(self):
        with self.assertRaises(ProposalError):
            validate_proposal_fields(good(change="   "))

    def test_research_refs_must_be_nonempty_list(self):
        with self.assertRaises(ProposalError):
            validate_proposal_fields(good(research_refs=[]))
        with self.assertRaises(ProposalError):
            validate_proposal_fields(good(research_refs="a ref"))
        with self.assertRaises(ProposalError):
            validate_proposal_fields(good(research_refs=["ok", "  "]))

    def test_new_proposal_starts_proposed_with_history(self):
        record = new_proposal(good(), proposal_id="hwc-test0000000001")
        self.assertEqual(record["proposal_id"], "hwc-test0000000001")
        self.assertEqual(record["status"], "proposed")
        self.assertEqual(record["history"][0]["to"], "proposed")
        self.assertIn("submitted_at", record)

    def test_new_proposal_id_shape(self):
        record = new_proposal(good())
        self.assertTrue(record["proposal_id"].startswith("hwc-"))
        self.assertEqual(len(record["proposal_id"]), 20)


class TestTransitions(unittest.TestCase):
    def test_legal_path_proposed_under_review_approved(self):
        record = new_proposal(good())
        record = transition(record, "under_review", by="pax")
        self.assertEqual(record["status"], "under_review")
        record = transition(record, "approved", by="roger")
        self.assertEqual(record["status"], "approved")
        self.assertEqual(len(record["history"]), 3)

    def test_legal_path_proposed_rejected(self):
        record = transition(new_proposal(good()), "rejected", by="rev-a",
                            note="rollback is not credible")
        self.assertEqual(record["status"], "rejected")

    def test_direct_proposed_to_approved_refused(self):
        with self.assertRaises(IllegalTransitionError):
            transition(new_proposal(good()), "approved", by="roger")

    def test_terminal_states_have_no_outgoing_transitions(self):
        approved = transition(
            transition(new_proposal(good()), "under_review", by="pax"),
            "approved", by="roger")
        for target in ("proposed", "under_review", "rejected",
                       "applied-never-in-this-batch"):
            with self.assertRaises(IllegalTransitionError, msg=target):
                transition(approved, target, by="roger")
        rejected = transition(new_proposal(good()), "rejected", by="rev-a")
        for target in ("proposed", "under_review", "approved"):
            with self.assertRaises(IllegalTransitionError, msg=target):
                transition(rejected, target, by="roger")

    def test_applied_status_unreachable_from_every_state(self):
        """No transition into applied-never-in-this-batch is ever allowed."""
        for start in ("proposed", "under_review"):
            record = new_proposal(good())
            if start == "under_review":
                record = transition(record, "under_review", by="pax")
            with self.assertRaises(IllegalTransitionError):
                transition(record, "applied-never-in-this-batch", by="roger")

    def test_unknown_status_refused(self):
        with self.assertRaises(IllegalTransitionError):
            transition(new_proposal(good()), "done", by="roger")

    def test_transition_needs_named_actor(self):
        with self.assertRaises(ProposalError):
            transition(new_proposal(good()), "under_review", by="  ")

    def test_transition_does_not_mutate_input(self):
        record = new_proposal(good())
        updated = transition(record, "under_review", by="pax")
        self.assertEqual(record["status"], "proposed")
        self.assertEqual(updated["status"], "under_review")


class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ProposalStore(
            os.path.join(self.tmp.name, "proposals.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_submit_get_list_round_trip(self):
        record = self.store.submit(good(), proposal_id="hwc-store00000001")
        self.assertEqual(self.store.get("hwc-store00000001")["status"],
                         "proposed")
        self.assertEqual(len(self.store.list()), 1)
        self.assertEqual(len(self.store.list(status="proposed")), 1)
        self.assertEqual(self.store.list(status="approved"), [])

    def test_duplicate_submit_refused_never_overwritten(self):
        self.store.submit(good(), proposal_id="hwc-dup00000000001")
        with self.assertRaises(ProposalError):
            self.store.submit(good(), proposal_id="hwc-dup00000000001")

    def test_store_transition_persists(self):
        self.store.submit(good(), proposal_id="hwc-persist0000001")
        self.store.transition("hwc-persist0000001", "under_review", by="pax")
        reloaded = ProposalStore(os.path.join(self.tmp.name,
                                              "proposals.json"))
        self.assertEqual(
            reloaded.get("hwc-persist0000001")["status"], "under_review")

    def test_unknown_proposal_transition_refused(self):
        with self.assertRaises(ProposalError):
            self.store.transition("hwc-nope00000000001", "rejected",
                                  by="rev-a")

    def test_store_has_no_delete_method(self):
        self.assertFalse(hasattr(self.store, "delete"))
        self.assertFalse(hasattr(self.store, "remove"))


if __name__ == "__main__":
    unittest.main()
