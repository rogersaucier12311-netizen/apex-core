#!/usr/bin/env python3
"""Scoring correctness for the gig finder.

Promoted from `proof-of-work` on 2026-12-06. The scoring code is the
whole product: it decides which of ~300 listings a human looks at first.
v0.2 already fixed the two defects that made v0.1 useless (substring
skill matching, INR scored as USD). This file pins those fixes and adds
the one they missed — a currency absent from FX_TO_USD was multiplied by
a default rate of 1.0 (audit finding 4.4).
"""

import importlib.util
import os
import sys
import unittest

PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG)


def _load(name):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(PKG, "gig_hunter_find.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


found = _load("gig_hunter_find")


class CurrencyTests(unittest.TestCase):
    def test_known_rate_converts(self):
        self.assertAlmostEqual(found.to_usd(100, "INR"), 1.14, places=2)
        self.assertAlmostEqual(found.to_usd(100, "USD"), 100.0)

    def test_unknown_currency_returns_none_not_the_raw_number(self):
        """The bug: unknown code scored at rate 1.0."""
        self.assertIsNone(found.to_usd(5000, "XYZ"))

    def test_missing_code_defaults_to_usd(self):
        self.assertEqual(found.to_usd(100, None), 100.0)
        self.assertEqual(found.to_usd(100, ""), 100.0)

    def test_case_insensitive(self):
        self.assertEqual(found.to_usd(100, "usd"), found.to_usd(100, "USD"))

    def test_none_amount_is_zero(self):
        self.assertEqual(found.to_usd(None, "USD"), 0.0)

    def test_unknown_currency_does_not_win_the_ranking(self):
        """A job in an unpriced currency must not outrank a real one."""
        now = 1765000000
        my_skills = {1}
        mystery = {
            "id": 1, "status": "active", "title": "Automation work",
            "currency": {"code": "XYZ"},
            "budget": {"minimum": 1, "maximum": 500000},
            "bid_stats": {"bid_count": 0}, "time_submitted": now,
            "jobs": [{"id": 1, "name": "Automation"}],
        }
        real = {
            "id": 2, "status": "active", "title": "Automation work",
            "currency": {"code": "USD"},
            "budget": {"minimum": 10, "maximum": 50},
            "bid_stats": {"bid_count": 0}, "time_submitted": now,
            "jobs": [{"id": 1, "name": "Automation"}],
        }
        s_mystery, *_ = found.score(mystery, my_skills, now)
        s_real, *_ = found.score(real, my_skills, now)
        self.assertLessEqual(s_mystery, s_real,
                             "an unpriced currency outscored a priced one")


class ScoringTests(unittest.TestCase):
    def setUp(self):
        self.now = 1765000000

    def job(self, **over):
        base = {
            "id": 1, "status": "active", "title": "Automation",
            "currency": {"code": "USD"},
            "budget": {"minimum": 10, "maximum": 30},
            "bid_stats": {"bid_count": 0}, "time_submitted": self.now,
            "jobs": [{"id": 1, "name": "Automation"}],
        }
        base.update(over)
        return base

    def test_budget_signal_is_capped(self):
        small, *_ = found.score(self.job(), {1}, self.now)
        huge, *_ = found.score(
            self.job(budget={"minimum": 1, "maximum": 100000}), {1}, self.now)
        self.assertLessEqual(huge - small, 3.0 + 1e-9,
                             "budget must saturate at +3")

    def test_bid_stampede_is_penalised(self):
        fresh, *_ = found.score(self.job(), {1}, self.now)
        crowded, *_ = found.score(
            self.job(bid_stats={"bid_count": 400}), {1}, self.now)
        self.assertLess(crowded, fresh)

    def test_skill_match_beats_a_stale_unmatched_job(self):
        old_matched, *_ = found.score(
            self.job(time_submitted=self.now - 86400 * 30), {1}, self.now)
        old_unmatched, *_ = found.score(
            self.job(time_submitted=self.now - 86400 * 30,
                     jobs=[{"id": 9, "name": "CakePHP"}]), {1}, self.now)
        self.assertGreater(old_matched, old_unmatched)

    def test_skill_weight_equals_recency_weight(self):
        """Known limitation, pinned so a weight change is deliberate.

        A perfect skill match is worth +2 (2.0 x 1 match) and being
        posted within 24h is worth +2, so a month-old exact-match job
        ties a fresh unrelated one. Whether that is right is a product
        decision, not a bug fix — see README "Known ranking limits".
        """
        old_matched, *_ = found.score(
            self.job(time_submitted=self.now - 86400 * 30), {1}, self.now)
        fresh_unmatched, *_ = found.score(
            self.job(jobs=[{"id": 9, "name": "CakePHP"}]), {1}, self.now)
        self.assertAlmostEqual(old_matched, fresh_unmatched)

    def test_substring_skill_is_not_a_match(self):
        """v0.1 matched 'PHP' inside 'CakePHP' and pulled 704 projects."""
        my_skills = {1}  # the id for PHP
        out, n_match, *_ = found.score(
            self.job(jobs=[{"id": 9, "name": "CakePHP"}]), my_skills,
            self.now)
        self.assertEqual(n_match, 0)

    def test_score_is_deterministic(self):
        first, *_ = found.score(self.job(), {1}, self.now)
        second, *_ = found.score(self.job(), {1}, self.now)
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
