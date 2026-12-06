#!/usr/bin/env python3
"""Tests for rre plan generation.

Stdlib only. Run from the rre/ directory::

    python3 -m unittest discover -s tests -v

The counts asserted here (8 phases, 46 files, 45 vectors) are the corpus
counts from the "RRE" note in the "master build" NotebookLM notebook —
see rre/phases.py for provenance.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))

from rre.phases import FILES_46, PHASES, VECTORS, parse_file_spec, parse_vector_spec  # noqa: E402
from rre.plan import Plan, generate_plan, slugify  # noqa: E402


class TestReferenceData(unittest.TestCase):
    def test_eight_phases_in_corpus_order(self):
        names = [p["name"] for p in PHASES]
        self.assertEqual(names, [
            "Research methodology",
            "Input optimization",
            "Research plan",
            "Tool/engine development",
            "Provenance & continuity",
            "Re-run phases 1-2",
            "Version promotion",
            "Execution & delivery",
        ])

    def test_forty_six_files(self):
        self.assertEqual(len(FILES_46), 46)
        kinds = {}
        for f in FILES_46:
            kinds[f["kind"]] = kinds.get(f["kind"], 0) + 1
        self.assertEqual(kinds, {"white-paper": 8, "core": 28, "implementation": 10})

    def test_forty_five_vectors(self):
        self.assertEqual(len(VECTORS), 45)
        self.assertEqual(VECTORS[0], "V1")
        self.assertEqual(VECTORS[-1], "V45")

    def test_unnamed_files_are_flagged_not_guessed(self):
        by_id = {f["id"]: f for f in FILES_46}
        for fid in ("08", "09", "25", "28", "13"):
            self.assertIsNone(by_id[fid]["title"])
            self.assertIsNotNone(by_id[fid]["note"])

    def test_white_paper_titles_come_from_rre_pdf(self):
        """RRE.pdf is the NotebookLM master prompt and names all eight.

        An earlier revision left these None and claimed the corpus was
        silent. Pinning the titles here means the module cannot drift
        back to that (AUDIT_REPORT_2026-12-06.md §6 correction 1).
        """
        by_id = {f["id"]: f for f in FILES_46}
        expected = {
            "WP-1": "Self-Validation",
            "WP-2": "Provenance",
            "WP-3": "Mathematics",
            "WP-4": "Data Integration",
            "WP-5": "Future Technology Scanner",
            "WP-6": "Social Media Integration",
            "WP-7": "Universal Variable Discovery",
            "WP-8": "Phase Execution",
        }
        for fid, title in expected.items():
            self.assertEqual(by_id[fid]["title"], title, fid)
            self.assertIsNone(by_id[fid]["note"], fid)


class TestVectorSpecParsing(unittest.TestCase):
    def test_all_default(self):
        self.assertEqual(parse_vector_spec(None), VECTORS)

    def test_single_and_range(self):
        self.assertEqual(parse_vector_spec("V3"), ["V3"])
        self.assertEqual(parse_vector_spec("V1-V3"), ["V1", "V2", "V3"])
        self.assertEqual(parse_vector_spec("V1-V2,V5"), ["V1", "V2", "V5"])

    def test_named_family_accepted(self):
        self.assertEqual(parse_vector_spec("Bayesian"), ["Bayesian"])

    def test_dedup_and_order_preserved(self):
        self.assertEqual(parse_vector_spec("V2,V1,V2"), ["V2", "V1"])

    def test_unknown_rejected(self):
        for bad in ("V0", "V46", "V99", "notavector", "V3-V1", ""):
            with self.assertRaises(ValueError, msg=bad):
                parse_vector_spec(bad)


class TestFileSpecParsing(unittest.TestCase):
    def test_all_default(self):
        self.assertEqual(len(parse_file_spec(None)), 46)

    def test_groups(self):
        self.assertEqual(len(parse_file_spec("white-papers")), 8)
        self.assertEqual(len(parse_file_spec("core")), 28)
        self.assertEqual(len(parse_file_spec("implementation")), 10)

    def test_range_and_single(self):
        self.assertEqual(parse_file_spec("01-03"), ["01", "02", "03"])
        self.assertEqual(parse_file_spec("WP-1"), ["WP-1"])

    def test_unknown_rejected(self):
        for bad in ("39", "WP-9", "00", "V3"):
            with self.assertRaises(ValueError, msg=bad):
                parse_file_spec(bad)


class TestPlanGeneration(unittest.TestCase):
    def test_full_defaults(self):
        plan = generate_plan("Graph of Thoughts")
        self.assertEqual(plan.topic, "Graph of Thoughts")
        self.assertEqual(plan.scope, "full")
        self.assertEqual(plan.rre_version, "2.0")
        self.assertEqual(len(plan.vectors), 45)
        self.assertEqual(len(plan.files), 46)
        self.assertEqual(len(plan.phase_plan()), 8)

    def test_scope_recorded_verbatim(self):
        plan = generate_plan("X", scope="chat logs only, June-Aug 2026")
        self.assertEqual(plan.scope, "chat logs only, June-Aug 2026")

    def test_narrowed_coverage_is_explicit(self):
        plan = generate_plan("X", vectors="V1-V3", files="core")
        self.assertEqual(plan.vectors, ["V1", "V2", "V3"])
        self.assertEqual(len(plan.files), 28)

    def test_empty_topic_rejected(self):
        for bad in ("", "   ", None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                generate_plan(bad)

    def test_bad_vector_or_file_rejected(self):
        with self.assertRaises(ValueError):
            generate_plan("X", vectors="V46")
        with self.assertRaises(ValueError):
            generate_plan("X", files="99")

    def test_slugify(self):
        self.assertEqual(slugify("Graph of Thoughts!"), "graph-of-thoughts")
        self.assertEqual(slugify("  "), "rre-run")

    def test_json_round_trip(self):
        plan = generate_plan("Graph of Thoughts", vectors="V1-V2", files="01-02")
        with tempfile.TemporaryDirectory() as td:
            path = str(Path(td) / "plan.json")
            plan.save(path)
            loaded = Plan.load(path)
        self.assertEqual(loaded.topic, plan.topic)
        self.assertEqual(loaded.vectors, ["V1", "V2"])
        self.assertEqual(loaded.files, ["01", "02"])
        self.assertEqual(loaded.to_dict(), plan.to_dict())

    def test_default_output_names_derive_from_topic(self):
        plan = generate_plan("Graph of Thoughts")
        self.assertEqual(plan.outputs["state"], "rre-state-graph-of-thoughts.json")
        self.assertEqual(plan.outputs["report"], "rre-report-graph-of-thoughts.md")


if __name__ == "__main__":
    unittest.main()
