"""Tests for the AGIOS V1 graph engine.

Proves:
  (a) deterministic edge sets across two builds from shuffled input
      (the C-702 class of defect -- fixed);
  (b) BFS / shortest path / connected components correct on a fixture;
  (c) chain materialization round-trips with a stable id;
  (d) save/load round-trips exactly;
  (e) duplicate detection links identical-content atoms;
  (f) the mentions rules (verbatim id reference, rare shared phrase);
  (g) the CLI end to end.

Run:  python -m unittest discover -s tests -v
      (from the graph-engine/ directory)
"""

import json
import os
import random
import sqlite3
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from graph_engine.atoms import InMemoryAtomStore, make_atom, mint_atom_id
from graph_engine.chains import chain_id, materialize_chain
from graph_engine.graph import Graph
from graph_engine.linking import build_graph
from graph_engine.persistence import load, save

SRC1 = "sha256:" + "a" * 64
SRC2 = "sha256:" + "b" * 64
SRC3 = "sha256:" + "c" * 64
SRC4 = "sha256:" + "d" * 64


def atom(content, source_path, source_sha256=SRC1, **kw):
    return make_atom(content, "note", source_path, source_sha256,
                     run_id="test-run", extracted_at="2026-12-01T00:00:00Z",
                     **kw)


def fixture_atoms():
    """Atoms designed so the linking rules produce a known edge set.

    Contents use short words only, so the rare-phrase mentions rule
    stays silent except where a test deliberately plants a long word.
    """
    a1 = atom("alpha one", "doc1.txt")
    a2 = atom("beta two", "doc1.txt")
    a3 = atom("gamma three", "doc1.txt")
    b1 = atom("delta four", "doc2.txt")
    b2 = atom("epsilon five", "doc2.txt")
    # Duplicate pair: identical content, different canonical text, so
    # the ids differ while content_hash matches.
    d1 = atom("same text here", "doc3.txt", SRC3,
              canonical_text="same text here")
    d2 = atom("same text here", "doc3.txt", SRC3,
              canonical_text="same text here ")
    return [a1, a2, a3, b1, b2, d1, d2]


class TestDeterminism(unittest.TestCase):
    def test_two_builds_from_shuffled_input_give_identical_edge_sets(self):
        """(a) C-702 class: same atoms, any input order, same edge set."""
        atoms = fixture_atoms()
        store1 = InMemoryAtomStore(atoms)
        shuffled = list(atoms)
        random.Random(42).shuffle(shuffled)
        store2 = InMemoryAtomStore(shuffled)
        g1 = build_graph(store1)
        g2 = build_graph(store2)
        self.assertEqual(g1.edge_set(), g2.edge_set())
        self.assertEqual(g1.atom_ids(), g2.atom_ids())
        # And building a third time from the already-sorted order agrees.
        g3 = build_graph(InMemoryAtomStore(sorted(atoms, key=lambda a: a["id"])))
        self.assertEqual(g1.edge_set(), g3.edge_set())

    def test_traversal_output_is_sorted_and_stable(self):
        atoms = fixture_atoms()
        g1 = build_graph(InMemoryAtomStore(atoms))
        g2 = build_graph(InMemoryAtomStore(list(reversed(atoms))))
        start = sorted(a["id"] for a in atoms)[0]
        self.assertEqual(g1.traverse(start, max_depth=5),
                         g2.traverse(start, max_depth=5))


class TestLinkingRules(unittest.TestCase):
    def test_same_source_links_consecutive_atoms_in_sorted_id_order(self):
        g = build_graph(InMemoryAtomStore(fixture_atoms()))
        doc1 = sorted(a["id"] for a in fixture_atoms()
                      if a["source_path"] == "doc1.txt")
        doc1_edges = [e for e in g.edges("same_source")
                      if e[0] in doc1 and e[1] in doc1]
        self.assertEqual(doc1_edges, [
            (doc1[0], doc1[1], "same_source"),
            (doc1[1], doc1[2], "same_source"),
        ])

    def test_duplicate_detection_links_identical_content_atoms(self):
        """(e) same content_hash, different ids -> duplicate_of."""
        atoms = fixture_atoms()
        g = build_graph(InMemoryAtomStore(atoms))
        dups = sorted(a["id"] for a in atoms if a["content"] == "same text here")
        self.assertEqual(len(dups), 2)
        self.assertIn((dups[1], dups[0], "duplicate_of"), g.edges())
        # The canonical (smallest id) atom has no duplicate_of edge out.
        self.assertEqual(g.neighbors(dups[0], "duplicate_of"), [])

    def test_mentions_verbatim_id_reference(self):
        """(f) content naming another atom's id verbatim -> mentions."""
        target = atom("target node", "doc9.txt", SRC4)
        referrer = atom("see %s for details" % target["id"], "doc8.txt", SRC3)
        g = build_graph(InMemoryAtomStore([target, referrer]))
        self.assertIn((referrer["id"], target["id"], "mentions"), g.edges())

    def test_mentions_rare_shared_phrase(self):
        """(f) a >=8-letter word in exactly two atoms -> mutual mentions."""
        m1 = atom("note about quetzalcoatl", "doc5.txt", SRC2)
        m2 = atom("quetzalcoatl again", "doc6.txt", SRC3)
        m3 = atom("plain note", "doc7.txt", SRC4)
        g = build_graph(InMemoryAtomStore([m1, m2, m3]))
        self.assertIn((m1["id"], m2["id"], "mentions"), g.edges())
        self.assertIn((m2["id"], m1["id"], "mentions"), g.edges())
        self.assertNotIn((m1["id"], m3["id"], "mentions"), g.edges())

    def test_common_word_does_not_link(self):
        """A word shared by 3+ atoms is a common term, not a mention."""
        words = ["sharedword"]  # 10 letters, in all three atoms
        atoms = [atom("sharedword %d" % i, "doc%d.txt" % i, SRC1)
                 for i in range(3)]
        g = build_graph(InMemoryAtomStore(atoms))
        self.assertEqual(g.edges("mentions"), [])


class TestCoreOperations(unittest.TestCase):
    def setUp(self):
        # Hand-built graph (no linking rules) with known structure:
        #   a -> b -> c -> d,  a -> c,  e alone,  f -> g
        self.ids = {}
        self.g = Graph()
        for name in "abcdefg":
            a = atom("node %s" % name, "fix.txt")
            self.ids[name] = a["id"]
            self.g.add_atom(a)
        for frm, to in [("a", "b"), ("b", "c"), ("c", "d"),
                        ("a", "c"), ("f", "g")]:
            self.g.add_edge(self.ids[frm], self.ids[to], "mentions")

    def test_neighbors_sorted_and_relation_filtered(self):
        a = self.ids["a"]
        self.assertEqual(self.g.neighbors(a),
                         sorted([self.ids["b"], self.ids["c"]]))
        self.assertEqual(self.g.neighbors(a, "same_source"), [])
        self.assertEqual(self.g.predecessors(self.ids["c"]),
                         sorted([self.ids["a"], self.ids["b"]]))

    def test_bfs_visit_order_is_deterministic(self):
        """(b) BFS from a, depth 2: a, then b,c in sorted-id order, then d."""
        got = self.g.traverse(self.ids["a"], max_depth=2)
        expect = [self.ids["a"]]
        expect += sorted([self.ids["b"], self.ids["c"]])
        expect += [self.ids["d"]]
        self.assertEqual(got, expect)
        self.assertEqual(self.g.traverse(self.ids["a"], max_depth=0),
                         [self.ids["a"]])
        self.assertEqual(self.g.traverse(self.ids["e"]), [self.ids["e"]])

    def test_shortest_path(self):
        """(b) a->d is a->c->d (2 hops), not a->b->c->d (3 hops)."""
        self.assertEqual(
            self.g.shortest_path(self.ids["a"], self.ids["d"]),
            [self.ids[n] for n in "acd"])
        self.assertIsNone(self.g.shortest_path(self.ids["d"], self.ids["a"]))
        self.assertIsNone(self.g.shortest_path(self.ids["a"], self.ids["e"]))
        self.assertEqual(self.g.shortest_path(self.ids["a"], self.ids["a"]),
                         [self.ids["a"]])

    def test_connected_components(self):
        """(b) {a,b,c,d}, {e}, {f,g} -- sorted, deterministic."""
        comps = self.g.connected_components()
        expect = [sorted(self.ids[n] for n in group)
                  for group in ("abcd", "e", "fg")]
        self.assertEqual(comps, sorted(expect, key=lambda c: c[0]))

    def test_add_edge_validation(self):
        with self.assertRaises(ValueError):
            self.g.add_edge(self.ids["a"], self.ids["a"], "mentions")
        with self.assertRaises(ValueError):
            self.g.add_edge(self.ids["a"], self.ids["b"], "nope")
        with self.assertRaises(ValueError):
            self.g.add_edge(self.ids["a"], "atom_0000000000000000",
                            "mentions")
        with self.assertRaises(ValueError):
            self.g.neighbors("atom_0000000000000000")


class TestChains(unittest.TestCase):
    def test_chain_id_is_stable_and_order_sensitive(self):
        """(c) same ordered members -> same id; reordered -> different id."""
        members = [mint_atom_id("x"), mint_atom_id("y"), mint_atom_id("z")]
        self.assertEqual(chain_id(members), chain_id(list(members)))
        self.assertNotEqual(chain_id(members),
                            chain_id(list(reversed(members))))

    def test_chain_materialization_round_trips(self):
        """(c) chain atom retrievable by get_atom, members recorded."""
        atoms = fixture_atoms()
        g = build_graph(InMemoryAtomStore(atoms))
        members = sorted(a["id"] for a in atoms[:3])
        chain = materialize_chain(g, members, run_id="test-run")
        self.assertEqual(chain["atom_type"], "chain")
        self.assertEqual(chain["id"], chain_id(members))
        self.assertEqual(json.loads(chain["content"])["members"], members)
        self.assertIs(g.get_atom(chain["id"]), chain)
        # Re-materializing the same list is idempotent: same id, no dup.
        again = materialize_chain(g, members, run_id="test-run")
        self.assertEqual(again["id"], chain["id"])
        self.assertEqual(len([i for i in g.atom_ids()
                              if i.startswith("chain_")]), 1)
        # Members point at the chain.
        for m in members:
            self.assertIn(chain["id"], g.neighbors(m, "mentions"))

    def test_chain_rejects_unknown_members_and_singletons(self):
        g = Graph()
        a = atom("solo", "fix.txt")
        g.add_atom(a)
        with self.assertRaises(ValueError):
            materialize_chain(g, [a["id"]])
        with self.assertRaises(ValueError):
            materialize_chain(g, [a["id"], "atom_0000000000000000"])


class TestPersistence(unittest.TestCase):
    def test_save_load_round_trips_exactly(self):
        """(d) build -> save -> load: same atoms, edges, chains."""
        atoms = fixture_atoms()
        g = build_graph(InMemoryAtomStore(atoms))
        members = sorted(a["id"] for a in atoms[:2])
        chain = materialize_chain(g, members, run_id="test-run")
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "graph.db")
            save(g, db)
            g2, chains = load(db)
        self.assertEqual(g2.atom_ids(), g.atom_ids())
        self.assertEqual(g2.edge_set(), g.edge_set())
        self.assertEqual(chains, {chain["id"]: members})
        self.assertEqual(g2.get_atom(chain["id"])["content"],
                         chain["content"])

    def test_edges_table_shape(self):
        atoms = fixture_atoms()
        g = build_graph(InMemoryAtomStore(atoms))
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "graph.db")
            save(g, db)
            conn = sqlite3.connect(db)
            cols = [r[1] for r in conn.execute("PRAGMA table_info(edges)")]
            chain_cols = [r[1] for r in
                          conn.execute("PRAGMA table_info(chains)")]
            rows = conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
            conn.close()
        self.assertEqual(cols, ["from_atom", "to_atom", "relation",
                                "created_at"])
        self.assertEqual(chain_cols, ["chain_id", "members", "created_at"])
        self.assertEqual(rows, len(g.edges()))


class TestAtomContract(unittest.TestCase):
    def test_stable_id_minting(self):
        self.assertEqual(mint_atom_id("hello"), mint_atom_id("hello"))
        self.assertTrue(mint_atom_id("hello").startswith("atom_"))
        self.assertEqual(len(mint_atom_id("hello")), 5 + 16)

    def test_validation_rejects_bad_hash_and_missing_fields(self):
        good = atom("ok", "fix.txt")
        bad = dict(good, content_hash="0" * 64)
        with self.assertRaises(ValueError):
            InMemoryAtomStore([bad])
        bad2 = dict(good)
        del bad2["source_path"]
        with self.assertRaises(ValueError):
            InMemoryAtomStore([bad2])


class TestCLI(unittest.TestCase):
    def test_cli_build_neighbors_path_chain(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        atoms = fixture_atoms()
        with tempfile.TemporaryDirectory() as tmp:
            jsonl = os.path.join(tmp, "atoms.jsonl")
            with open(jsonl, "w", encoding="utf-8") as fh:
                for a in atoms:
                    fh.write(json.dumps(a, sort_keys=True) + "\n")
            db = os.path.join(tmp, "graph.db")
            env = dict(os.environ, PYTHONPATH=root)
            def run(*argv):
                return subprocess.run(
                    [sys.executable, "-m", "graph_engine.cli", "--db", db,
                     *argv],
                    capture_output=True, text=True, cwd=root, env=env)
            r = run("build", jsonl)
            self.assertEqual(r.returncode, 0, r.stderr)
            summary = json.loads(r.stdout)
            self.assertEqual(summary["atoms"], len(atoms))
            self.assertGreater(summary["edges"], 0)
            first = sorted(a["id"] for a in atoms)[0]
            r = run("neighbors", first)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIsInstance(json.loads(r.stdout), list)
            members = sorted(a["id"] for a in atoms[:2])
            r = run("path", members[0], members[1])
            self.assertEqual(r.returncode, 0, r.stderr)
            r = run("chain", *members)
            self.assertEqual(r.returncode, 0, r.stderr)
            chain = json.loads(r.stdout)
            self.assertEqual(chain["id"], chain_id(members))
            self.assertEqual(chain["atom_type"], "chain")


if __name__ == "__main__":
    unittest.main()
