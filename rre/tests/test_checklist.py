#!/usr/bin/env python3
"""Tests for the rre checklist runner, including the completion gate.

Stdlib only. Run from the rre/ directory::

    python3 -m unittest discover -s tests -v
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))

from rre.checklist import Checklist, PhaseIncompleteError, aggregate_confidence  # noqa: E402
from rre.plan import generate_plan  # noqa: E402


def _checklist(**plan_kwargs):
    return Checklist(generate_plan("Test topic", **plan_kwargs))


class TestCompletionGate(unittest.TestCase):
    def test_empty_phase_cannot_complete(self):
        chk = _checklist()
        with self.assertRaises(PhaseIncompleteError):
            chk.complete_phase(1)
        self.assertEqual(chk.phases[1]["status"], "not_started")

    def test_empty_phase_rejection_for_every_phase(self):
        chk = _checklist()
        for phase in range(1, 9):
            with self.assertRaises(PhaseIncompleteError, msg="phase %d" % phase):
                chk.complete_phase(phase)

    def test_finding_then_complete(self):
        chk = _checklist()
        chk.add_finding(1, "V3", "Methodology fixed: exhaustive, per-source.")
        chk.complete_phase(1)
        self.assertEqual(chk.phases[1]["status"], "complete")
        self.assertIsNotNone(chk.phases[1]["completed_at"])

    def test_complete_twice_rejected(self):
        chk = _checklist()
        chk.add_finding(1, "V3", "x")
        chk.complete_phase(1)
        with self.assertRaises(ValueError):
            chk.complete_phase(1)

    def test_phase_six_requires_phases_one_and_two(self):
        chk = _checklist()
        chk.add_finding(6, "V1", "Re-run note.")
        with self.assertRaises(PhaseIncompleteError):
            chk.complete_phase(6)
        chk.add_finding(1, "V1", "First pass methodology.")
        chk.complete_phase(1)
        with self.assertRaises(PhaseIncompleteError):
            chk.complete_phase(6)
        chk.add_finding(2, "V1", "First pass inputs.")
        chk.complete_phase(2)
        chk.complete_phase(6)  # now allowed
        self.assertEqual(chk.phases[6]["status"], "complete")


class TestFindings(unittest.TestCase):
    def test_add_finding_moves_phase_to_in_progress(self):
        chk = _checklist()
        chk.add_finding(3, "Bayesian", "Prior chosen.", confidence="medium")
        self.assertEqual(chk.phases[3]["status"], "in_progress")

    def test_finding_requires_known_vector(self):
        chk = _checklist()
        for bad in ("V0", "V46", "not-a-vector", ""):
            with self.assertRaises(ValueError, msg=repr(bad)):
                chk.add_finding(1, bad, "x")

    def test_named_family_accepted_as_vector(self):
        chk = _checklist()
        f = chk.add_finding(1, "Dixon-Coles", "Football model noted.")
        self.assertEqual(f["vector"], "Dixon-Coles")

    def test_finding_requires_text(self):
        chk = _checklist()
        for bad in ("", "   ", None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                chk.add_finding(1, "V1", bad)

    def test_bad_confidence_rejected(self):
        chk = _checklist()
        with self.assertRaises(ValueError):
            chk.add_finding(1, "V1", "x", confidence="certain")

    def test_bad_phase_rejected(self):
        chk = _checklist()
        for bad in (0, 9, "x", None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                chk.add_finding(bad, "V1", "x")
            with self.assertRaises(ValueError, msg=repr(bad)):
                chk.complete_phase(bad)

    def test_no_findings_after_complete(self):
        chk = _checklist()
        chk.add_finding(1, "V1", "x")
        chk.complete_phase(1)
        with self.assertRaises(ValueError):
            chk.add_finding(1, "V1", "too late")


class TestCoverageAndQuestions(unittest.TestCase):
    def test_coverage_counts(self):
        chk = _checklist(vectors="V1-V3")
        chk.add_finding(1, "V1", "a")
        chk.add_finding(1, "V1", "b")
        chk.add_finding(2, "V2", "c")
        cov = chk.coverage()
        self.assertEqual(cov["per_vector"], {"V1": 2, "V2": 1, "V3": 0})
        self.assertEqual(cov["vectors_with_findings"], 2)
        self.assertEqual(chk.uncovered_vectors(), ["V3"])

    def test_open_questions_and_sources(self):
        chk = _checklist()
        chk.add_question("Is V7 Dixon-Coles?", phase=1)
        chk.add_question("Where is FILE 08?")
        chk.add_source_consulted("master build notebook")
        chk.add_source_consulted("master build notebook")  # deduped
        self.assertEqual(len(chk.open_questions), 2)
        self.assertEqual(chk.sources_consulted, ["master build notebook"])
        with self.assertRaises(ValueError):
            chk.add_question("")
        with self.assertRaises(ValueError):
            chk.add_source_consulted("")

    def test_status_summary(self):
        chk = _checklist(vectors="V1-V2")
        chk.add_finding(1, "V1", "a")
        chk.complete_phase(1)
        s = chk.status_summary()
        self.assertEqual(s["phases_complete"], 1)
        self.assertEqual(s["findings_total"], 1)
        self.assertEqual(s["vectors_with_findings"], 1)
        self.assertEqual(s["vectors_total"], 2)


class TestConfidenceAggregation(unittest.TestCase):
    def test_empty_is_unassessed(self):
        self.assertEqual(aggregate_confidence([]), "unassessed")

    def test_lowest_wins(self):
        findings = [{"confidence": "high"}, {"confidence": "low"}]
        self.assertEqual(aggregate_confidence(findings), "low")

    def test_unassessed_dominates(self):
        findings = [{"confidence": "high"}, {"confidence": "unassessed"}]
        self.assertEqual(aggregate_confidence(findings), "unassessed")

    def test_all_high(self):
        findings = [{"confidence": "high"}, {"confidence": "high"}]
        self.assertEqual(aggregate_confidence(findings), "high")


class TestStateRoundTrip(unittest.TestCase):
    def test_save_load_preserves_state(self):
        chk = _checklist(vectors="V1-V2")
        chk.add_finding(1, "V1", "a", confidence="high", source="chat log")
        chk.complete_phase(1)
        chk.add_question("q?")
        chk.add_source_consulted("s")
        with tempfile.TemporaryDirectory() as td:
            path = str(Path(td) / "state.json")
            chk.save(path)
            loaded = Checklist.load(path)
        self.assertEqual(loaded.to_dict(), chk.to_dict())
        self.assertEqual(loaded.phases[1]["status"], "complete")


if __name__ == "__main__":
    unittest.main()
