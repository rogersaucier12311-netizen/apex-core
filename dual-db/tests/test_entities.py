#!/usr/bin/env python3
"""Tests for stable entity identity (F1): uuid5 of the normalised name.

Covers:
  * determinism — the same normalised name always yields the same id,
    on every call;
  * different names yield different ids;
  * normalisation variants (case, spacing, surrounding punctuation,
    Unicode NFC) collapse to one id;
  * the store round-trip: mentions recorded per atom, atoms listed per
    entity, re-recording is a no-op, unknown atoms are refused.

Stdlib only. Run from ~/workspace/github-apex-core/dual-db:
    python3 -m unittest discover -s tests -v
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import dual_db
import entities
from dual_db import initialize, paths_for
from entities import (
    ENTITY_NAMESPACE,
    entity_id,
    normalize_entity_name,
    record_entity_mention,
)


class DeterminismTest(unittest.TestCase):
    def test_same_name_same_id(self):
        self.assertEqual(entity_id("XOVEI Router"), entity_id("XOVEI Router"))
        self.assertEqual(entity_id("XOVEI Router"),
                         entity_id("xovei  router"))
        self.assertEqual(entity_id("XOVEI Router"),
                         entity_id("  XOVEI Router. "))
        self.assertEqual(entity_id("XOVEI Router"),
                         entity_id("XOVEI ROUTER"))

    def test_different_names_different_ids(self):
        self.assertNotEqual(entity_id("XOVEI Router"), entity_id("VEVO Router"))
        self.assertNotEqual(entity_id("XOVEI Router"), entity_id("XOVEI"))
        self.assertNotEqual(entity_id("Roger Saucier"), entity_id("Roger"))

    def test_id_shape_and_namespace(self):
        eid = entity_id("XOVEI Router")
        self.assertTrue(eid.startswith("ent_"))
        self.assertEqual(len(eid), 4 + 32)
        # The id is uuid5(namespace, normalised name), nothing else.
        import uuid
        self.assertEqual(
            eid,
            "ent_" + uuid.uuid5(ENTITY_NAMESPACE, "xovei router").hex)

    def test_nfc_normalisation(self):
        self.assertEqual(entity_id("cafe\u0301"), entity_id("caf\u00e9"))

    def test_empty_name_has_no_identity(self):
        for bad in ("", "   ", "...", "((()))"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                entity_id(bad)
        with self.assertRaises(TypeError):
            normalize_entity_name(None)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="entity-test-")
        self.dir = Path(self.tmp.name) / "dbs"
        self.lib, self.cont = paths_for(self.dir)
        initialize(self.lib, self.cont)
        self.conn = dual_db.connect(self.lib)
        self.conn.execute(
            "INSERT INTO atoms(id, content, content_hash, atom_type,"
            " source_path, source_sha256, run_id, extracted_at,"
            " extractor_version, confidence, norm_hash, status)"
            " VALUES('atom_aaaaaaaaaaaaaaaa', 'XOVEI routes atoms', ?,"
            " 'text', 's.md', ?, 'r', '2026-12-02T00:00:00Z',"
            " 'extractor/1.1', 1.0, 'n', 'active')",
            ("f" * 64, "a" * 64))
        self.conn.execute(
            "INSERT INTO atoms(id, content, content_hash, atom_type,"
            " source_path, source_sha256, run_id, extracted_at,"
            " extractor_version, confidence, norm_hash, status)"
            " VALUES('atom_bbbbbbbbbbbbbbbb', 'XOVEI scores candidates', ?,"
            " 'text', 's.md', ?, 'r', '2026-12-02T00:00:00Z',"
            " 'extractor/1.1', 1.0, 'n', 'active')",
            ("f" * 64, "a" * 64))
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_mention_roundtrip_and_variant_spelling(self):
        first = record_entity_mention(self.conn, "atom_aaaaaaaaaaaaaaaa",
                                      "XOVEI Router")
        # A different spelling of the same entity, in another atom, is
        # the SAME entity id; the mention keeps its own wording.
        second = record_entity_mention(self.conn, "atom_bbbbbbbbbbbbbbbb",
                                       "xovei router",
                                       mention="xovei router")
        self.assertEqual(first["entity_id"], second["entity_id"])
        self.assertEqual(first["normalised_name"], "xovei router")
        self.assertEqual(
            entities.entities_for_atom(self.conn, "atom_aaaaaaaaaaaaaaaa")[0]
            ["entity_id"], first["entity_id"])
        atoms = entities.atoms_for_entity(self.conn, first["entity_id"])
        self.assertEqual({a["atom_id"] for a in atoms},
                         {"atom_aaaaaaaaaaaaaaaa", "atom_bbbbbbbbbbbbbbbb"})

    def test_rerecord_is_noop(self):
        record_entity_mention(self.conn, "atom_aaaaaaaaaaaaaaaa",
                              "XOVEI Router")
        record_entity_mention(self.conn, "atom_aaaaaaaaaaaaaaaa",
                              "XOVEI Router")
        rows = entities.entities_for_atom(self.conn, "atom_aaaaaaaaaaaaaaaa")
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(entities.list_entities(self.conn)), 1)

    def test_unknown_atom_refused(self):
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            record_entity_mention(self.conn, "atom_missing", "XOVEI Router")

    def test_first_seen_spelling_is_display_name(self):
        record_entity_mention(self.conn, "atom_aaaaaaaaaaaaaaaa",
                              "xovei router")
        record_entity_mention(self.conn, "atom_bbbbbbbbbbbbbbbb",
                              "XOVEI Router")
        listed = entities.list_entities(self.conn)
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["name"], "xovei router")
        self.assertEqual(listed[0]["mentions"], 2)


if __name__ == "__main__":
    unittest.main()
