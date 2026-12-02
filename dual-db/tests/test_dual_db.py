"""Tests for the canonical dual-database (AGIOS V1 Step 2).

Proves, against throwaway temp directories:
  (a) ingest then readback round-trips exactly
  (b) re-ingest adds 0 rows
  (c) ledger chain verifies, and a tampered row is detected by verify
  (d) a failed batch rolls back cleanly from both DBs
  (e) backup + restore + verify passes
  (f) FTS5 search finds atoms by content
plus: links round-trip through readback, supersedes is append-only
(no overwrite), contract violations are rejected, and the CLI works.

Stdlib only. Run:  python3 -m unittest discover -s tests -v
from ~/workspace/github-apex-core/dual-db/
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

import dual_db
from dual_db import (IngestError, add_link, atom_id_for, backup, initialize,
                     ingest_file, make_atom, paths_for, readback, search,
                     stats, superseded_by, verify_chain)

RUN = "20261201_test_run"
SRC_SHA = "a" * 64
SRC_SHA2 = "b" * 64
TS = "2026-12-01T23:00:00Z"


def fixture_atoms():
    """Three deterministic contract-valid atoms from two sources."""
    return [
        make_atom("XOVEI routes atoms by score and bucket", "rule",
                  "notes/router.md", SRC_SHA, RUN, TS, source_offset=0),
        make_atom("Tri-Ladderal binds three ladders to one atom", "rule",
                  "notes/ladder.md", SRC_SHA2, RUN, TS, source_offset=128),
        make_atom("Defensive atoms are flagged by keyword match", "note",
                  "notes/defensive.md", SRC_SHA, RUN, TS, source_offset=512,
                  defensive=True, reason="keyword: flagged"),
    ]


def write_jsonl(path, atoms):
    with open(path, "w", encoding="utf-8") as fh:
        for atom in atoms:
            fh.write(json.dumps(atom, sort_keys=True) + "\n")


class DualDbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dualdb-test-")
        self.dir = Path(self.tmp.name) / "dbs"
        self.lib, self.cont = paths_for(self.dir)
        initialize(self.lib, self.cont)
        self.jsonl = Path(self.tmp.name) / "atoms.jsonl"
        write_jsonl(self.jsonl, fixture_atoms())

    def tearDown(self):
        self.tmp.cleanup()

    # (a) ingest then readback round-trips exactly
    def test_ingest_then_readback_roundtrip(self):
        summary = ingest_file(self.jsonl, self.lib, self.cont)
        self.assertEqual(summary["received"], 3)
        self.assertEqual(summary["stored_new"], 3)
        self.assertEqual(summary["skipped_duplicate"], 0)
        written = {a["id"]: a for a in fixture_atoms()}
        for atom_id, expected in written.items():
            rb = readback(atom_id, self.lib, self.cont)
            got = rb["atom"]
            self.assertIsNotNone(got, atom_id)
            for field in ("id", "content", "content_hash", "atom_type",
                          "source_path", "source_sha256", "source_offset",
                          "run_id", "extracted_at"):
                self.assertEqual(got[field], expected[field], (atom_id, field))
            self.assertEqual(got["quality"], expected["quality"])
            # sources: exactly the row this atom came from
            self.assertEqual(len(rb["sources"]), 1)
            self.assertEqual(rb["sources"][0]["source_sha256"],
                             expected["source_sha256"])
            self.assertEqual(rb["sources"][0]["source_path"],
                             expected["source_path"])
            # events: its atom_stored event + the ingest batch event
            kinds = [e["kind"] for e in rb["events"]]
            self.assertIn("atom_stored", kinds)
            self.assertIn("ingest", kinds)
            stored = [e for e in rb["events"] if e["kind"] == "atom_stored"]
            self.assertEqual(len(stored), 1)
            self.assertEqual(stored[0]["payload"]["atom_id"], atom_id)
            # no links yet
            self.assertEqual(rb["links"], {"outgoing": [], "incoming": []})
        # unknown id: atom None, everything else empty — no exception
        rb = readback("atom_0000000000000000", self.lib, self.cont)
        self.assertIsNone(rb["atom"])
        self.assertEqual(rb["sources"], [])
        self.assertEqual(rb["events"], [])

    # (b) re-ingest adds 0 rows
    def test_reingest_adds_zero_rows(self):
        first = ingest_file(self.jsonl, self.lib, self.cont)
        self.assertEqual(first["stored_new"], 3)
        before = stats(self.lib, self.cont)
        second = ingest_file(self.jsonl, self.lib, self.cont)
        self.assertEqual(second["received"], 3)
        self.assertEqual(second["stored_new"], 0)
        self.assertEqual(second["skipped_duplicate"], 3)
        after = stats(self.lib, self.cont)
        self.assertEqual(after["atomic_library"]["atoms"],
                         before["atomic_library"]["atoms"])
        self.assertEqual(after["atomic_library"]["sources"],
                         before["atomic_library"]["sources"])
        self.assertEqual(after["atomic_library"]["fts_rows"],
                         before["atomic_library"]["fts_rows"])
        # sources.atom_count unchanged (no double counting)
        conn = sqlite3.connect(self.lib)
        try:
            total = conn.execute(
                "SELECT SUM(atom_count) FROM sources").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(total, 3)
        # same content under a different run_id still dedups by id
        other_run = [dict(a, run_id="20261201_other_run")
                     for a in fixture_atoms()]
        other_run = [dict(a, id=atom_id_for(a["content"])) for a in other_run]
        alt = Path(self.tmp.name) / "alt.jsonl"
        write_jsonl(alt, other_run)
        third = ingest_file(alt, self.lib, self.cont)
        self.assertEqual(third["stored_new"], 0)

    # (c) ledger verifies; tampering is detected with the right seq
    def test_ledger_verifies_and_tamper_detected(self):
        ingest_file(self.jsonl, self.lib, self.cont)
        ok = verify_chain(self.cont)
        self.assertTrue(ok["valid"], ok)
        self.assertEqual(ok["events"], 4)  # 3 atom_stored + 1 ingest
        self.assertIsNone(ok["failed_seq"])
        # tamper: change a payload in place, exactly as an attacker would
        conn = sqlite3.connect(self.cont)
        try:
            conn.execute(
                "UPDATE events SET payload=? WHERE seq=2",
                (json.dumps({"atom_id": "atom_tampered",
                             "run_id": RUN}),))
            conn.commit()
        finally:
            conn.close()
        bad = verify_chain(self.cont)
        self.assertFalse(bad["valid"])
        self.assertEqual(bad["failed_seq"], 2)
        self.assertIsNotNone(bad["reason"])

    # (d) failed batch rolls back cleanly from both DBs
    def test_failed_batch_rolls_back(self):
        atoms = fixture_atoms()
        bad = dict(atoms[1])
        bad["content_hash"] = "0" * 64  # wrong hash for its content
        write_jsonl(self.jsonl, [atoms[0], bad, atoms[2]])
        with self.assertRaises(IngestError):
            ingest_file(self.jsonl, self.lib, self.cont)
        after = stats(self.lib, self.cont)
        self.assertEqual(after["atomic_library"]["atoms"], 0)
        self.assertEqual(after["atomic_library"]["sources"], 0)
        self.assertEqual(after["atomic_library"]["fts_rows"], 0)
        self.assertEqual(after["continuity"]["events"], 0)
        # the DBs are still usable afterwards
        write_jsonl(self.jsonl, fixture_atoms())
        summary = ingest_file(self.jsonl, self.lib, self.cont)
        self.assertEqual(summary["stored_new"], 3)
        self.assertTrue(verify_chain(self.cont)["valid"])

    # (e) backup + restore + verify passes
    def test_backup_restore_verify(self):
        ingest_file(self.jsonl, self.lib, self.cont)
        add_link(self.lib, self.cont,
                 fixture_atoms()[0]["id"], fixture_atoms()[1]["id"], "routes_to")
        dest = Path(self.tmp.name) / "backups"
        report = backup(self.lib, self.cont, dest)
        self.assertTrue(Path(report["library_backup"]).exists())
        self.assertTrue(Path(report["continuity_backup"]).exists())
        self.assertGreater(report["library_bytes"], 0)
        self.assertGreater(report["continuity_bytes"], 0)
        check = report["restore_check"]
        self.assertIsNotNone(check)
        self.assertTrue(check["ledger_valid"])
        self.assertTrue(check["counts_match"])
        self.assertTrue(check["sample_readback_ok"])
        self.assertTrue(check["passed"])
        # independently: the backup files open, verify, and read back
        self.assertTrue(verify_chain(dest / "continuity.db")["valid"])
        rb = readback(fixture_atoms()[0]["id"],
                      dest / "atomic_library.db", dest / "continuity.db")
        self.assertEqual(rb["atom"]["content"], fixture_atoms()[0]["content"])
        self.assertEqual(len(rb["links"]["outgoing"]), 1)

    # (f) FTS5 search finds atoms by content
    def test_fts_search(self):
        ingest_file(self.jsonl, self.lib, self.cont)
        hits = search(self.lib, "XOVEI")
        self.assertEqual([h["id"] for h in hits],
                         [fixture_atoms()[0]["id"]])
        # FTS5 unicode61 tokenises exactly (no stemming): "atoms" != "atom".
        hits = search(self.lib, "atoms")
        self.assertEqual({h["id"] for h in hits},
                         {fixture_atoms()[0]["id"], fixture_atoms()[2]["id"]})
        hits = search(self.lib, "ladders")
        self.assertEqual([h["id"] for h in hits],
                         [fixture_atoms()[1]["id"]])
        self.assertEqual(search(self.lib, "nonexistentword"), [])
        self.assertEqual(search(self.lib, ""), [])
        # hostile MATCH syntax must not raise
        self.assertIsInstance(search(self.lib, 'foo" OR "bar *:'), list)

    def test_links_roundtrip_and_ledger(self):
        ingest_file(self.jsonl, self.lib, self.cont)
        a, b = fixture_atoms()[0]["id"], fixture_atoms()[1]["id"]
        result = add_link(self.lib, self.cont, a, b, "routes_to")
        self.assertEqual(result["relation"], "routes_to")
        rb_a = readback(a, self.lib, self.cont)
        self.assertEqual(len(rb_a["links"]["outgoing"]), 1)
        self.assertEqual(rb_a["links"]["outgoing"][0]["to_atom"], b)
        self.assertEqual(rb_a["links"]["outgoing"][0]["relation"], "routes_to")
        rb_b = readback(b, self.lib, self.cont)
        self.assertEqual(len(rb_b["links"]["incoming"]), 1)
        self.assertEqual(rb_b["links"]["incoming"][0]["from_atom"], a)
        kinds = [e["kind"] for e in rb_a["events"]]
        self.assertIn("link_added", kinds)
        # duplicate link is a no-op row-wise (PK dedup)
        add_link(self.lib, self.cont, a, b, "routes_to")
        self.assertEqual(len(readback(a, self.lib, self.cont)["links"]["outgoing"]), 1)
        # unknown endpoint is refused
        with self.assertRaises(Exception):
            add_link(self.lib, self.cont, a, "atom_ffffffffffffffff", "x")

    def test_supersedes_is_append_only(self):
        ingest_file(self.jsonl, self.lib, self.cont)
        old = fixture_atoms()[0]
        corrected = make_atom(
            "XOVEI routes atoms by score, bucket, and guard", "rule",
            "notes/router.md", SRC_SHA, RUN, TS, source_offset=0,
            supersedes=old["id"])
        self.assertNotEqual(corrected["id"], old["id"])
        alt = Path(self.tmp.name) / "corr.jsonl"
        write_jsonl(alt, [corrected])
        summary = ingest_file(alt, self.lib, self.cont)
        self.assertEqual(summary["stored_new"], 1)
        # old row is untouched — never overwritten in place
        rb_old = readback(old["id"], self.lib, self.cont)
        self.assertEqual(rb_old["atom"]["content"], old["content"])
        self.assertEqual(rb_old["superseded_by"], [corrected["id"]])
        rb_new = readback(corrected["id"], self.lib, self.cont)
        self.assertEqual(rb_new["supersedes"], old["id"])
        # superseding an unknown atom fails the batch
        ghost = make_atom("ghost correction", "rule", "notes/router.md",
                          SRC_SHA, RUN, TS, supersedes="atom_0123456789abcdef")
        bad = Path(self.tmp.name) / "ghost.jsonl"
        write_jsonl(bad, [ghost])
        with self.assertRaises(IngestError):
            ingest_file(bad, self.lib, self.cont)

    def test_contract_violations_rejected(self):
        good = fixture_atoms()[0]
        cases = [
            dict(good, id="atom_0123456789abcdef"),          # wrong id
            dict(good, content_hash="f" * 64),               # wrong hash
            dict(good, quality={"defensive": "yes"}),        # not a bool
            dict(good, source_offset="0"),                   # not int/null
            dict(good, source_sha256="xyz"),                 # not 64 hex
            dict(good, extracted_at="yesterday"),            # not ISO-8601
            {k: v for k, v in good.items() if k != "run_id"},  # missing field
        ]
        for i, bad in enumerate(cases):
            with self.subTest(case=i):
                with self.assertRaises(IngestError):
                    dual_db.validate_atom(bad)
        # and a bad file ingests nothing
        bad_path = Path(self.tmp.name) / "bad.jsonl"
        write_jsonl(bad_path, [fixture_atoms()[0], cases[0]])
        with self.assertRaises(IngestError):
            ingest_file(bad_path, self.lib, self.cont)
        self.assertEqual(stats(self.lib, self.cont)["atomic_library"]["atoms"], 0)

    def test_cli_end_to_end(self):
        env = dict(os.environ)
        root = Path(__file__).resolve().parent.parent
        out = subprocess.run(
            [sys.executable, str(root / "dual_db.py"), "init",
             "--dir", str(self.dir)],
            capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        out = subprocess.run(
            [sys.executable, str(root / "dual_db.py"), "ingest",
             str(self.jsonl), "--dir", str(self.dir)],
            capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        summary = json.loads(out.stdout)
        self.assertEqual(summary["stored_new"], 3)
        atom_id = fixture_atoms()[0]["id"]
        out = subprocess.run(
            [sys.executable, str(root / "dual_db.py"), "readback",
             atom_id, "--dir", str(self.dir)],
            capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(atom_id, out.stdout)
        out = subprocess.run(
            [sys.executable, str(root / "dual_db.py"), "verify",
             "--dir", str(self.dir)],
            capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('"valid": true', out.stdout)
        out = subprocess.run(
            [sys.executable, str(root / "dual_db.py"), "readback",
             "atom_0000000000000000", "--dir", str(self.dir)],
            capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 1)  # not found


if __name__ == "__main__":
    unittest.main()
