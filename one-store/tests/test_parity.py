#!/usr/bin/env python3
"""Parity tests: the one-store copies of near_dup / entities and the
atom/ledger helpers must behave identically to the dual-db originals.

These tests import ``dual-db/`` READ-ONLY (for comparison only) and
never write to it. They prove the migration changed the file layout,
not the rules.
"""

import importlib.util
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import one_store


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_ONE_STORE = Path(__file__).resolve().parent.parent
# dual-db is a SIBLING subproject in this repository. This used to be a
# hardcoded ~/workspace/github-apex-core/dual-db, i.e. a path that only
# exists on the machine it was written on, so the module failed to
# import anywhere else (audit finding 4.3).
_DUAL_DB = _ONE_STORE.parent / "dual-db"

if (_DUAL_DB / "near_dup.py").is_file():
    os_near_dup = _load("os_near_dup", _ONE_STORE / "near_dup.py")
    db_near_dup = _load("db_near_dup", _DUAL_DB / "near_dup.py")
    os_entities = _load("os_entities", _ONE_STORE / "entities.py")
    db_entities = _load("db_entities", _DUAL_DB / "entities.py")
else:  # pragma: no cover - checkout without the sibling subproject
    os_near_dup = db_near_dup = os_entities = db_entities = None

SIBLING_PRESENT = db_near_dup is not None
NEEDS_SIBLING = unittest.skipUnless(
    SIBLING_PRESENT, "dual-db sibling subproject not present")

RUN_DIR = Path.home() / "workspace" / "goals" / "agios-v1-core-build" / \
    "hidden_files" / "processing-run-2026-12-01"
ATOMS_JSONL = RUN_DIR / "atoms.jsonl"
NEEDS_ATOMS = unittest.skipUnless(
    ATOMS_JSONL.is_file(),
    "atom sample fixture not present at %s (machine-local input, not "
    "repository content)" % ATOMS_JSONL)


def load_sample(n=300, seed=7):
    with open(ATOMS_JSONL, encoding="utf-8") as fh:
        atoms = [json.loads(line) for line in fh]
    random.seed(seed)
    return random.sample(atoms, n)


@NEEDS_SIBLING
class ParityCase(unittest.TestCase):
    @NEEDS_ATOMS
    def test_simhash_identical_on_corpus_sample(self):
        for a in load_sample():
            self.assertEqual(
                os_near_dup.simhash64(a["content"]),
                db_near_dup.simhash64(a["content"]),
                msg=a["id"])

    def test_near_dup_helpers_identical(self):
        texts = [
            "The XOVEI router scores atoms for routing decisions.",
            "The XOVEI router scores atoms for routing decisions!",
            "Completely different gardening notes about tomato plants.",
            "",
            "one two three",
            "one two three four five six seven eight nine ten eleven",
        ]
        for t in texts:
            self.assertEqual(os_near_dup.normalised_hash(t),
                             db_near_dup.normalised_hash(t))
            self.assertEqual(os_near_dup.word_shingles(t),
                             db_near_dup.word_shingles(t))
            self.assertEqual(os_near_dup.simhash_bands(
                os_near_dup.simhash64(t)),
                db_near_dup.simhash_bands(db_near_dup.simhash64(t)))
        for a, b in zip(texts, texts[1:]):
            self.assertEqual(
                os_near_dup.jaccard(os_near_dup.word_shingles(a),
                                    os_near_dup.word_shingles(b)),
                db_near_dup.jaccard(db_near_dup.word_shingles(a),
                                    db_near_dup.word_shingles(b)))
            self.assertEqual(
                os_near_dup.hamming_distance(os_near_dup.simhash64(a),
                                             os_near_dup.simhash64(b)),
                db_near_dup.hamming_distance(db_near_dup.simhash64(a),
                                             db_near_dup.simhash64(b)))

    def test_entity_identity_identical(self):
        for name in ["XOVEI Router", "xovei router", "XOVEI  router",
                     "Tri-Ladderal", "  AGIOS  ", "R. Saucier"]:
            self.assertEqual(os_entities.entity_id(name),
                             db_entities.entity_id(name))
            self.assertEqual(os_entities.normalize_entity_name(name),
                             db_entities.normalize_entity_name(name))
        self.assertEqual(os_entities.ENTITY_NAMESPACE,
                         db_entities.ENTITY_NAMESPACE)

    def test_find_candidates_and_assess_identical(self):
        """The one-store find_candidates (stored index rows, batched)
        must return the same candidates, scores, and decisions as
        the dual-db version (recomputed from content)."""
        import sqlite3
        texts = [
            "The XOVEI router scores each atom for capability and "
            "performance and health and availability and track record "
            "and risk before deciding whether to route the proposal "
            "to a worker or hold it for review by a human operator.",
            "The XOVEI router scores each atom for capability and "
            "performance and health and availability and track record "
            "and risk before deciding whether to route the proposal "
            "to a worker or hold it for review by a human operator!",
            "The XOVEI router scores each atom for capability and "
            "performance and resilience and availability and track "
            "record and risk before deciding whether to route the "
            "proposal to a worker or hold it for review by a human.",
            "Completely different gardening notes about tomato plants "
            "and soil pH levels for the summer vegetable garden beds.",
        ]
        atoms = []
        for i, t in enumerate(texts):
            atoms.append(one_store.make_atom(
                t, "text", "/s/p.md", "d" * 64, "run-parity",
                "2026-12-02T00:00:00Z"))
        conns = {}
        for label, mod in (("os", os_near_dup), ("db", db_near_dup)):
            conn = sqlite3.connect(":memory:")
            conn.row_factory = sqlite3.Row
            conn.executescript(
                "CREATE TABLE atoms(id TEXT PRIMARY KEY, content TEXT,"
                " norm_hash TEXT);"
                "CREATE TABLE atom_shingles(atom_id TEXT, shingle TEXT,"
                " PRIMARY KEY(atom_id, shingle));"
                "CREATE TABLE atom_simhash(atom_id TEXT PRIMARY KEY,"
                " simhash INTEGER, b0 INTEGER, b1 INTEGER, b2 INTEGER,"
                " b3 INTEGER);")
            for a in atoms:
                conn.execute(
                    "INSERT INTO atoms(id, content, norm_hash) VALUES"
                    "(?, ?, ?)",
                    (a["id"], a["content"],
                     mod.normalised_hash(a["content"])))
                mod.index_atom(conn, a["id"], a["content"])
            conns[label] = conn
        probe = one_store.make_atom(
            "The XOVEI router scores each atom for capability and "
            "performance and health and availability and track record "
            "and risk before deciding whether to route the proposal "
            "to a worker or hold it for review by a human operator "
            "who checks the scores every day.",
            "text", "/s/p.md", "d" * 64, "run-parity",
            "2026-12-02T00:00:00Z")
        results = {}
        for label, mod in (("os", os_near_dup), ("db", db_near_dup)):
            conn = conns[label]
            conn.execute(
                "INSERT INTO atoms(id, content, norm_hash) VALUES(?, ?, ?)",
                (probe["id"], probe["content"],
                 mod.normalised_hash(probe["content"])))
            mod.index_atom(conn, probe["id"], probe["content"])
            cands = mod.find_candidates(
                conn, probe["id"], probe["content"])
            decision = mod.assess_near_dup(
                conn, probe["id"], probe["content"])
            # The dual-db version iterates a set, so tied candidates
            # (equal Jaccard, equal Hamming) come back in arbitrary
            # order; compare order-insensitively, and compare the
            # picked candidate's SCORES rather than its id.
            results[label] = (
                sorted(cands, key=lambda c: c["atom_id"]),
                decision["decision"],
                (decision["candidate"]["jaccard"],
                 decision["candidate"]["hamming"])
                if decision["candidate"] else None)
        self.assertEqual(results["os"], results["db"])

    @NEEDS_ATOMS
    def test_atom_id_and_hash_rules_identical(self):
        for a in load_sample(100, seed=11):
            self.assertEqual(one_store.atom_id_for(a["content"]),
                             "atom_" + a["content_hash"][:16])
            self.assertEqual(one_store.content_hash_for(a["content"]),
                             a["content_hash"])
            self.assertEqual(one_store.atom_id_for(a["content"]), a["id"])
        # Canonical text: whitespace collapse, including newlines.
        self.assertEqual(
            one_store.canonical_text("  a\n\n b\t c  "), "a b c")
        self.assertEqual(one_store.atom_id_for("a b c"),
                         one_store.atom_id_for("  a\n\n b\t c  "))

    @unittest.skipUnless((RUN_DIR / "db" / "continuity.db").is_file(),
                         "pair continuity.db fixture not present")
    def test_ledger_envelope_identical(self):
        # Recompute a hash with the one-store helpers over a dual-db
        # event shape and confirm the formula matches: same canonical
        # JSON, same sha256.
        event = {"id": "evt_test", "seq": 1, "ts": "2026-12-01T00:00:00Z",
                 "kind": "atom_stored",
                 "payload": {"atom_id": "atom_abc", "run_id": "r1"},
                 "prev_hash": "GENESIS"}
        digest = one_store.sha256_hex(
            one_store.canonical_json(event).encode("utf-8"))
        import hashlib
        expect = hashlib.sha256(json.dumps(
            event, sort_keys=True, separators=(",", ":"),
            ensure_ascii=False).encode("utf-8")).hexdigest()
        self.assertEqual(digest, expect)
        # And verify the pair's real head hash recomputes under the
        # one-store verify_chain — on a temp COPY of the pair's
        # continuity.db (the pair itself is never opened for writing).
        with tempfile.TemporaryDirectory(prefix="parity-pair-") as tmp:
            import shutil
            copy = str(Path(tmp) / "continuity.db")
            shutil.copyfile(str(RUN_DIR / "db" / "continuity.db"), copy)
            chain = one_store.verify_chain(copy)
        self.assertTrue(chain["valid"])
        self.assertEqual(chain["events"], 7617)
        self.assertEqual(
            chain["head"],
            "0cdaad1cb42cc23e29814038b655ed2b98aa8e59e3a9687571b3a41eee89bb5d")


if __name__ == "__main__":
    unittest.main()
