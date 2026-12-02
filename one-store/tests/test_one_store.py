#!/usr/bin/env python3
"""Tests for one_store.py — core store behaviour.

Covers: init/version stamp, ingest + readback round-trip, idempotent
re-ingest, ledger verify + tamper detection, failed-batch rollback,
FK enforcement (ghost link, ghost source at commit, delete of an
indexed atom, and the FKs-OFF control on a scratch copy), contract
rejection (strict, no exemptions — pre-gate atoms are rejected),
links, supersedes append-only, human review actions, FTS search,
near-dup auto-merge / flag flows, entities, list-by-version / review
queue, backup restore check, and the CLI end to end.

Run:  python3 -m unittest discover -s tests -v
from ~/workspace/github-apex-core/one-store/
"""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import one_store
from one_store import IngestError, NotFoundError, OneStoreError

SHA_A = "a" * 64
SHA_B = "b" * 64
SHA_C = "c" * 64


def atom(content, atom_type="text", source_path="/s/a.md", source_sha256=SHA_A,
         run_id="run-test", extracted_at="2026-12-02T00:00:00Z", **kw):
    return one_store.make_atom(content, atom_type, source_path,
                               source_sha256, run_id, extracted_at, **kw)


def write_jsonl(path, atoms):
    with open(path, "w", encoding="utf-8") as fh:
        for a in atoms:
            fh.write(json.dumps(a) + "\n")


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="onestore-test-")
        self.dir = Path(self.tmp.name)
        self.db = str(self.dir / "agios_store.db")
        self.jsonl = str(self.dir / "atoms.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def ingest(self, atoms, **kw):
        write_jsonl(self.jsonl, atoms)
        return one_store.ingest_file(self.jsonl, self.db, **kw)

    # -- init / schema -------------------------------------------------
    def test_init_stamps_version_and_creates_tables(self):
        one_store.initialize(self.db)
        self.assertEqual(one_store.schema_version(self.db), "onestore-1")
        self.assertEqual(one_store.migration_history(self.db), [])
        conn = one_store.connect(self.db)
        try:
            tables = {r["name"] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}
            for t in ("atoms", "sources", "events", "links",
                      "atom_shingles", "atom_simhash", "entities",
                      "atom_entities", "schema_meta", "migration_history"):
                self.assertIn(t, tables)
            self.assertEqual(
                conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(
                conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        finally:
            conn.close()

    # -- ingest + readback ---------------------------------------------
    def test_ingest_then_readback_roundtrip(self):
        a1 = atom("The XOVEI router scores atoms for routing decisions.")
        a2 = atom("A second atom about the Tri-Ladderal binding spec.",
                  "SPECIFICATION", "/s/b.md", SHA_B)
        a3 = atom("A defensive atom, quoted from a source.",
                  source_sha256=SHA_C, defensive=True, reason="quoted")
        s = self.ingest([a1, a2, a3])
        self.assertEqual(s["stored_new"], 3)
        self.assertEqual(s["skipped_duplicate"], 0)
        rb = one_store.readback(a1["id"], self.db)
        self.assertEqual(rb["atom"]["id"], a1["id"])
        self.assertEqual(rb["atom"]["content"], a1["content"])
        self.assertEqual(rb["atom"]["content_hash"], a1["content_hash"])
        self.assertEqual(rb["atom"]["atom_type"], "text")
        self.assertEqual(rb["atom"]["extractor_version"], "extractor/1.1")
        self.assertEqual(rb["atom"]["confidence"], 1.0)
        self.assertEqual(rb["atom"]["quality"],
                         {"defensive": False, "reason": None})
        self.assertEqual(len(rb["sources"]), 1)
        self.assertEqual(rb["sources"][0]["atom_count"], 1)
        kinds = [e["kind"] for e in rb["events"]]
        self.assertIn("atom_stored", kinds)
        self.assertIn("ingest", kinds)
        self.assertEqual(rb["links"], {"outgoing": [], "incoming": []})
        self.assertEqual(rb["supersedes"], None)
        self.assertEqual(rb["superseded_by"], [])
        rb3 = one_store.readback(a3["id"], self.db)
        self.assertEqual(rb3["atom"]["quality"],
                         {"defensive": True, "reason": "quoted"})
        # Unknown id -> atom None, no exception.
        self.assertIsNone(
            one_store.readback("atom_0000000000000000", self.db)["atom"])

    def test_reingest_adds_zero_rows(self):
        a1 = atom("First atom.")
        a2 = atom("Second atom.", "/s/b.md", SHA_B)
        self.ingest([a1, a2])
        s = self.ingest([a1, a2])
        self.assertEqual(s["stored_new"], 0)
        self.assertEqual(s["skipped_duplicate"], 2)
        st = one_store.stats(self.db)
        self.assertEqual(st["atoms"], 2)
        self.assertEqual(st["fts_rows"], 2)
        conn = one_store.connect(self.db)
        try:
            total = conn.execute(
                "SELECT SUM(atom_count) FROM sources").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(total, 2)
        # Same content under a different run_id still dedups.
        a1b = dict(a1, run_id="run-other")
        s = self.ingest([a1b])
        self.assertEqual(s["stored_new"], 0)

    # -- ledger ----------------------------------------------------------
    def test_ledger_verifies_and_tamper_detected(self):
        a1 = atom("First atom.")
        a2 = atom("Second atom.", "/s/b.md", SHA_B)
        self.ingest([a1, a2])
        chain = one_store.verify_chain(self.db)
        self.assertTrue(chain["valid"])
        self.assertEqual(chain["events"], 3)  # 2 atom_stored + 1 ingest
        self.assertIsNone(chain["failed_seq"])
        conn = one_store.connect(self.db)
        try:
            conn.execute(
                "UPDATE events SET payload = ? WHERE seq = 2",
                (json.dumps({"atom_id": "atom_tampered"}),))
            conn.commit()
        finally:
            conn.close()
        chain = one_store.verify_chain(self.db)
        self.assertFalse(chain["valid"])
        self.assertEqual(chain["failed_seq"], 2)

    def test_failed_batch_rolls_back(self):
        a1 = atom("Good atom.")
        bad = atom("Bad atom.")
        bad["content_hash"] = "0" * 64
        with self.assertRaises(IngestError):
            self.ingest([a1, bad])
        st = one_store.stats(self.db)
        self.assertEqual(st["atoms"], 0)
        self.assertEqual(st["events"], 0)
        self.assertEqual(st["sources"], 0)
        # Store still usable after the failure.
        self.ingest([a1])
        self.assertEqual(one_store.stats(self.db)["atoms"], 1)

    # -- FK enforcement --------------------------------------------------
    def test_fk_enforcement(self):
        a1 = atom("First atom.")
        self.ingest([a1])
        conn = one_store.connect(self.db)
        try:
            # (a) foreign_key_check is empty on a good store.
            self.assertEqual(
                conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            # (b1) ghost link endpoint fails.
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO links(from_atom, to_atom, relation,"
                    " created_at) VALUES(?, ?, 'related', ?)",
                    (a1["id"], "atom_0000000000000000", one_store.now_iso()))
            conn.rollback()
            # (b2) atom naming a source with no row fails at COMMIT
            # (the sources FK is DEFERRABLE INITIALLY DEFERRED).
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO atoms(id, content, content_hash, atom_type,"
                " source_path, source_sha256, run_id, extracted_at)"
                " VALUES('atom_0000000000000001', 'probe', ?, 'text',"
                " '/no/such/source.md', ?, 'probe-run', ?)",
                (one_store.content_hash_for("probe"), "0" * 64,
                 one_store.now_iso()))
            with self.assertRaises(sqlite3.IntegrityError):
                conn.commit()
            conn.rollback()
            self.assertIsNone(
                one_store.readback("atom_0000000000000001", self.db)["atom"])
            # (b3) deleting an atom that has a shingle row fails.
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM atoms WHERE id = ?", (a1["id"],))
            conn.rollback()
            # (b4) supersedes pointing at a ghost fails (immediate FK).
            bad = atom("Correction atom.", supersedes="atom_0000000000000000")
            with self.assertRaises(IngestError):
                self.ingest([bad])
        finally:
            conn.close()
        # (c) control: with foreign_keys=OFF on a scratch copy the
        # ghost link succeeds — proving the pragma is the guard.
        scratch = str(self.dir / "scratch.db")
        import shutil
        shutil.copyfile(self.db, scratch)
        off = sqlite3.connect(scratch)
        try:
            off.execute("PRAGMA foreign_keys=OFF")
            off.execute(
                "INSERT INTO links(from_atom, to_atom, relation, created_at)"
                " VALUES(?, ?, 'related', ?)",
                (a1["id"], "atom_0000000000000000", one_store.now_iso()))
            off.commit()
            n = off.execute("SELECT COUNT(*) FROM links").fetchone()[0]
            self.assertEqual(n, 1)
        finally:
            off.close()

    def test_add_link_rejects_unknown_endpoint(self):
        a1 = atom("First atom.")
        self.ingest([a1])
        with self.assertRaises(NotFoundError):
            one_store.add_link(self.db, a1["id"],
                               "atom_0000000000000000", "related")

    # -- contract ---------------------------------------------------------
    def test_contract_violations_rejected_strict(self):
        good = atom("Good atom.")
        variants = []
        v = dict(good, id="atom_0000000000000000")
        variants.append(v)  # wrong id
        v = dict(good, content_hash="0" * 64)
        variants.append(v)  # wrong hash
        v = dict(good)
        del v["extractor_version"]
        variants.append(v)  # missing version (strict mode)
        v = dict(good)
        del v["confidence"]
        variants.append(v)  # missing confidence (strict mode)
        v = dict(good, confidence=1.5)
        variants.append(v)  # confidence out of range
        v = dict(good, quality={"defensive": "yes", "reason": None})
        variants.append(v)  # non-bool defensive
        v = dict(good, source_offset="3")
        variants.append(v)  # string offset
        v = dict(good, source_sha256="xyz")
        variants.append(v)  # bad sha
        v = dict(good, extracted_at="not-a-date")
        variants.append(v)  # bad timestamp
        v = dict(good)
        del v["content"]
        variants.append(v)  # missing field
        for bad in variants:
            with self.assertRaises(IngestError, msg=str(bad)[:80]):
                self.ingest([bad])
            self.assertEqual(one_store.stats(self.db)["atoms"], 0)

    def test_pregate_atoms_rejected_no_exemption(self):
        # Q1 ruling (2026-12-02): pre-gate atoms carry no
        # extractor_version / confidence and are REJECTED — there is
        # no exemption, no allow_legacy flag anywhere in this module.
        legacy = atom("Pre-gate atom, no version stamped.")
        del legacy["extractor_version"]
        del legacy["confidence"]
        with self.assertRaises(IngestError):
            self.ingest([legacy])
        self.assertEqual(one_store.stats(self.db)["atoms"], 0)
        self.assertFalse(hasattr(one_store, "ALLOW_LEGACY"))
        self.assertNotIn("allow_legacy",
                         one_store.validate_atom.__code__.co_varnames)
        self.assertNotIn("allow_legacy",
                         one_store.ingest_file.__code__.co_varnames)

    # -- links / supersedes / review --------------------------------------
    def test_links_roundtrip_and_ledger(self):
        a1 = atom("First atom.")
        a2 = atom("Second atom.", "/s/b.md", SHA_B)
        self.ingest([a1, a2])
        res = one_store.add_link(self.db, a1["id"], a2["id"], "related")
        self.assertEqual(res["relation"], "related")
        rb1 = one_store.readback(a1["id"], self.db)
        rb2 = one_store.readback(a2["id"], self.db)
        self.assertEqual(len(rb1["links"]["outgoing"]), 1)
        self.assertEqual(len(rb2["links"]["incoming"]), 1)
        self.assertIn("link_added", [e["kind"] for e in rb1["events"]])
        # Duplicate link is a no-op (row count unchanged).
        one_store.add_link(self.db, a1["id"], a2["id"], "related")
        self.assertEqual(one_store.stats(self.db)["links"], 1)

    def test_supersedes_is_append_only(self):
        old = atom("The old claim stands.")
        self.ingest([old])
        new = atom("The corrected claim stands.",
                   supersedes=old["id"])
        self.ingest([new])
        rb_old = one_store.readback(old["id"], self.db)
        rb_new = one_store.readback(new["id"], self.db)
        self.assertEqual(rb_old["atom"]["content"], "The old claim stands.")
        self.assertEqual(rb_old["atom"]["status"], "superseded")
        self.assertEqual(rb_new["supersedes"], old["id"])
        self.assertEqual(one_store.superseded_by(self.db, old["id"]),
                         [new["id"]])
        self.assertIn("atom_superseded",
                      [e["kind"] for e in rb_old["events"]])
        # Superseding a ghost fails the batch.
        ghost = atom("Ghost correction.",
                     supersedes="atom_0000000000000000")
        with self.assertRaises(IngestError):
            self.ingest([ghost])

    def test_mark_superseded_and_contradicted(self):
        a1 = atom("Claim one.")
        a2 = atom("Claim two.", "/s/b.md", SHA_B)
        self.ingest([a1, a2])
        res = one_store.mark_superseded(self.db, a1["id"], by_atom=a2["id"])
        self.assertEqual(res["status"], "superseded")
        self.assertEqual(one_store.superseded_by(self.db, a1["id"]),
                         [a2["id"]])
        with self.assertRaises(OneStoreError):
            one_store.mark_superseded(self.db, a1["id"])
        res = one_store.mark_contradicted(self.db, a2["id"])
        self.assertEqual(res["status"], "contradicted")
        with self.assertRaises(OneStoreError):
            one_store.mark_contradicted(self.db, a2["id"])
        # Nothing deleted: both rows still readable.
        self.assertEqual(one_store.stats(self.db)["atoms"], 2)
        self.assertIsNotNone(one_store.readback(a1["id"], self.db)["atom"])
        self.assertIsNotNone(one_store.readback(a2["id"], self.db)["atom"])

    # -- search ------------------------------------------------------------
    def test_fts_search(self):
        a1 = atom("The XOVEI router scores atoms.")
        a2 = atom("Atoms and ladders and atoms again.")
        a3 = atom("Unrelated gardening notes.")
        self.ingest([a1, a2, a3])
        self.assertEqual(
            [h["id"] for h in one_store.search(self.db, "XOVEI")],
            [a1["id"]])
        self.assertEqual(
            {h["id"] for h in one_store.search(self.db, "atoms")},
            {a1["id"], a2["id"]})
        self.assertEqual(one_store.search(self.db, "nonexistentword"), [])
        # Hostile MATCH syntax returns [] instead of raising.
        self.assertEqual(one_store.search(self.db, '" OR 1=1 --'), [])

    # -- near-dup (F2) ------------------------------------------------------
    _PARA = ("The XOVEI router scores each atom for capability and "
             "performance and health and availability and track record "
             "and risk before deciding whether to route the proposal "
             "to a worker or hold it for review by a human operator "
             "who checks the scores against the thresholds every day "
             "and records the outcome in the ledger for calibration.")

    def test_near_dup_auto_merge_and_flag(self):
        base = atom(self._PARA)
        self.ingest([base])
        # Case/punctuation variant: identical normalised hash -> auto-merge.
        variant = atom(self._PARA.upper().replace(".", "!"))
        self.ingest([variant])
        rb = one_store.readback(variant["id"], self.db)
        self.assertEqual(rb["atom"]["status"], "superseded")
        self.assertEqual(rb["supersedes"], base["id"])
        self.assertEqual(rb["links"]["outgoing"][0]["relation"], "alias-of")
        self.assertIn("atom_merged", [e["kind"] for e in rb["events"]])
        # Canonical atom untouched.
        self.assertEqual(
            one_store.readback(base["id"], self.db)["atom"]["status"],
            "active")
        # One-word change in a long paragraph: Jaccard ~0.9 -> flag.
        words = self._PARA.split()
        words[10] = "resilience"
        flagged = atom(" ".join(words))
        self.ingest([flagged])
        rb = one_store.readback(flagged["id"], self.db)
        self.assertEqual(rb["atom"]["status"], "needs_review")
        self.assertEqual(rb["links"]["outgoing"][0]["relation"], "related")
        self.assertIn("near_duplicate_flagged",
                      [e["kind"] for e in rb["events"]])
        self.assertEqual(
            len(one_store.list_needs_review(self.db)), 1)
        # Different text is never flagged.
        different = atom("Gardening notes about tomato plants and soil pH "
                         "levels for the summer vegetable garden beds.")
        self.ingest([different])
        self.assertEqual(
            one_store.readback(different["id"], self.db)["atom"]["status"],
            "active")

    def test_reindex_restores_near_dup_index(self):
        a1 = atom(self._PARA)
        self.ingest([a1])
        conn = one_store.connect(self.db)
        try:
            conn.execute("DELETE FROM atom_shingles")
            conn.execute("DELETE FROM atom_simhash")
            conn.commit()
        finally:
            conn.close()
        res = one_store.reindex_near_dup(self.db)
        self.assertEqual(res["atoms"], 1)
        self.assertGreater(res["shingles"], 0)

    # -- entities (F1) -------------------------------------------------------
    def test_entity_mention_roundtrip(self):
        a1 = atom("The XOVEI router scores atoms.")
        a2 = atom("xovei router configuration notes.")
        self.ingest([a1, a2])
        r1 = one_store.add_entity_mention(self.db, a1["id"], "XOVEI Router")
        r2 = one_store.add_entity_mention(self.db, a2["id"], "xovei router")
        self.assertEqual(r1["entity_id"], r2["entity_id"])  # same identity
        rb = one_store.readback(a1["id"], self.db)
        self.assertEqual(len(rb["entities"]), 1)
        self.assertEqual(rb["entities"][0]["entity_id"], r1["entity_id"])
        with self.assertRaises(NotFoundError):
            one_store.add_entity_mention(
                self.db, "atom_0000000000000000", "Ghost")

    # -- version / review queries --------------------------------------------
    def test_list_by_version_and_status(self):
        a1 = atom("Versioned atom one.")
        a2 = atom("Versioned atom two.", "/s/b.md", SHA_B,
                  extractor_version="extractor/1.0", confidence=0.9)
        self.ingest([a1, a2])
        self.assertEqual(
            [r["id"] for r in one_store.list_by_version(
                self.db, "extractor/1.1")], [a1["id"]])
        self.assertEqual(
            one_store.list_by_version(self.db, "extractor/9.9"), [])
        self.assertEqual(
            {r["id"] for r in one_store.list_by_status(self.db, "active")},
            {a1["id"], a2["id"]})
        with self.assertRaises(OneStoreError):
            one_store.list_by_status(self.db, "bogus")

    # -- backup ---------------------------------------------------------------
    def test_backup_restore_verify(self):
        a1 = atom("First atom.")
        a2 = atom("Second atom.", "/s/b.md", SHA_B)
        self.ingest([a1, a2])
        report = one_store.backup(self.db, str(self.dir / "bak"))
        self.assertTrue((self.dir / "bak" / "agios_store.db").exists())
        self.assertTrue(report["restore_check"]["passed"])
        self.assertTrue(report["restore_check"]["ledger_valid"])

    # -- CLI ------------------------------------------------------------------
    def test_cli_end_to_end(self):
        db = str(self.dir / "cli.db")
        env = dict(os.environ)
        mod = str(Path(one_store.__file__).resolve())
        run = lambda *a: subprocess.run(
            [sys.executable, mod, *a], capture_output=True, text=True,
            env=env, cwd=str(Path(mod).parent))
        r = run("init", "--db", db)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.ingest([atom("CLI atom about XOVEI.")])
        # Ingest the fixture file into the CLI db via the CLI.
        r = run("ingest", self.jsonl, "--db", db)
        self.assertEqual(r.returncode, 0, r.stderr)
        summary = json.loads(r.stdout)
        self.assertEqual(summary["stored_new"], 1)
        aid = atom("CLI atom about XOVEI.")["id"]
        r = run("readback", aid, "--db", db)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("CLI atom about XOVEI.", r.stdout)
        r = run("verify", "--db", db)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('"valid": true', r.stdout)
        r = run("readback", "atom_0000000000000000", "--db", db)
        self.assertEqual(r.returncode, 1)
        r = run("schema", "--db", db)
        self.assertIn("onestore-1", r.stdout)


if __name__ == "__main__":
    unittest.main()
