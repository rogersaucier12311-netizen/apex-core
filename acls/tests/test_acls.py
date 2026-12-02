#!/usr/bin/env python3
"""Tests for the ACLS registry / resolver / ladder skeleton.

Run from the repo root (``~/workspace/github-apex-core``) with::

    python3 -m unittest discover -s acls/tests -v

or from ``acls/`` with::

    python3 -m unittest discover -s tests -v

Stdlib only (``unittest``).
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from acls import (  # noqa: E402
    TOPOLOGY_LADDER,
    get_entry,
    list_acronyms,
    register_entry,
    resolve,
    validate_ladder,
)
from acls.registry import RegistryEntry, STATUS_OWNER_CONFIRMED  # noqa: E402


def _norm(text):
    """Normalize an expansion for comparison: case + whitespace only."""
    return " ".join(text.strip().lower().split())


class TestRegistryLookups(unittest.TestCase):
    def test_registered_acronyms_present(self):
        for acronym in (
            "SIDED", "SIDID", "TRIAD", "DATA", "ARROW", "X_FACTOR",
            "PENTAGRAM", "HEXAGON", "HEXAGRAM", "ANAHATA", "SAHASRARA",
            "ACLS",
        ):
            self.assertIn(acronym, list_acronyms(), acronym)

    def test_lookup_is_case_insensitive(self):
        self.assertEqual(get_entry("sided").acronym, "SIDED")
        self.assertEqual(get_entry("  triad ").acronym, "TRIAD")

    def test_lookup_accepts_hyphen_for_x_factor(self):
        self.assertEqual(get_entry("X-FACTOR").acronym, "X_FACTOR")
        self.assertEqual(get_entry("x-factor").level, 4)

    def test_lookup_unknown_returns_none(self):
        self.assertIsNone(get_entry("NOPE"))
        self.assertIsNone(get_entry(""))

    def test_levels(self):
        self.assertEqual(get_entry("DATA").level, 1)
        self.assertEqual(get_entry("ARROW").level, 2)
        self.assertEqual(get_entry("SIDED").level, 3)
        self.assertEqual(get_entry("SIDID").level, 3)
        self.assertEqual(get_entry("TRIAD").level, 3)
        self.assertEqual(get_entry("X_FACTOR").level, 4)
        self.assertEqual(get_entry("PENTAGRAM").level, 5)
        self.assertEqual(get_entry("HEXAGON").level, 6)
        self.assertEqual(get_entry("HEXAGRAM").level, 6)
        self.assertEqual(get_entry("ANAHATA").level, 12)
        self.assertEqual(get_entry("SAHASRARA").level, 1000)
        self.assertIsNone(get_entry("ACLS").level)

    def test_unresolved_entries_have_no_expansion(self):
        # DATA expansion is Roger's call (brief B5); X_FACTOR word is
        # Roger's call (brief B4). The registry must record the gap,
        # not fill it.
        for acronym in ("DATA", "X_FACTOR", "ARROW", "PENTAGRAM",
                        "HEXAGON", "HEXAGRAM", "ANAHATA", "SAHASRARA"):
            entry = get_entry(acronym)
            self.assertIsNone(entry.expansion, acronym)
            self.assertIn(entry.status, ("unresolved", "founder_required"),
                          acronym)

    def test_data_candidates_are_the_three_attested_variants(self):
        entry = get_entry("DATA")
        self.assertEqual(len(entry.candidates), 3)
        joined = " | ".join(entry.candidates)
        self.assertIn("Transcribable", joined)
        self.assertIn("Transferable", joined)
        self.assertIn("Digital Atomic Transcribable Application", joined)

    def test_register_entry_refuses_overwrite(self):
        with self.assertRaises(ValueError):
            register_entry(RegistryEntry(
                acronym="SIDED",
                expansion="Something Else",
                level=3,
                role="overwrite attempt",
                status=STATUS_OWNER_CONFIRMED,
            ))

    def test_register_entry_refuses_expansion_on_unresolved(self):
        with self.assertRaises(ValueError):
            RegistryEntry(
                acronym="BOGUS",
                expansion="Bogus Expansion",
                level=None,
                role="bad",
                status="unresolved",
            )


class TestRuledExpansionsExact(unittest.TestCase):
    """SIDED / SIDID / TRIAD expansions exactly as ruled (Oct 15).

    Compared case-insensitively (the rulings are recorded title-cased
    in the corpus); the word sequence must match exactly.
    """

    def test_sided_exact(self):
        self.assertEqual(
            _norm(get_entry("SIDED").expansion),
            "sided interphase dynamic efficient directed",
        )

    def test_sidid_exact(self):
        self.assertEqual(
            _norm(get_entry("SIDID").expansion),
            "sided interphase dynamic interlinking directed",
        )

    def test_triad_exact(self):
        # "distruter" is Roger's spelling in the export.
        self.assertEqual(
            _norm(get_entry("TRIAD").expansion),
            "transactional recursive intuitive adaptive distruter",
        )

    def test_ruled_three_are_owner_confirmed(self):
        for acronym in ("SIDED", "SIDID", "TRIAD"):
            self.assertEqual(get_entry(acronym).status,
                             STATUS_OWNER_CONFIRMED, acronym)


class TestResolver(unittest.TestCase):
    def test_resolve_known(self):
        r = resolve("SIDID")
        self.assertTrue(r.found)
        self.assertEqual(_norm(r.expansion),
                         "sided interphase dynamic interlinking directed")
        self.assertEqual(r.level, 3)
        self.assertEqual(r.status, STATUS_OWNER_CONFIRMED)

    def test_resolve_triad(self):
        r = resolve("triad")
        self.assertTrue(r.found)
        self.assertEqual(_norm(r.expansion),
                         "transactional recursive intuitive adaptive distruter")

    def test_resolve_acls(self):
        r = resolve("ACLS")
        self.assertTrue(r.found)
        self.assertEqual(_norm(r.expansion),
                         "acronym continuity ladder system")
        self.assertIsNone(r.level)
        self.assertEqual(r.status, "attested")

    def test_resolve_unknown_never_invents(self):
        r = resolve("ZZZQ")
        self.assertFalse(r.found)
        self.assertIsNone(r.expansion)
        self.assertEqual(r.status, "unknown")
        self.assertIn("does not invent", r.reason)

    def test_resolve_unresolved_known_lists_candidates_no_pick(self):
        r = resolve("DATA")
        self.assertTrue(r.found)  # known acronym
        self.assertIsNone(r.expansion)  # ...but no settled expansion
        self.assertEqual(r.status, "unresolved")
        self.assertEqual(len(r.candidates), 3)
        self.assertIn("ruling is pending", r.reason)

    def test_resolve_founder_required(self):
        r = resolve("ARROW")
        self.assertTrue(r.found)
        self.assertIsNone(r.expansion)
        self.assertEqual(r.status, "founder_required")
        self.assertEqual(r.candidates, ())

    def test_resolve_level_match(self):
        r = resolve("SIDID", level=3)
        self.assertTrue(r.found)
        self.assertEqual(r.level, 3)

    def test_resolve_level_mismatch(self):
        r = resolve("SIDID", level=4)
        self.assertFalse(r.found)
        self.assertIsNone(r.expansion)
        self.assertEqual(r.status, "level_mismatch")
        self.assertIn("level 3", r.reason)

    def test_resolve_context_recorded(self):
        r = resolve("SIDED", context="topology ladder T3")
        self.assertEqual(r.context, "topology ladder T3")
        self.assertTrue(r.found)


class TestLadderValidation(unittest.TestCase):
    CANONICAL = [
        "DATA", "ARROW", "TRIAD", "X_FACTOR", "PENTAGRAM",
        "HEXAGON", "HEXAGRAM", "ANAHATA", "SAHASRARA",
    ]

    def test_canonical_sequence_passes(self):
        result = validate_ladder(self.CANONICAL)
        self.assertTrue(result.valid)
        self.assertTrue(result.ordered)
        self.assertEqual(result.issues, ())
        self.assertEqual(result.gaps, ())

    def test_topology_ladder_constant_matches_canonical(self):
        self.assertEqual(list(TOPOLOGY_LADDER), self.CANONICAL)

    def test_empty_sequence_passes(self):
        result = validate_ladder([])
        self.assertTrue(result.valid)
        self.assertTrue(result.ordered)

    def test_single_step_passes(self):
        self.assertTrue(validate_ladder(["TRIAD"]).valid)

    def test_out_of_order_fails(self):
        result = validate_ladder(["TRIAD", "DATA"])
        self.assertFalse(result.valid)
        self.assertFalse(result.ordered)
        kinds = [i.kind for i in result.issues]
        self.assertIn("out_of_order", kinds)

    def test_reversed_sequence_fails(self):
        result = validate_ladder(list(reversed(self.CANONICAL)))
        self.assertFalse(result.valid)
        self.assertFalse(result.ordered)

    def test_gap_reported_not_silent(self):
        # DATA -> TRIAD skips level 2 (ARROW).
        result = validate_ladder(["DATA", "TRIAD", "SAHASRARA"])
        self.assertFalse(result.valid)
        self.assertTrue(result.ordered)  # ordered, but gapped
        self.assertEqual(len(result.gaps), 2)
        gap_kinds = [i.kind for i in result.issues]
        self.assertEqual(gap_kinds, ["gap", "gap"])
        # First gap is level 2; second gap covers 4, 5, 6, 12.
        self.assertIn("2", result.gaps[0].detail)
        self.assertIn("12", result.gaps[1].detail)

    def test_hexagon_to_anahata_is_not_a_gap(self):
        # Roger's ruling: no levels between 6 and 12.
        result = validate_ladder(["HEXAGRAM", "ANAHATA"])
        self.assertEqual(result.gaps, ())
        self.assertTrue(result.valid)

    def test_same_level_pair_allowed(self):
        # HEXAGON and HEXAGRAM share level 6.
        result = validate_ladder(["HEXAGON", "HEXAGRAM"])
        self.assertTrue(result.valid)

    def test_unknown_step_fails(self):
        result = validate_ladder(["DATA", "BOGUS", "TRIAD"])
        self.assertFalse(result.valid)
        kinds = [i.kind for i in result.issues]
        self.assertIn("unknown_step", kinds)
        # Ordering is still checked across the unknown step.
        self.assertEqual(result.ordered, True)

    def test_unknown_step_breaks_ordering_check(self):
        result = validate_ladder(["TRIAD", "BOGUS", "DATA"])
        kinds = [i.kind for i in result.issues]
        self.assertIn("unknown_step", kinds)
        self.assertIn("out_of_order", kinds)
        self.assertFalse(result.ordered)

    def test_repeated_step_fails(self):
        result = validate_ladder(["DATA", "ARROW", "ARROW", "TRIAD"])
        self.assertFalse(result.valid)
        self.assertFalse(result.ordered)
        kinds = [i.kind for i in result.issues]
        self.assertIn("repeated_step", kinds)

    def test_case_insensitive_steps(self):
        result = validate_ladder(["data", "arrow", "triad"])
        self.assertTrue(result.valid)
        self.assertEqual(result.steps, ("DATA", "ARROW", "TRIAD"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
