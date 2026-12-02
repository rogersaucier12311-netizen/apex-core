#!/usr/bin/env python3
"""Integration tests for the F1/F2/F3/F5 follow-ons in the dual-db.

Covers, end to end through ``ingest_file`` / ``readback`` / CLI:
  * list-by-version returns exactly that version's atoms;
  * normalised-hash and Jaccard >= 0.95 auto-merge (status superseded,
    supersedes set, alias-of link, atom_merged ledger event) while the
    merged row stays stored and readable;
  * Jaccard 0.80-0.95 and SimHash-only similarity flag needs_review
    (related link, near_duplicate_flagged event) instead of merging;
  * genuinely different text is never flagged;
  * supersede / contradict flows set status + valid_to correctly and
    never delete anything;
  * reindex rebuilds the near-dup index for pre-follow-on atoms;
  * an old Step-2-era library DB migrates to the new columns on init;
  * the store contract rejects atoms without extractor_version or with
    confidence out of range.

Stdlib only. Run from ~/workspace/github-apex-core/dual-db:
    python3 -m unittest discover -s tests -v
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
from dual_db import (
    CURRENT_EXTRACTOR_VERSION,
    DualDbError,
    IngestError,
    add_entity_mention,
    ingest_file,
    initialize,
    list_by_status,
    list_by_version,
    list_needs_review,
    make_atom,
    mark_contradicted,
    mark_superseded,
    paths_for,
    readback,
    reindex_near_dup,
    stats,
    superseded_by,
    validate_atom,
)

RUN = "20261202_followon_run"
SRC_SHA = "c" * 64
SRC_SHA2 = "d" * 64
TS = "2026-12-02T00:00:00Z"
TS2 = "2026-12-02T01:00:00Z"

BASE = (
    "The XOVEI router scores each candidate atom against the routing "
    "buckets and selects the highest scoring destination for the atom "
    "while respecting the guard stop limits and the availability gates "
    "that protect the system from routing work to unhealthy candidates "
    "under load in production environments every single day"
)
NEAR_ONE_WORD = BASE.replace("production environments", "production systems")
DIFFERENT = (
    "The calibration loop watches routing outcomes over time and adjusts "
    "the scoring weights when the measured error falls below the target "
    "threshold for three consecutive evaluation windows in a row before "
    "any automatic update is applied to the live router configuration "
    "by the operator who reviews every proposed change first"
)
SHUFFLED = " ".join(reversed(BASE.split()))
CORRECTION = (
    "Correction: the XOVEI router does not select destinations by score "
    "alone; it first filters candidates by health and capability, then "
    "scores only the survivors, and abstains entirely when no candidate "
    "passes the availability gate in the current deployment window"
)


def write_jsonl(path, atoms):
    with open(path, "w", encoding="utf-8") as fh:
        for atom in atoms:
            fh.write(json.dumps(atom, sort_keys=True) + "\n")


def atom(content, run_id=RUN, ts=TS, **kw):
    return make_atom(content, "text", "notes.md", SRC_SHA, run_id, ts, **kw)


class FollowonTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="followon-test-")
        self.dir = Path(self.tmp.name) / "dbs"
        self.lib, self.cont = paths_for(self.dir)
        initialize(self.lib, self.cont)
        self.jsonl = Path(self.tmp.name) / "atoms.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def _ingest(self, atoms):
        write_jsonl(self.jsonl, atoms)
        return ingest_file(self.jsonl, self.lib, self.cont)

    def _events_of_kind(self, atom_id, kind):
        rb = readback(atom_id, self.lib, self.cont)
        return [e for e in rb["events"] if e["kind"] == kind]

    # -- F5: list by extractor version ------------------------------------
    def test_list_by_version_exact(self):
        old = [atom("Version one atom about routing decisions", run_id="r1",
                    extractor_version="extractor/1.0"),
               atom("Version one second atom about ladder bindings",
                    run_id="r1", extractor_version="extractor/1.0")]
        new = [atom("Version two atom about calibration loops", run_id="r2",
                    extractor_version="extractor/1.1")]
        self._ingest(old + new)
        got_old = list_by_version(self.lib, "extractor/1.0")
        got_new = list_by_version(self.lib, "extractor/1.1")
        self.assertEqual({a["id"] for a in got_old},
                         {a["id"] for a in old})
        self.assertEqual({a["id"] for a in got_new},
                         {a["id"] for a in new})
        self.assertEqual(list_by_version(self.lib, "extractor/9.9"), [])
        by_version = stats(self.lib, self.cont)["atomic_library"]["by_version"]
        self.assertEqual(by_version.get("extractor/1.0"), 2)
        self.assertEqual(by_version.get("extractor/1.1"), 1)

    def test_contract_rejects_missing_version_and_bad_confidence(self):
        good = atom("Contract atom about routing decisions")
        with self.assertRaises(IngestError):
            validate_atom({k: v for k, v in good.items()
                           if k != "extractor_version"})
        with self.assertRaises(IngestError):
            validate_atom(dict(good, confidence=1.5))
        with self.assertRaises(IngestError):
            validate_atom(dict(good, confidence="high"))
        with self.assertRaises(IngestError):
            validate_atom(dict(good, extractor_version=""))
        # And a file carrying one bad atom is rejected whole, storing
        # nothing (the bad atom differs from the good one only in
        # confidence, so the rejection is the confidence check).
        write_jsonl(self.jsonl, [good, dict(good, confidence=2.0)])
        with self.assertRaises(IngestError):
            ingest_file(self.jsonl, self.lib, self.cont)
        self.assertEqual(
            stats(self.lib, self.cont)["atomic_library"]["atoms"], 0)

    # -- F2: auto-merge ----------------------------------------------------
    def test_normalised_hash_variant_auto_merges(self):
        a = atom(BASE)
        self._ingest([a])
        b = atom(BASE.upper().replace(".", "!"))
        self.assertNotEqual(a["id"], b["id"])  # different content-hash ids
        self._ingest([b])
        rb_b = readback(b["id"], self.lib, self.cont)
        self.assertEqual(rb_b["atom"]["status"], "superseded")
        self.assertEqual(rb_b["atom"]["supersedes"], a["id"])
        self.assertEqual(
            [l["relation"] for l in rb_b["links"]["outgoing"]], ["alias-of"])
        self.assertEqual(len(self._events_of_kind(b["id"], "atom_merged")), 1)
        # The canonical atom is untouched and active; nothing deleted.
        self.assertEqual(readback(a["id"], self.lib, self.cont)["atom"]["status"],
                         "active")
        self.assertEqual(
            stats(self.lib, self.cont)["atomic_library"]["atoms"], 2)

    def test_jaccard_095_auto_merges(self):
        words = ["word%03d" % i for i in range(250)]
        long_base = " ".join(words)
        changed = list(words)
        changed[125] = "word125x"
        a = atom(long_base)
        b = atom(" ".join(changed))
        self._ingest([a])
        self._ingest([b])
        rb_b = readback(b["id"], self.lib, self.cont)
        self.assertEqual(rb_b["atom"]["status"], "superseded")
        self.assertEqual(rb_b["atom"]["supersedes"], a["id"])
        self.assertEqual(len(self._events_of_kind(b["id"], "atom_merged")), 1)

    # -- F2: flag for review ----------------------------------------------
    def test_jaccard_flag_goes_to_review_not_merge(self):
        a = atom(BASE)
        b = atom(NEAR_ONE_WORD)
        self._ingest([a])
        self._ingest([b])
        rb_b = readback(b["id"], self.lib, self.cont)
        self.assertEqual(rb_b["atom"]["status"], "needs_review")
        self.assertIsNone(rb_b["atom"]["supersedes"])
        self.assertEqual(
            [l["relation"] for l in rb_b["links"]["outgoing"]], ["related"])
        self.assertEqual(
            len(self._events_of_kind(b["id"], "near_duplicate_flagged")), 1)
        self.assertEqual(
            [x["id"] for x in list_needs_review(self.lib)], [b["id"]])
        self.assertEqual(
            readback(a["id"], self.lib, self.cont)["atom"]["status"], "active")

    def test_simhash_only_flag(self):
        a = atom(BASE)
        b = atom(SHUFFLED)
        self._ingest([a])
        self._ingest([b])
        rb_b = readback(b["id"], self.lib, self.cont)
        self.assertEqual(rb_b["atom"]["status"], "needs_review")
        self.assertEqual(
            len(self._events_of_kind(b["id"], "near_duplicate_flagged")), 1)

    def test_different_text_never_flagged(self):
        a = atom(BASE)
        b = atom(DIFFERENT)
        self._ingest([a])
        self._ingest([b])
        for aid in (a["id"], b["id"]):
            rb = readback(aid, self.lib, self.cont)
            self.assertEqual(rb["atom"]["status"], "active")
            self.assertEqual(rb["links"]["outgoing"], [])
            self.assertEqual(rb["links"]["incoming"], [])
        self.assertEqual(list_needs_review(self.lib), [])

    # -- F3: supersede / contradict ---------------------------------------
    def test_producer_supersedes_sets_temporal_validity(self):
        a = atom(BASE)
        self._ingest([a])
        c = atom(CORRECTION, run_id="r2", ts=TS2, supersedes=a["id"])
        self._ingest([c])
        rb_a = readback(a["id"], self.lib, self.cont)
        self.assertEqual(rb_a["atom"]["status"], "superseded")
        self.assertEqual(rb_a["atom"]["valid_to"], TS2)
        self.assertEqual(rb_a["superseded_by"], [c["id"]])
        self.assertEqual(
            len(self._events_of_kind(a["id"], "atom_superseded")), 1)
        rb_c = readback(c["id"], self.lib, self.cont)
        self.assertEqual(rb_c["atom"]["status"], "active")
        self.assertEqual(rb_c["atom"]["valid_from"], TS2)
        self.assertEqual(rb_c["supersedes"], a["id"])
        self.assertEqual(superseded_by(self.lib, a["id"]), [c["id"]])

    def test_mark_contradicted_and_mark_superseded(self):
        a = atom(BASE)
        b = atom(DIFFERENT)
        self._ingest([a, b])
        result = mark_contradicted(self.lib, self.cont, b["id"],
                                   by_atom=a["id"])
        self.assertEqual(result["status"], "contradicted")
        rb_b = readback(b["id"], self.lib, self.cont)
        self.assertEqual(rb_b["atom"]["status"], "contradicted")
        self.assertIsNotNone(rb_b["atom"]["valid_to"])
        self.assertEqual(
            [(l["from_atom"], l["relation"])
             for l in rb_b["links"]["incoming"]],
            [(a["id"], "contradicts")])
        self.assertEqual(
            len(self._events_of_kind(b["id"], "atom_contradicted")), 1)
        with self.assertRaises(DualDbError):
            mark_contradicted(self.lib, self.cont, b["id"])
        with self.assertRaises(DualDbError):
            mark_superseded(self.lib, self.cont, b["id"])

        result = mark_superseded(self.lib, self.cont, a["id"],
                                 by_atom=b["id"])
        self.assertEqual(result["status"], "superseded")
        self.assertEqual(result["superseded_by"], b["id"])
        self.assertIn(b["id"], superseded_by(self.lib, a["id"]))
        rb_a = readback(a["id"], self.lib, self.cont)
        self.assertEqual(rb_a["atom"]["status"], "superseded")
        self.assertIsNotNone(rb_a["atom"]["valid_to"])

    def test_nothing_is_ever_deleted(self):
        a = atom(BASE)
        b = atom(NEAR_ONE_WORD)
        self._ingest([a, b])  # b flagged needs_review
        c = atom(CORRECTION, run_id="r2", ts=TS2, supersedes=a["id"])
        self._ingest([c])
        mark_contradicted(self.lib, self.cont, b["id"], by_atom=c["id"])
        self.assertEqual(
            stats(self.lib, self.cont)["atomic_library"]["atoms"], 3)
        by_status = stats(self.lib, self.cont)["atomic_library"]["by_status"]
        self.assertEqual(by_status, {"active": 1, "superseded": 1,
                                     "contradicted": 1})
        for aid in (a["id"], b["id"], c["id"]):
            self.assertIsNotNone(readback(aid, self.lib, self.cont)["atom"])

    # -- F2: reindex --------------------------------------------------------
    def test_reindex_restores_candidacy(self):
        a = atom(BASE)
        self._ingest([a])
        conn = dual_db.connect(self.lib)
        conn.execute("DELETE FROM atom_shingles")
        conn.execute("DELETE FROM atom_simhash")
        conn.commit()
        conn.close()
        # Without the index, the near-duplicate is invisible: active.
        b = atom(NEAR_ONE_WORD)
        self._ingest([b])
        self.assertEqual(readback(b["id"], self.lib, self.cont)["atom"]["status"],
                         "active")
        # Rebuild the index, then a further near-duplicate is flagged
        # (one word changed from the already-stored near-duplicate).
        report = reindex_near_dup(self.lib)
        self.assertEqual(report["atoms"], 2)
        self.assertGreater(report["shingles"], 0)
        c = atom(NEAR_ONE_WORD.replace("production systems",
                                       "production system"))
        self._ingest([c])
        self.assertEqual(readback(c["id"], self.lib, self.cont)["atom"]["status"],
                         "needs_review")

    # -- F1: entities through the pair --------------------------------------
    def test_entity_mention_via_pair(self):
        a = atom("The XOVEI router scores each candidate atom.")
        self._ingest([a])
        first = add_entity_mention(self.lib, a["id"], "XOVEI Router")
        second = add_entity_mention(self.lib, a["id"], "xovei router")
        self.assertEqual(first["entity_id"], second["entity_id"])
        rb = readback(a["id"], self.lib, self.cont)
        self.assertEqual(len(rb["entities"]), 1)
        self.assertEqual(rb["entities"][0]["entity_id"], first["entity_id"])
        self.assertEqual(rb["entities"][0]["mention_count"], 2)

    # -- Migration ----------------------------------------------------------
    def test_old_step2_db_migrates_on_init(self):
        old_dir = Path(self.tmp.name) / "old-dbs"
        old_lib, old_cont = paths_for(old_dir)
        old_lib.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(old_lib))
        # The Step-2-era atoms table: no version/confidence/norm_hash/
        # status/validity columns (copied from the Step 2 schema).
        conn.execute(
            "CREATE TABLE atoms(id TEXT PRIMARY KEY, content TEXT NOT NULL,"
            " content_hash TEXT NOT NULL, atom_type TEXT NOT NULL,"
            " source_path TEXT NOT NULL, source_sha256 TEXT NOT NULL,"
            " source_offset INTEGER, run_id TEXT NOT NULL,"
            " extracted_at TEXT NOT NULL, defensive INTEGER NOT NULL"
            " DEFAULT 0, quality_reason TEXT,"
            " supersedes TEXT REFERENCES atoms(id))")
        conn.execute(
            "CREATE TABLE sources(source_sha256 TEXT NOT NULL,"
            " source_path TEXT NOT NULL, first_seen TEXT NOT NULL,"
            " last_seen TEXT NOT NULL, atom_count INTEGER NOT NULL"
            " DEFAULT 0, PRIMARY KEY(source_sha256, source_path))")
        conn.commit()
        conn.close()
        initialize(old_lib, old_cont)
        conn = dual_db.connect(old_lib)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(atoms)")}
        conn.close()
        for col in ("extractor_version", "confidence", "norm_hash",
                    "status", "valid_from", "valid_to"):
            self.assertIn(col, cols)
        # And the migrated DB ingests + lists by version normally.
        write_jsonl(self.jsonl, [atom(BASE)])
        summary = ingest_file(self.jsonl, old_lib, old_cont)
        self.assertEqual(summary["stored_new"], 1)
        self.assertEqual(len(list_by_version(old_lib, CURRENT_EXTRACTOR_VERSION)), 1)

    # -- CLI ----------------------------------------------------------------
    def test_cli_list_version_and_review(self):
        a = atom(BASE)
        b = atom(NEAR_ONE_WORD)
        self._ingest([a, b])
        root = Path(__file__).resolve().parent.parent
        env = dict(os.environ)
        out = subprocess.run(
            [sys.executable, str(root / "dual_db.py"), "list-version",
             CURRENT_EXTRACTOR_VERSION, "--dir", str(self.dir)],
            capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        rows = json.loads(out.stdout)
        self.assertEqual({r["id"] for r in rows}, {a["id"], b["id"]})
        out = subprocess.run(
            [sys.executable, str(root / "dual_db.py"), "review",
             "--dir", str(self.dir)],
            capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        rows = json.loads(out.stdout)
        self.assertEqual([r["id"] for r in rows], [b["id"]])


if __name__ == "__main__":
    unittest.main()
