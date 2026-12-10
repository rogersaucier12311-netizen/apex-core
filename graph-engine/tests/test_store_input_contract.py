"""Contract tests for loss-aware one-store graph ingestion."""
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "one-store"))

import one_store
from graph_engine.linking import build_graph
from graph_engine.store_input import load_one_store, OneStoreAdapterError
from graph_engine.persistence import save, load

class TestOneStoreContractInput(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ge-contract-")
        self.root = Path(self.tmp.name)
        self.jsonl = self.root / "atoms.jsonl"
        self.db = self.root / "agios_store.db"
        sha = "a" * 64
        atoms = [
            one_store.make_atom("first evidence", "note", "source.md", sha,
                "run-1", "2026-12-01T00:00:00Z", source_offset=10,
                extractor_version="extractor/test", confidence=0.91),
            one_store.make_atom("second evidence", "note", "source.md", sha,
                "run-1", "2026-12-01T00:00:01Z", source_offset=10,
                extractor_version="extractor/test", confidence=0.82),
            one_store.make_atom("unknown position", "note", "source.md", sha,
                "run-1", "2026-12-01T00:00:02Z", source_offset=None,
                supersedes=None, extractor_version="extractor/test",
                confidence=0.75),
        ]
        atoms.append(one_store.make_atom(
            "different source same path", "note", "source.md", "b" * 64,
            "run-2", "2026-12-01T00:00:03Z", source_offset=15,
            extractor_version="extractor/test", confidence=0.7))
        with self.jsonl.open("w", encoding="utf-8") as fh:
            for atom in atoms:
                fh.write(json.dumps(atom, sort_keys=True) + "\n")
        one_store.ingest_file(str(self.jsonl), str(self.db))
        self.atoms = atoms
        with sqlite3.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO links(from_atom,to_atom,relation,created_at) "
                "VALUES(?,?,?,?)",
                (atoms[1]["id"], atoms[0]["id"], "contradicts",
                 "2026-12-01T00:00:03Z"))
            conn.commit()

    def tearDown(self):
        self.tmp.cleanup()

    def test_preserves_lifecycle_and_extractor_metadata(self):
        before = hashlib.sha256(self.db.read_bytes()).hexdigest()
        store, links = load_one_store(str(self.db))
        after = hashlib.sha256(self.db.read_bytes()).hexdigest()
        self.assertEqual(before, after)
        atom = store.get_atom(self.atoms[1]["id"])
        self.assertEqual(atom["extractor_version"], "extractor/test")
        self.assertEqual(atom["confidence"], 0.82)
        self.assertEqual(atom["status"], "active")
        self.assertIn("first_seen", atom["_source_metadata"])
        self.assertEqual(atom["_store_metadata"]["schema_version"], "onestore-1")
        self.assertEqual(atom["_store_metadata"]["relation_map_version"],
                         "agios-one-store-link-map/1")
        self.assertEqual(len(links), 1)
        self.assertEqual(atom["_canonical_links"][0]["origin"], "one_store.links")

    def test_next_in_source_is_offset_ordered_and_null_is_not_guessed(self):
        store, links = load_one_store(str(self.db))
        graph = build_graph(store)
        a, b, c, d = [atom["id"] for atom in self.atoms]
        ordered_tie = sorted([a, b])
        self.assertTrue(graph.has_edge(
            ordered_tie[0], ordered_tie[1], "next_in_source"))
        self.assertFalse(graph.has_edge(b, c, "next_in_source"))
        self.assertFalse(graph.has_edge(c, a, "next_in_source"))
        self.assertFalse(graph.has_edge(a, d, "next_in_source"))
        same_source_edges = graph.edges("same_source")
        self.assertEqual(len(same_source_edges), 2)
        self.assertTrue(all(
            graph.get_atom(frm)["_source_metadata"] ==
            graph.get_atom(to)["_source_metadata"]
            for frm, to, _relation in same_source_edges
        ))

    def test_unknown_schema_version_fails_closed(self):
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE schema_meta SET value=? WHERE key=?",
                         ("onestore-999", "schema_version"))
            conn.commit()
        with self.assertRaises(OneStoreAdapterError):
            load_one_store(str(self.db))

    def test_orphan_link_fails_closed(self):
        with sqlite3.connect(self.db) as conn:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute(
                "INSERT INTO links(from_atom,to_atom,relation,created_at) "
                "VALUES(?,?,?,?)",
                (self.atoms[0]["id"], "atom_missing000000", "related",
                 "2026-12-01T00:00:05Z"))
            conn.commit()
        with self.assertRaises(OneStoreAdapterError):
            load_one_store(str(self.db))
    def test_unknown_canonical_relation_fails_closed(self):
        with sqlite3.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO links(from_atom,to_atom,relation,created_at) "
                "VALUES(?,?,?,?)",
                (self.atoms[0]["id"], self.atoms[1]["id"], "unregistered_relation",
                 "2026-12-01T00:00:04Z"))
            conn.commit()
        with self.assertRaises(OneStoreAdapterError):
            load_one_store(str(self.db))

    def test_edge_provenance_roundtrips_as_first_class_records(self):
        store, links = load_one_store(str(self.db))
        graph = build_graph(store)
        link = links[0]
        graph.add_edge(link["from_atom"], link["to_atom"], link["relation"],
            provenance={
                "assertion_type": "source_stated",
                "origin": link["origin"],
                "method_version": "agios-one-store-link-map/1",
                "evidence": {"created_at": link["created_at"],
                             "source_relation": link["source_relation"]},
                "confidence": None,
                "validation_state": "unreviewed",
            })
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "graph.db")
            save(graph, path)
            restored, _chains = load(path)
        records = restored.edge_provenance(
            link["from_atom"], link["to_atom"], link["relation"])
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["assertion_type"], "source_stated")
        self.assertEqual(records[0]["evidence"]["source_relation"], "contradicts")
    def test_canonical_typed_links_are_importable(self):
        store, links = load_one_store(str(self.db))
        graph = build_graph(store)
        for link in links:
            graph.add_edge(link["from_atom"], link["to_atom"], link["relation"])
        self.assertTrue(graph.has_edge(
            self.atoms[1]["id"], self.atoms[0]["id"], "contradicts"))

if __name__ == "__main__":
    unittest.main()
