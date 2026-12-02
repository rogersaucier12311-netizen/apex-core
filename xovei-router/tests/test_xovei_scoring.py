#!/usr/bin/env python3
"""Tests for xovei_scoring.py — XOVEI Router Score v1.0 (aggregate, C-728).

Stdlib only. Run from the xovei-router/ directory::

    python3 -m unittest discover -s tests -v

Every exact score below is hand-computed from the documented weights
(balanced: match .35, performance .25, health .15, availability .15,
track_record .10, risk -0.20) so a weight change fails loudly here.
"""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from xovei_scoring import (  # noqa: E402
    PROFILES, POSITIVE_FACTORS, THRESHOLD_ROUTE, THRESHOLD_REVIEW,
    BUCKETS, FALLBACK_BUCKET, RouteCandidate, from_handoff_candidate,
    score, route, bucket_affinity, route_atom,
)


def cand(name="c", m=0.5, p=0.5, r=0.5, h=0.5, a=0.5, t=0.5, **kw):
    kw.setdefault("dependencies_ready", True)
    return RouteCandidate(name=name, capability_match=m, performance=p,
                          risk=r, health=h, availability=a, track_record=t,
                          **kw)


class FormulaTests(unittest.TestCase):
    def test_positive_weights_sum_to_one(self):
        for profile, weights in PROFILES.items():
            total = sum(weights[f] for f in POSITIVE_FACTORS)
            self.assertAlmostEqual(total, 1.00, places=9, msg=profile)

    def test_all_ones_no_risk_scores_one(self):
        for profile in PROFILES:
            rec = score(cand(m=1, p=1, r=0, h=1, a=1, t=1), profile)
            self.assertEqual(rec["score"], 1.0, profile)
            self.assertEqual(rec["decision"], "ROUTE_PROPOSAL", profile)

    def test_risk_penalty_differs_by_profile(self):
        # All positive factors 1.0, risk 0.8 (at the quarantine limit, so
        # it scores instead of quarantining): aggressive .92, balanced
        # .84, conservative .76 — risk aversion is the profile difference.
        got = {}
        for profile in PROFILES:
            got[profile] = score(cand(m=1, p=1, r=0.8, h=1, a=1, t=1),
                                 profile)["score"]
        self.assertEqual(got, {"aggressive": 0.92, "balanced": 0.84,
                               "conservative": 0.76})

    def test_exact_route_threshold(self):
        # .35*1 + .25*1 + .15*1 + .15*0 + .10*0 - .20*0.5 = .65 exactly.
        rec = score(cand(m=1, p=1, r=0.5, h=1, a=0, t=0))
        self.assertEqual(rec["score"], 0.65)
        self.assertEqual(rec["decision"], "ROUTE_PROPOSAL")

    def test_exact_review_threshold(self):
        # .175+.125+.075+.075+.05 - .20*0.25 = .45 exactly.
        rec = score(cand(m=0.5, p=0.5, r=0.25, h=0.5, a=0.5, t=0.5))
        self.assertEqual(rec["score"], 0.45)
        self.assertEqual(rec["decision"], "REVIEW")

    def test_just_below_review_abstains(self):
        # Same as above with risk 0.3: .50 - .06 = .44.
        rec = score(cand(m=0.5, p=0.5, r=0.3, h=0.5, a=0.5, t=0.5))
        self.assertEqual(rec["score"], 0.44)
        self.assertEqual(rec["decision"], "ABSTAIN")

    def test_unknown_profile(self):
        with self.assertRaises(ValueError):
            score(cand(), "reckless")

    def test_determinism_c707_regression(self):
        # C-707: scores drifted every re-score in RSOS. Same input must
        # give the identical score every time.
        c = cand(m=0.8, p=0.6, r=0.3, h=0.9, a=0.7, t=0.4)
        totals = {score(c)["score"] for _ in range(5)}
        self.assertEqual(len(totals), 1)


class GateTests(unittest.TestCase):
    def test_unavailable_abstains(self):
        rec = score(cand(available=False))
        self.assertEqual(rec["decision"], "ABSTAIN")
        self.assertIsNone(rec["score"])

    def test_policy_not_allowed_abstains(self):
        rec = score(cand(policy_allowed=False))
        self.assertEqual(rec["decision"], "ABSTAIN")

    def test_dependencies_not_ready_abstains(self):
        # Fail-closed default: dependencies_ready defaults to False.
        c = RouteCandidate(name="c", capability_match=1, performance=1,
                           risk=0, health=1)
        rec = score(c)
        self.assertEqual(rec["decision"], "ABSTAIN")
        self.assertIn("dependencies", rec["reasons"][0])

    def test_negative_margin_blocks(self):
        rec = score(cand(m=1, p=1, r=0, h=1, a=1, t=1, margin=-5.0))
        self.assertEqual(rec["decision"], "ABSTAIN")

    def test_positive_margin_does_not_block(self):
        rec = score(cand(m=1, p=1, r=0, h=1, a=1, t=1, margin=12.0))
        self.assertEqual(rec["decision"], "ROUTE_PROPOSAL")

    def test_risk_over_quarantine_limit(self):
        rec = score(cand(m=1, p=1, r=0.9, h=1, a=1, t=1))
        self.assertEqual(rec["decision"], "QUARANTINE")
        self.assertIsNone(rec["score"])

    def test_factor_out_of_range_abstains(self):
        rec = score(cand(m=1.5))
        self.assertEqual(rec["decision"], "ABSTAIN")

    def test_unknown_factors_default_neutral_and_are_recorded(self):
        c = RouteCandidate(name="c", capability_match=1, performance=1,
                           risk=0, health=1, dependencies_ready=True)
        rec = score(c)
        self.assertEqual(rec["defaults_applied"],
                         ["availability", "track_record"])
        self.assertEqual(rec["factors"]["availability"], 0.5)
        # .35 + .25 + .15 + .15*.5 + .10*.5 - 0 = .875
        self.assertEqual(rec["score"], 0.875)


class AdvisoryOnlyTests(unittest.TestCase):
    def test_no_decision_ever_grants_permission(self):
        recs = [
            score(cand(m=1, p=1, r=0, h=1, a=1, t=1)),
            route([cand("a", m=1, p=1, r=0, h=1, a=1, t=1)]),
            route_atom("python script with a cli and api config"),
        ]
        for rec in recs:
            self.assertIsNone(rec["authorization"])
            self.assertIn("not authorization", rec["score_semantics"])
            self.assertNotIn(rec["decision"], ("EXECUTE", "APPROVED"))

    def test_route_ranks_best_first(self):
        best = route([cand("low", m=0.2, p=0.2, r=0.5),
                      cand("high", m=1, p=1, r=0, h=1, a=1, t=1)])
        self.assertEqual(best["candidate"], "high")
        self.assertEqual(best["decision"], "ROUTE_PROPOSAL")
        self.assertEqual(best["ranking"][0]["candidate"], "high")

    def test_route_empty_abstains(self):
        rec = route([])
        self.assertEqual(rec["decision"], "ABSTAIN")
        self.assertIsNone(rec["candidate"])


class BucketTests(unittest.TestCase):
    def test_docs_atom_routes_to_docs(self):
        rec = route_atom(
            "This architecture spec is a build manual and user guide "
            "for the system.")
        self.assertEqual(rec["bucket"], "DOCS")
        self.assertEqual(rec["decision"], "ROUTE_PROPOSAL")
        self.assertEqual(rec["score"], 0.675)

    def test_security_atom_routes_to_security(self):
        rec = route_atom("approval gate compliance integrity policy")
        self.assertEqual(rec["bucket"], "SECURITY")
        self.assertEqual(rec["decision"], "ROUTE_PROPOSAL")

    def test_code_atom_routes_to_code(self):
        rec = route_atom("python script with a cli and api config")
        self.assertEqual(rec["bucket"], "CODE")
        self.assertEqual(rec["decision"], "ROUTE_PROPOSAL")

    def test_two_keyword_hits_land_in_review(self):
        # affinity 2/3: .35*(2/3) + .325 = .558333 -> REVIEW.
        rec = route_atom("database schema")
        self.assertEqual(rec["bucket"], "DATABASE")
        self.assertEqual(rec["decision"], "REVIEW")
        self.assertAlmostEqual(rec["score"], 0.558333, places=5)

    def test_gibberish_abstains_to_unclassified(self):
        rec = route_atom("zebra xylophone quantum banana")
        self.assertEqual(rec["decision"], "ABSTAIN")
        self.assertEqual(rec["bucket"], FALLBACK_BUCKET)
        self.assertEqual(rec["best_bucket"], "DOCS")  # tie-break: map order
        self.assertEqual(rec["score"], 0.325)

    def test_word_boundary_matching(self):
        # "databases" must NOT match the "database" keyword: token match,
        # not substring. RSOS substring matching is the defective F-13.
        self.assertEqual(bucket_affinity("databases are fun", "DATABASE"),
                         0.0)
        self.assertGreater(bucket_affinity("database schema", "DATABASE"), 0)

    def test_affinity_caps_at_three_hits(self):
        self.assertEqual(
            bucket_affinity("approval gate compliance integrity policy",
                            "SECURITY"), 1.0)

    def test_eighteen_buckets_plus_fallback(self):
        self.assertEqual(len(BUCKETS), 18)
        self.assertIn(FALLBACK_BUCKET, [n for n, _ in BUCKETS])

    def test_routing_is_deterministic(self):
        text = "sqlite schema manifest provenance persistence"
        first = route_atom(text)
        second = route_atom(text)
        self.assertEqual(first, second)


class HandoffCompatibilityTests(unittest.TestCase):
    def test_from_handoff_candidate(self):
        sys.path.insert(0, str(HERE.parent.parent / "handoff-core"))
        from agios.xovei import Candidate
        hc = Candidate(name="eng", capability_match=1.0, performance=1.0,
                       risk=0.0, health=1.0)
        converted = from_handoff_candidate(hc, dependencies_ready=True)
        direct = cand(name="eng", m=1, p=1, r=0, h=1, a=None, t=None)
        self.assertEqual(score(converted), score(direct))

    def test_dependencies_ready_is_required(self):
        sys.path.insert(0, str(HERE.parent.parent / "handoff-core"))
        from agios.xovei import Candidate
        hc = Candidate(name="eng", capability_match=1.0, performance=1.0,
                       risk=0.0, health=1.0)
        with self.assertRaises(TypeError):
            from_handoff_candidate(hc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
