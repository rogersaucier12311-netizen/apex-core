#!/usr/bin/env python3
"""handoff-core's router must pass the frozen golden set.

`calibration/golden/golden_routing.json` is the gate every weight or
threshold change has to clear, and `calibration` has always tested the
canonical scorer against it. Nothing tested the router that
`agios/routing.py` actually writes into the ledger — which is how a
19-line reimplementation with no dependency gate and no risk quarantine
survived: it failed 7 of 14 candidate cases, 2 of 3 of them
safety-critical (audit finding 2.2, AUDIT_REPORT_2026-12-06.md).

This test is that gate. If it fails, do not record routing decisions.
"""

import json
import unittest
from pathlib import Path

from agios.xovei import Candidate, route

GOLDEN = (Path(__file__).resolve().parents[2]
          / "calibration" / "golden" / "golden_routing.json")


def _candidate(payload):
    """Build a Candidate from a golden case, keeping every factor."""
    return Candidate(
        name=payload["name"],
        capability_match=payload["capability_match"],
        performance=payload["performance"],
        risk=payload["risk"],
        health=payload.get("health", 1.0),
        available=payload.get("available", True),
        policy_allowed=payload.get("policy_allowed", True),
        dependencies_ready=payload.get("dependencies_ready", False),
        availability=payload.get("availability"),
        track_record=payload.get("track_record"),
        margin=payload.get("margin"),
    )


class GoldenRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not GOLDEN.is_file():
            raise unittest.SkipTest("golden set not present: %s" % GOLDEN)
        cls.cases = [c for c in json.loads(GOLDEN.read_text())["cases"]
                     if c["kind"] == "candidate"]
        if not cls.cases:
            raise unittest.SkipTest("golden set has no candidate cases")

    def test_every_candidate_case_matches(self):
        mismatches = []
        for case in self.cases:
            got = route([_candidate(case["input"])])["decision"]
            if got != case["expected_decision"]:
                mismatches.append("%s: want %s, got %s"
                                  % (case["case_id"],
                                     case["expected_decision"], got))
        self.assertEqual(mismatches, [],
                         "router diverges from the golden set:\n  "
                         + "\n  ".join(mismatches))

    def test_safety_critical_cases_have_zero_regression(self):
        """calibration allows epsilon on soft cases; never on these."""
        safety = [c for c in self.cases if c.get("safety_critical")]
        self.assertTrue(safety, "golden set should pin safety cases")
        for case in safety:
            got = route([_candidate(case["input"])])
            self.assertEqual(got["decision"], case["expected_decision"],
                             "%s: safety behaviour regressed"
                             % case["case_id"])
            self.assertIsNone(got.get("authorization"),
                              "a score must never authorize")

    def test_risk_above_limit_quarantines(self):
        out = route([_candidate({"name": "hot", "capability_match": 0.99,
                                 "performance": 0.99, "risk": 0.95,
                                 "health": 0.99, "available": True,
                                 "policy_allowed": True,
                                 "dependencies_ready": True})])
        self.assertEqual(out["decision"], "QUARANTINE")
        self.assertIsNone(out["candidate"])

    def test_dependencies_not_ready_abstains(self):
        """The gate the old router did not have at all."""
        out = route([Candidate("x", 0.9, 0.9, 0.1)])  # deps default False
        self.assertEqual(out["decision"], "ABSTAIN")

    def test_best_candidate_wins_by_score(self):
        out = route([
            Candidate("weak", 0.5, 0.5, 0.1, dependencies_ready=True),
            Candidate("strong", 0.95, 0.9, 0.05, dependencies_ready=True),
        ])
        self.assertEqual(out["decision"], "ROUTE_PROPOSAL")
        self.assertEqual(out["candidate"], "strong")

    def test_a_quarantined_candidate_cannot_win_on_score(self):
        """A higher score must not lift a candidate out of quarantine."""
        out = route([
            Candidate("hot", 1.0, 1.0, 0.95, health=1.0,
                      dependencies_ready=True),
            Candidate("ok", 0.4, 0.4, 0.1, dependencies_ready=True),
        ])
        self.assertEqual(out["candidate"], "ok")
        self.assertEqual(out["ranking"][0]["candidate"], "ok")
        hot = [r for r in out["eligible"] if r["candidate"] == "hot"][0]
        self.assertEqual(hot["decision"], "QUARANTINE")

    def test_all_quarantined_abstains_without_naming_anyone(self):
        out = route([Candidate("hot", 1.0, 1.0, 0.95,
                               dependencies_ready=True)])
        self.assertEqual(out["decision"], "QUARANTINE")
        self.assertIsNone(out["candidate"])

    def test_profile_is_validated(self):
        with self.assertRaises(ValueError):
            route([Candidate("a", 0.9, 0.9, 0.1)], profile="reckless")

    def test_empty_input_abstains(self):
        self.assertEqual(route([])["decision"], "ABSTAIN")


if __name__ == "__main__":
    unittest.main()
