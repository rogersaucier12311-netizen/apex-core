"""Tests for the Tri-Ladderal binding (AGIOS V1, step 4 skeleton).

Proves:
  (a) the Oct 15 rulings definition: exact named level list, no
      levels 7-11, Lines 1-6 shapes, Level-3 names and expansions;
  (b) the shape register contract checks (3,TRIAD):2, (6,HEXAGON):4,
      (6,HEXAGRAM):4;
  (c) assignment behaviour: strict assign rejects unknown levels and
      wrong shapes; lenient from_records loads unchecked data for the
      validator to reject;
  (d) the validator: pass on a conforming set; each violation class
      (forbidden level, missing required level, shape mismatch,
      endpoint-count mismatch, unknown register entry, unassigned
      atom, open 12->1000 gap); non-mutation;
  (e) the parameterized-definition path: a custom definition changes
      the rules (a level forbidden under Oct 15 is legal under it);
  (f) the graph-engine plug-in: level atoms / edges / counts over a
      real graph_engine Graph, imported, not modified;
  (g) the CLI end to end (levels, validate pass/fail, unknown family).

Run:  python3 -m unittest discover -s tests -v
      (from the triladderal/ directory)
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..",
                                "graph-engine"))

from triladderal import (
    AssignmentSet,
    LadderRegistry,
    OCT15_RULINGS,
    SHAPE_REGISTER,
    check_shape,
    custom_definition,
    family_is_specified,
    validate,
)
from triladderal.definitions import (
    FAMILY_CATALOG,
    LEVEL3_EXPANSIONS,
    LevelSpec,
)
from triladderal.graph_adapter import (
    atoms_missing_from_graph,
    level_atoms,
    level_counts,
    level_edges,
)
from graph_engine.atoms import InMemoryAtomStore, make_atom
from graph_engine.graph import Graph
from graph_engine.linking import build_graph

SRC = "sha256:" + "e" * 64


def atom(content, atom_id=None):
    """A minimal contract atom (content-derived id unless given)."""
    made = make_atom(content, "text", "test.md", SRC, 0, "run-test")
    if atom_id is not None:
        made["id"] = atom_id
    return made


def conforming_set():
    """An assignment set that passes under the Oct 15 rulings: one
    atom per required Line 1-6, correct shapes and endpoint counts."""
    registry = LadderRegistry()
    found = AssignmentSet(registry=registry)
    found.assign("atom_01", 1, "DOT")
    found.assign("atom_02", 2, "ARROW")
    found.assign("atom_03", 3, "TRIAD", terminal_endpoints=2)
    found.assign("atom_04", 4, "X-FACTOR")
    found.assign("atom_05", 5, "PENTAGRAM")
    found.assign("atom_06", 6, "HEXAGON", terminal_endpoints=4)
    found.assign("atom_07", 6, "HEXAGRAM", terminal_endpoints=4)
    found.assign("atom_08", 12)
    found.assign("atom_09", 1000)
    return found


# ---------------------------------------------------------------------------
# Definitions: the Oct 15 rulings
# ---------------------------------------------------------------------------

class TestOct15Definition(unittest.TestCase):
    def test_named_levels_exact(self):
        self.assertEqual(
            OCT15_RULINGS.level_keys(),
            [1, 2, 3, 4, 5, 6, 12, 19, 31, 50, 1000, "T1", "T2", "T3", "DNA"])

    def test_no_levels_between_6_and_12(self):
        numeric = [k for k in OCT15_RULINGS.level_keys()
                   if isinstance(k, int)]
        self.assertEqual([k for k in numeric if 6 < k < 12], [])

    def test_lines_1_to_6_names_and_shapes(self):
        registry = LadderRegistry()
        self.assertEqual(registry.name_for(1), "DATA")
        self.assertEqual(registry.name_for(2), "ARROW")
        self.assertEqual(registry.name_for(3), "TRIAD")
        self.assertEqual(registry.name_for(4), "X-FACTOR")
        self.assertEqual(registry.name_for(5), "PENTAGRAM")
        self.assertEqual(registry.name_for(6), "HEXAGON")
        self.assertEqual(registry.shapes_for(1), ("DOT",))
        self.assertEqual(registry.shapes_for(3), ("TRIAD",))
        self.assertEqual(set(registry.shapes_for(6)),
                         {"HEXAGON", "HEXAGRAM"})

    def test_level_3_names_owner_confirmed(self):
        registry = LadderRegistry()
        self.assertEqual(set(registry.aliases_for(3)),
                         {"SIDED", "SIDID", "TRIAD"})

    def test_level_3_expansions_resolved(self):
        self.assertEqual(LEVEL3_EXPANSIONS["SIDED"],
                         "Sided Interphase Dynamic Efficient Directed")
        self.assertEqual(LEVEL3_EXPANSIONS["SIDID"],
                         "Sided Interphase Dynamic Interlinking Directed")
        self.assertEqual(LEVEL3_EXPANSIONS["TRIAD"],
                         "Transactional Recursive Intuitive Adaptive "
                         "Distributor")

    def test_lines_1_to_6_are_required_and_paper_or_doctrine(self):
        registry = LadderRegistry()
        self.assertEqual(registry.required_levels(), [1, 2, 3, 4, 5, 6])
        self.assertEqual(registry.spec_for(3).attestation, "paper")
        self.assertEqual(registry.spec_for(4).attestation, "paper")
        self.assertEqual(registry.spec_for(4).line, 4)
        self.assertEqual(registry.spec_for(6).line, 6)

    def test_unknown_level_raises_keyerror(self):
        registry = LadderRegistry()
        with self.assertRaises(KeyError):
            registry.spec_for(7)
        with self.assertRaises(KeyError):
            registry.name_for(11)

    def test_family_catalog_lists_f1_to_f12_unspecified(self):
        self.assertEqual(sorted(FAMILY_CATALOG,
                                key=lambda f: int(f.split("-")[1])),
                         ["F-%d" % n for n in range(1, 13)])
        for family in FAMILY_CATALOG:
            self.assertFalse(family_is_specified(family))
        self.assertTrue(family_is_specified("oct15-rulings"))


# ---------------------------------------------------------------------------
# Shape register
# ---------------------------------------------------------------------------

class TestShapeRegister(unittest.TestCase):
    def test_register_contents(self):
        self.assertEqual(SHAPE_REGISTER,
                         {(3, "TRIAD"): 2, (6, "HEXAGON"): 4,
                          (6, "HEXAGRAM"): 4})

    def test_check_shape_valid(self):
        self.assertTrue(check_shape(3, "TRIAD", 2)["valid"])
        self.assertTrue(check_shape(6, "HEXAGON", 4)["valid"])
        self.assertTrue(check_shape(6, "HEXAGRAM", 4)["valid"])
        self.assertEqual(check_shape(3, "TRIAD", 2)["status"],
                         "CONTRACT_ONLY_NOT_MATH_VALIDATED")

    def test_check_shape_wrong_count(self):
        result = check_shape(3, "TRIAD", 3)
        self.assertTrue(result["known"])
        self.assertFalse(result["valid"])
        self.assertEqual(result["expected"], 2)
        self.assertEqual(result["actual"], 3)

    def test_check_shape_unknown_entry(self):
        result = check_shape(5, "PENTAGRAM", 5)
        self.assertFalse(result["known"])
        self.assertFalse(result["valid"])
        self.assertIsNone(result["expected"])

    def test_check_shape_normalizes_case(self):
        self.assertTrue(check_shape(3, "triad", 2)["valid"])


# ---------------------------------------------------------------------------
# Assignment
# ---------------------------------------------------------------------------

class TestAssignment(unittest.TestCase):
    def test_assign_and_read_back(self):
        found = AssignmentSet()
        found.assign("atom_a", 3, "TRIAD", terminal_endpoints=2,
                     source="notebook A31")
        self.assertEqual(found.level_of("atom_a"), 3)
        self.assertEqual(found.assignment_for("atom_a").shape, "TRIAD")
        self.assertEqual(found.assignment_for("atom_a").terminal_endpoints, 2)
        self.assertEqual(found.assignment_for("atom_a").source, "notebook A31")
        self.assertEqual(found.atoms_at(3), ["atom_a"])
        self.assertIsNone(found.level_of("atom_missing"))

    def test_assign_unknown_level_raises(self):
        found = AssignmentSet()
        with self.assertRaises(ValueError):
            found.assign("atom_a", 7, "TRIAD")
        with self.assertRaises(ValueError):
            found.assign("atom_a", 11)

    def test_assign_wrong_shape_raises(self):
        found = AssignmentSet()
        with self.assertRaises(ValueError):
            found.assign("atom_a", 3, "HEXAGON")
        with self.assertRaises(ValueError):
            found.assign("atom_a", 6, "TRIAD")

    def test_assign_bad_endpoint_count_raises(self):
        found = AssignmentSet()
        with self.assertRaises(ValueError):
            found.assign("atom_a", 3, "TRIAD", terminal_endpoints=-1)
        with self.assertRaises(ValueError):
            found.assign("atom_a", 3, "TRIAD", terminal_endpoints="two")

    def test_reassign_replaces(self):
        found = AssignmentSet()
        found.assign("atom_a", 3, "TRIAD")
        found.assign("atom_a", 6, "HEXAGON", terminal_endpoints=4)
        self.assertEqual(found.level_of("atom_a"), 6)
        self.assertEqual(len(found), 1)

    def test_atoms_at_sorted_and_levels_present_ladder_order(self):
        found = AssignmentSet()
        found.assign("atom_z", 6, "HEXAGON")
        found.assign("atom_a", 3, "TRIAD")
        found.assign("atom_m", 3, "TRIAD")
        self.assertEqual(found.atoms_at(3), ["atom_a", "atom_m"])
        self.assertEqual(found.levels_present(), [3, 6])
        self.assertEqual(found.unassigned(["atom_a", "atom_nope"]),
                         ["atom_nope"])

    def test_from_records_loads_unchecked(self):
        # Lenient path: level 7 loads fine here; the validator
        # rejects it, assign() would not have let it in.
        found = AssignmentSet.from_records([
            {"atom_id": "atom_a", "level": 7, "shape": "TRIAD"},
            {"atom_id": "atom_b", "level": 3, "shape": "HEXAGON"},
        ])
        self.assertEqual(found.level_of("atom_a"), 7)
        self.assertEqual(found.level_of("atom_b"), 3)


# ---------------------------------------------------------------------------
# Validator
# ---------------------------------------------------------------------------

class TestValidator(unittest.TestCase):
    def test_conforming_set_passes(self):
        report = validate(conforming_set())
        self.assertTrue(report.is_valid)
        self.assertEqual(report.errors(), [])
        self.assertEqual(report.atoms_checked, 9)
        self.assertEqual(report.atoms_assigned, 9)
        # The 12 -> 1000 gap is reported, but as an open item, not an error.
        self.assertEqual([v.code for v in report.open_items()],
                         ["GAP_12_1000_OPEN"])

    def test_missing_required_level(self):
        found = conforming_set()
        # Drop the only Line-4 atom by rebuilding without it.
        found = AssignmentSet.from_records([
            {"atom_id": a.atom_id, "level": a.level, "shape": a.shape,
             "terminal_endpoints": a.terminal_endpoints}
            for a in conforming_set().assignments() if a.level != 4
        ])
        report = validate(found)
        self.assertFalse(report.is_valid)
        missing = report.by_code("MISSING_REQUIRED_LEVEL")
        self.assertEqual([v.level for v in missing], [4])
        self.assertEqual(missing[0].severity, "error")

    def test_forbidden_level_7_to_11(self):
        found = AssignmentSet.from_records([
            {"atom_id": "atom_a", "level": 7, "shape": "TRIAD"},
            {"atom_id": "atom_b", "level": 9},
        ])
        report = validate(found)
        self.assertFalse(report.is_valid)
        forbidden = report.by_code("FORBIDDEN_LEVEL")
        self.assertEqual(sorted(v.level for v in forbidden), [7, 9])

    def test_shape_mismatch(self):
        found = AssignmentSet.from_records([
            {"atom_id": a.atom_id, "level": a.level, "shape": a.shape,
             "terminal_endpoints": a.terminal_endpoints}
            for a in conforming_set().assignments()
        ] + [{"atom_id": "atom_x", "level": 3, "shape": "HEXAGON"}])
        report = validate(found)
        self.assertFalse(report.is_valid)
        mismatch = report.by_code("SHAPE_MISMATCH")
        self.assertEqual(len(mismatch), 1)
        self.assertEqual(mismatch[0].atom_id, "atom_x")

    def test_shape_count_mismatch(self):
        found = AssignmentSet.from_records([
            {"atom_id": "atom_a", "level": 3, "shape": "TRIAD",
             "terminal_endpoints": 3},
        ])
        report = validate(found)
        self.assertFalse(report.is_valid)
        mismatch = report.by_code("SHAPE_COUNT_MISMATCH")
        self.assertEqual(len(mismatch), 1)
        self.assertIn("expects 2", mismatch[0].message)

    def test_unknown_shape_register_entry_with_endpoints(self):
        found = AssignmentSet.from_records([
            {"atom_id": "atom_a", "level": 5, "shape": "PENTAGRAM",
             "terminal_endpoints": 5},
        ])
        report = validate(found)
        self.assertFalse(report.is_valid)
        self.assertEqual(len(report.by_code("UNKNOWN_SHAPE_REGISTER")), 1)

    def test_unassigned_atoms_are_warnings_only(self):
        report = validate(conforming_set(),
                          atom_ids=["atom_01", "atom_02", "atom_03",
                                    "atom_04", "atom_05", "atom_06",
                                    "atom_07", "atom_08", "atom_09",
                                    "atom_ghost"])
        self.assertTrue(report.is_valid)
        unassigned = report.by_code("UNASSIGNED_ATOM")
        self.assertEqual([v.atom_id for v in unassigned], ["atom_ghost"])
        self.assertEqual(unassigned[0].severity, "warning")

    def test_empty_set_fails_only_on_missing_required_levels(self):
        report = validate(AssignmentSet())
        self.assertFalse(report.is_valid)
        self.assertEqual(sorted(v.level for v in
                                report.by_code("MISSING_REQUIRED_LEVEL")),
                         [1, 2, 3, 4, 5, 6])
        self.assertEqual(report.by_code("FORBIDDEN_LEVEL"), [])

    def test_validator_does_not_mutate(self):
        found = conforming_set()
        before = found.snapshot()
        validate(found, atom_ids=["atom_01", "atom_ghost"])
        self.assertEqual(found.snapshot(), before)

    def test_summary_is_json_friendly(self):
        report = validate(conforming_set())
        summary = report.summary()
        json.dumps(summary)  # must not raise
        self.assertTrue(summary["valid"])
        self.assertEqual(summary["definition_family"], "oct15-rulings")
        self.assertEqual(summary["open"], 1)


# ---------------------------------------------------------------------------
# Parameterized definitions
# ---------------------------------------------------------------------------

class TestParameterizedDefinitions(unittest.TestCase):
    def test_custom_definition_changes_the_rules(self):
        # F-3-style: a 9-level shape ladder where level 7 IS a rung.
        definition = custom_definition(
            "F-3", "9-level shape ladder (example)",
            [(1, "DATA", ("DOT",)),
             (2, "ARROW", ("ARROW",)),
             (3, "TRIAD", ("TRIAD",)),
             (4, "X-FACTOR", ("X-FACTOR",)),
             (5, "PENTAGRAM", ("PENTAGRAM",)),
             (6, "HEXAGON", ("HEXAGON", "HEXAGRAM")),
             (7, "HEPTAGON", ("HEPTAGON",)),
             (8, "OCTAGON", ("OCTAGON",)),
             (9, "ENNEAGON", ("ENNEAGON",))],
            notes=("Example only: F-3's real level list is not in the "
                   "corpus slice; this shows the plug-in path."))
        registry = LadderRegistry(definition)
        found = AssignmentSet(registry=registry)
        found.assign("atom_a", 7, "HEPTAGON")  # forbidden under Oct 15
        self.assertEqual(found.level_of("atom_a"), 7)
        report = validate(found, registry=registry)
        self.assertEqual(report.by_code("FORBIDDEN_LEVEL"), [])
        self.assertEqual(report.definition_family, "F-3")

    def test_custom_definition_from_levelspecs(self):
        definition = custom_definition(
            "custom", "two-rung toy",
            [LevelSpec(1, "DATA", shapes=("DOT",), required=True),
             LevelSpec(2, "ARROW", shapes=("ARROW",), required=True)])
        self.assertEqual(definition.level_keys(), [1, 2])
        self.assertTrue(definition.has_level(2))
        self.assertFalse(definition.has_level(3))

    def test_custom_definition_rejects_bad_entries(self):
        with self.assertRaises(ValueError):
            custom_definition("bad", "bad", ["not-a-tuple"])

    def test_same_assignments_different_definition_different_verdict(self):
        records = [{"atom_id": "atom_a", "level": 7, "shape": "HEPTAGON"}]
        under_oct15 = AssignmentSet.from_records(records)
        self.assertFalse(validate(under_oct15).is_valid)
        f3 = custom_definition("F-3", "9-level", [(7, "HEPTAGON",
                                                   ("HEPTAGON",))])
        under_f3 = AssignmentSet.from_records(records,
                                              registry=LadderRegistry(f3))
        self.assertTrue(validate(under_f3,
                                 registry=LadderRegistry(f3)).is_valid)


# ---------------------------------------------------------------------------
# Graph-engine plug-in (import, not modification)
# ---------------------------------------------------------------------------

class TestGraphAdapter(unittest.TestCase):
    def _graph_and_assignments(self):
        atoms = [
            atom("triad content one", "atom_t1"),
            atom("triad content two", "atom_t2"),
            atom("hexagon content", "atom_h1"),
        ]
        graph = build_graph(InMemoryAtomStore(atoms))
        found = AssignmentSet()
        found.assign("atom_t1", 3, "TRIAD", terminal_endpoints=2)
        found.assign("atom_t2", 3, "TRIAD", terminal_endpoints=2)
        found.assign("atom_h1", 6, "HEXAGON", terminal_endpoints=4)
        return graph, found

    def test_level_atoms(self):
        graph, found = self._graph_and_assignments()
        got = level_atoms(graph, found, 3)
        self.assertEqual([a["id"] for a in got], ["atom_t1", "atom_t2"])
        self.assertEqual([a["id"] for a in level_atoms(graph, found, 6)],
                         ["atom_h1"])

    def test_level_edges_only_intra_level(self):
        graph, found = self._graph_and_assignments()
        graph.add_edge("atom_t1", "atom_t2", "mentions")
        graph.add_edge("atom_t1", "atom_h1", "mentions")
        # build_graph already derived a same_source edge t1->t2 (same
        # source file); both intra-level edges are returned, the
        # cross-level mentions edge is not.
        self.assertEqual(level_edges(graph, found, 3),
                         [("atom_t1", "atom_t2", "mentions"),
                          ("atom_t1", "atom_t2", "same_source")])
        self.assertEqual(level_edges(graph, found, 6), [])

    def test_level_counts(self):
        graph, found = self._graph_and_assignments()
        self.assertEqual(level_counts(graph, found), {3: 2, 6: 1})

    def test_atoms_missing_from_graph(self):
        graph, found = self._graph_and_assignments()
        found.assign("atom_ghost", 1, "DOT")
        self.assertEqual(atoms_missing_from_graph(graph, found),
                         ["atom_ghost"])

    def test_graph_engine_untouched_by_adapter(self):
        # The adapter adds no atoms/edges: the graph is identical
        # before and after every adapter call.
        graph, found = self._graph_and_assignments()
        before_atoms = graph.atom_ids()
        before_edges = graph.edges()
        level_atoms(graph, found, 3)
        level_edges(graph, found, 3)
        level_counts(graph, found)
        self.assertEqual(graph.atom_ids(), before_atoms)
        self.assertEqual(graph.edges(), before_edges)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

class TestCLI(unittest.TestCase):
    def _run_cli(self, *argv, cwd=None):
        root = os.path.join(os.path.dirname(__file__), "..")
        env = dict(os.environ)
        env["PYTHONPATH"] = root + os.pathsep + env.get("PYTHONPATH", "")
        return subprocess.run(
            [sys.executable, "-m", "triladderal.cli", *argv],
            cwd=cwd or root, env=env, capture_output=True, text=True)

    def test_levels_command(self):
        result = self._run_cli("levels")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["definition_family"], "oct15-rulings")
        self.assertEqual([row["level"] for row in data["levels"]],
                         [1, 2, 3, 4, 5, 6, 12, 19, 31, 50, 1000,
                          "T1", "T2", "T3", "DNA"])

    def test_validate_pass_and_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = os.path.join(tmp, "good.json")
            with open(good, "w", encoding="utf-8") as handle:
                json.dump([{"atom_id": a.atom_id, "level": a.level,
                            "shape": a.shape,
                            "terminal_endpoints": a.terminal_endpoints}
                           for a in conforming_set().assignments()], handle)
            result = self._run_cli("validate", good)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertTrue(json.loads(result.stdout)["valid"])

            bad = os.path.join(tmp, "bad.json")
            with open(bad, "w", encoding="utf-8") as handle:
                json.dump([{"atom_id": "atom_a", "level": 7}], handle)
            result = self._run_cli("validate", bad)
            self.assertEqual(result.returncode, 1)
            summary = json.loads(result.stdout)
            self.assertFalse(summary["valid"])
            self.assertTrue(any(v["code"] == "FORBIDDEN_LEVEL"
                                for v in summary["violations"]))

    def test_validate_unknown_family_exits_2(self):
        result = self._run_cli("--definition", "F-3", "levels")
        self.assertEqual(result.returncode, 2)
        self.assertIn("known by name only", result.stderr)


if __name__ == "__main__":
    unittest.main()
