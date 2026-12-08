#!/usr/bin/env python3
"""Tests for ``graph_engine.cli build --store`` (Dec 8, 2026, W4 lane).

Proves: building a graph from a one-store SQLite file gives the
same graph (same atoms, edges, relations, components) as building
from the JSONL file the store was built from; and the CLI rejects
missing / conflicting inputs with a non-zero exit.

The ``--store`` read is a small local SQLite query over the store's
``atoms`` table (see ``graph_engine.cli._load_store_from_one_store``),
not an import of the one-store module — these tests import
``one_store`` only to BUILD the fixture store, the way the CLI
under test never does.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, str(Path.home() / "workspace" / "github-apex-core"
                       / "one-store"))

import one_store
from graph_engine.persistence import load as load_graph

ROOT = os.path.join(os.path.dirname(__file__), "..")

# /tmp is a 512 MB tmpfs on this VM — keep test temp dirs on the
# workspace disk (same pattern as the one-store suite).
TEST_TMP_ROOT = Path.home() / "workspace" / ".one-store-test-tmp"
TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)


def fixture_atoms():
    """One atom set, used for BOTH input paths: the same dicts go
    into the JSONL file and into the one-store file, so the two
    builds must agree exactly.

    The set exercises the linking rules: same-source chains (three
    atoms in doc1, two in doc2) and a verbatim id reference (the
    doc4 atom mentions the first atom). There is no duplicate pair
    here: one-store ids are content-derived, so same-content /
    different-id atoms cannot exist in a store (that rule is covered
    by the engine's own tests).
    """
    base = [
        ("alpha one", "doc1.txt", "a" * 64),
        ("beta two", "doc1.txt", "a" * 64),
        ("gamma three", "doc1.txt", "a" * 64),
        ("delta four", "doc2.txt", "b" * 64),
        ("epsilon five", "doc2.txt", "b" * 64),
    ]
    atoms = [one_store.make_atom(content, "note", path, sha, "test-run",
                                 "2026-12-01T00:00:00Z")
             for content, path, sha in base]
    atoms.append(one_store.make_atom(
        "see %s for the start" % atoms[0]["id"], "note", "doc4.txt",
        "d" * 64, "test-run", "2026-12-01T00:00:00Z"))
    return atoms


class TestStoreInput(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(
            prefix="ge-store-", dir=str(TEST_TMP_ROOT))
        self.dir = Path(self.tmp.name)
        self.atoms = fixture_atoms()
        self.jsonl = str(self.dir / "atoms.jsonl")
        with open(self.jsonl, "w", encoding="utf-8") as fh:
            for a in self.atoms:
                fh.write(json.dumps(a, sort_keys=True) + "\n")
        self.store_db = str(self.dir / "agios_store.db")
        one_store.ingest_file(self.jsonl, self.store_db)

    def tearDown(self):
        self.tmp.cleanup()

    def _run_cli(self, *argv):
        env = dict(os.environ, PYTHONPATH=ROOT)
        return subprocess.run(
            [sys.executable, "-m", "graph_engine.cli", *argv],
            capture_output=True, text=True, cwd=ROOT, env=env)

    def test_store_build_equals_jsonl_build(self):
        db_jsonl = str(self.dir / "graph_jsonl.db")
        db_store = str(self.dir / "graph_store.db")
        r1 = self._run_cli("--db", db_jsonl, "build", self.jsonl)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        r2 = self._run_cli("--db", db_store, "build", "--store",
                           self.store_db)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        s1 = json.loads(r1.stdout)
        s2 = json.loads(r2.stdout)
        for field in ("atoms", "edges", "by_relation", "components"):
            self.assertEqual(s1[field], s2[field], field)
        self.assertEqual(s1["input"]["kind"], "jsonl")
        self.assertEqual(s2["input"]["kind"], "one-store")
        self.assertEqual(s1["atoms"], len(self.atoms))
        self.assertGreater(s1["edges"], 0)
        # The saved graphs agree edge for edge, not just in count.
        g1, _ = load_graph(db_jsonl)
        g2, _ = load_graph(db_store)
        self.assertEqual(sorted(g1.edges()), sorted(g2.edges()))
        self.assertEqual(sorted(g1.atom_ids()), sorted(g2.atom_ids()))

    def test_build_rejects_both_inputs(self):
        r = self._run_cli("--db", str(self.dir / "g.db"), "build",
                          self.jsonl, "--store", self.store_db)
        self.assertNotEqual(r.returncode, 0)

    def test_build_rejects_no_input(self):
        r = self._run_cli("--db", str(self.dir / "g.db"), "build")
        self.assertNotEqual(r.returncode, 0)

    def test_build_rejects_missing_store(self):
        r = self._run_cli("--db", str(self.dir / "g.db"), "build",
                          "--store", str(self.dir / "no-such.db"))
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
