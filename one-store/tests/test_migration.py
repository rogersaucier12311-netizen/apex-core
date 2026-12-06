#!/usr/bin/env python3
"""Tests for the one-store migration from the dual-db pair (N-04).

Covers: full ingest of the 7,615-atom FRESH re-extraction (count
check, 0 duplicates, idempotent re-ingest), ledger-chain validity
on the full store, read-back correctness on the full store, the
``migrate_from_pair`` end-to-end run against the real pair (verbatim
ledger copy, migration event, checklist V-1..V-10, V-12 live proof),
rejection of the pre-gate atoms.jsonl (Q1 ruling — no exemption),
and the schema-version / migration round-trip
(``onestore-1 -> onestore-2`` and back-to-current behaviour,
gap refusal, chain still valid after migration).

The migration input is the FRESH gated re-extraction
(``re-extract-2026-12-02/atoms.jsonl``, extractor/1.1, run
``reextract-20261202``), NOT the pre-gate atoms.jsonl. These tests
read the canonical run pair and both JSONL files read-only; they
never write to the pair. They are slower than the core suite
(full-corpus ingest is minutes at this scale on this VM); run the
whole suite with ``python3 -m unittest discover -s tests -v``.

Run paths (absolute, per the task):
  pair:  ~/workspace/goals/agios-v1-core-build/hidden_files/
           processing-run-2026-12-01/db/{atomic_library,continuity}.db
  fresh: ~/workspace/goals/agios-v1-core-build/hidden_files/
           re-extract-2026-12-02/atoms.jsonl
  old:   ~/workspace/goals/agios-v1-core-build/hidden_files/
           processing-run-2026-12-01/atoms.jsonl  (pre-gate, rejected)
"""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import one_store
from one_store import MigrationError

RUN_DIR = Path.home() / "workspace" / "goals" / "agios-v1-core-build" / \
    "hidden_files" / "processing-run-2026-12-01"
REEXTRACT_DIR = Path.home() / "workspace" / "goals" / "agios-v1-core-build" / \
    "hidden_files" / "re-extract-2026-12-02"
PAIR_LIB = RUN_DIR / "db" / "atomic_library.db"
PAIR_CONT = RUN_DIR / "db" / "continuity.db"
ATOMS_JSONL = REEXTRACT_DIR / "atoms.jsonl"  # fresh gated re-extraction
OLD_ATOMS_JSONL = RUN_DIR / "atoms.jsonl"  # pre-gate, rejected (Q1)

# /tmp is a 512 MB tmpfs here — too small for a full-corpus store
# (atoms + FTS5 + 1.5M shingle rows run to a few hundred MB with
# WAL). Test temp dirs live on the workspace disk instead, including
# tempfile's own default (so backup()'s restore check also lands
# there when run under tests).
TEST_TMP_ROOT = Path.home() / "workspace" / ".one-store-test-tmp"


def _tmp_root():
    """Create the workspace temp root only when a test needs it.

    This module used to mkdir at import time, so even a collection-only
    run left a directory behind.
    """
    TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("TMPDIR", str(TEST_TMP_ROOT))
    return TEST_TMP_ROOT


# The corpus fixtures these tests need live outside the repository and
# are not shipped with it. Absent fixtures must SKIP, not fail: a
# reviewer cloning the repo got 6 red tests that had nothing to do with
# the code (audit finding 4.3).
FIXTURES_PRESENT = (PAIR_LIB.is_file() and PAIR_CONT.is_file()
                    and ATOMS_JSONL.is_file() and OLD_ATOMS_JSONL.is_file())
MISSING = [str(p) for p in (PAIR_LIB, PAIR_CONT, ATOMS_JSONL, OLD_ATOMS_JSONL)
           if not p.is_file()]
NEEDS_FIXTURES = unittest.skipUnless(
    FIXTURES_PRESENT,
    "corpus fixtures not present (%d missing, e.g. %s); these are "
    "machine-local inputs, not repository content"
    % (len(MISSING), MISSING[0] if MISSING else ""))

PAIR_HEAD = "0cdaad1cb42cc23e29814038b655ed2b98aa8e59e3a9687571b3a41eee89bb5d"


class MigrationCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(
            prefix="onestore-mig-", dir=str(_tmp_root()))
        self.dir = Path(self.tmp.name)
        self.db = str(self.dir / "agios_store.db")

    def tearDown(self):
        self.tmp.cleanup()

    # -- full ingest of the fresh re-extraction -----------------------
    @NEEDS_FIXTURES
    def test_reextract_matches_pair_atom_ids(self):
        """The gated re-extraction reproduces the pair's atoms exactly:
        same 7,615 ids, 0 missing, 0 extra — zero drift (Option A)."""
        def ids(path):
            with open(path, encoding="utf-8") as fh:
                return {json.loads(line)["id"] for line in fh if line.strip()}
        fresh_ids = ids(ATOMS_JSONL)
        old_ids = ids(OLD_ATOMS_JSONL)
        self.assertEqual(len(fresh_ids), 7615)
        self.assertEqual(fresh_ids, old_ids)

    @NEEDS_FIXTURES
    def test_full_ingest_7615_atoms_zero_duplicates(self):
        summary = one_store.ingest_file(
            str(ATOMS_JSONL), self.db, batch_size=1000)
        self.assertEqual(summary["received"], 7615)
        self.assertEqual(summary["stored_new"], 7615)
        self.assertEqual(summary["skipped_duplicate"], 0)
        self.assertEqual(summary["batches"], 8)  # 7x1000 + 615
        st = one_store.stats(self.db)
        self.assertEqual(st["atoms"], 7615)
        self.assertEqual(st["sources"], 36)
        self.assertEqual(st["fts_rows"], 7615)
        self.assertEqual(st["integrity"], "ok")
        self.assertEqual(st["foreign_key_violations"], 0)
        self.assertEqual(st["defensive"], 2)
        # The F2 near-dup layer runs on the normal ingest path: the
        # corpus contains re-attestations, so 44 atoms auto-merge
        # (Jaccard >= 0.95 or identical normalised text) and 194 are
        # flagged for human review. The migration path (decisions
        # suppressed, see test_migrate_from_pair_end_to_end) stays
        # all-active — the pair's own state.
        self.assertEqual(st["by_status"],
                         {"active": 7377, "needs_review": 194,
                          "superseded": 44})
        self.assertEqual(st["needs_review"], 194)
        # Every atom is stamped by the gated extractor (Option A).
        self.assertEqual(st["by_version"], {"extractor/1.1": 7615})
        # Re-ingest: 0 new atoms (idempotent by deterministic id).
        summary2 = one_store.ingest_file(
            str(ATOMS_JSONL), self.db, batch_size=1000)
        self.assertEqual(summary2["received"], 7615)
        self.assertEqual(summary2["stored_new"], 0)
        self.assertEqual(summary2["skipped_duplicate"], 7615)
        self.assertEqual(one_store.stats(self.db)["atoms"], 7615)

    @NEEDS_FIXTURES
    def test_full_store_ledger_valid_and_readback(self):
        one_store.ingest_file(
            str(ATOMS_JSONL), self.db, batch_size=1000)
        chain = one_store.verify_chain(self.db)
        self.assertTrue(chain["valid"])
        self.assertIsNone(chain["failed_seq"])
        # 7,615 atom_stored + 8 ingest batch events + 44 atom_merged
        # + 194 near_duplicate_flagged (F2 decisions on this path).
        self.assertEqual(chain["events"], 7615 + 8 + 44 + 194)
        # Read-back: first atom by id, a defensive atom, last atom by id.
        conn = one_store.connect(self.db)
        try:
            first = conn.execute(
                "SELECT id FROM atoms ORDER BY id LIMIT 1").fetchone()["id"]
            last = conn.execute(
                "SELECT id FROM atoms ORDER BY id DESC LIMIT 1").fetchone()["id"]
            defensive = [r["id"] for r in conn.execute(
                "SELECT id FROM atoms WHERE defensive = 1")]
        finally:
            conn.close()
        self.assertEqual(len(defensive), 2)
        for aid in [first, last, *defensive]:
            rb = one_store.readback(aid, self.db)
            self.assertIsNotNone(rb["atom"])
            self.assertEqual(rb["atom"]["id"], aid)
            self.assertEqual(len(rb["sources"]), 1)
            # Source counter reconciles with the real atom count.
            src = rb["sources"][0]
            conn2 = one_store.connect(self.db)
            try:
                actual = conn2.execute(
                    "SELECT COUNT(*) FROM atoms WHERE source_sha256 = ?"
                    " AND source_path = ?",
                    (src["source_sha256"], src["source_path"])).fetchone()[0]
            finally:
                conn2.close()
            self.assertEqual(src["atom_count"], actual)
            kinds = [e["kind"] for e in rb["events"]]
            self.assertIn("atom_stored", kinds)
            self.assertIn("ingest", kinds)
            # Content hash re-verified against the canonical rule.
            self.assertEqual(
                rb["atom"]["content_hash"],
                one_store.content_hash_for(rb["atom"]["content"]))
            self.assertEqual(
                rb["atom"]["id"],
                one_store.atom_id_for(rb["atom"]["content"]))
        # FTS: XOVEI finds atoms, and the count matches the pair's
        # search on the same term (read-only check against the pair).
        pair_lib = sqlite3.connect("file:%s?mode=ro" % PAIR_LIB, uri=True)
        try:
            pair_n = pair_lib.execute(
                "SELECT COUNT(*) FROM atoms_fts f JOIN atoms a"
                " ON a.rowid = f.rowid"
                " WHERE atoms_fts MATCH '\"XOVEI\"'").fetchone()[0]
        finally:
            pair_lib.close()
        self.assertEqual(
            len(one_store.search(self.db, "XOVEI", limit=100000)), pair_n)
        self.assertGreater(pair_n, 0)

    # -- migrate_from_pair end to end -----------------------------------
    @NEEDS_FIXTURES
    def test_migrate_from_pair_end_to_end(self):
        dest = str(self.dir / "migrated.db")
        report = one_store.migrate_from_pair(
            str(PAIR_LIB), str(PAIR_CONT), str(ATOMS_JSONL), dest,
            batch_size=1000)
        self.assertTrue(report["passed"], json.dumps(report["checks"], indent=2))
        self.assertEqual(report["schema_version"], "onestore-1")
        self.assertEqual(report["migrated_from"], "dualdb-1")
        self.assertEqual(report["events_copied"], 7617)
        self.assertEqual(report["links_copied"], 0)
        self.assertEqual(report["migration_event_seq"], 7618)
        self.assertEqual(report["ingest"]["stored_new"], 7615)
        self.assertEqual(report["ingest"]["received"], 7615)
        # Pair fingerprints recorded.
        self.assertEqual(
            report["pair_fingerprint"]["ledger_head"], PAIR_HEAD)
        self.assertEqual(report["pair_fingerprint"]["atoms"], 7615)
        self.assertEqual(report["pair_fingerprint"]["events"], 7617)
        # The recorded fingerprints are the on-disk file hashes —
        # verifiable with sha256sum on the pair files themselves
        # (distinct from the backup-copy hashes, which the SQLite
        # backup API rewrites at the byte level).
        self.assertEqual(report["pair_fingerprint"]["atomic_library_sha256"],
                         one_store._sha256_file(str(PAIR_LIB)))
        self.assertEqual(report["pair_fingerprint"]["continuity_sha256"],
                         one_store._sha256_file(str(PAIR_CONT)))
        # Every checklist check passed (V-12 is the documented
        # not-run-here item — it is run live below, so it must be
        # the only False one, and its detail must say so).
        failed = {k: v for k, v in report["checks"].items()
                  if not v["passed"]}
        self.assertEqual(set(failed), {"V-12"})
        self.assertIn("not run here", failed["V-12"]["detail"])
        # Chain: valid, 7,618 events; head before the migration event
        # is the pair's head.
        chain = one_store.verify_chain(dest)
        self.assertTrue(chain["valid"])
        self.assertEqual(chain["events"], 7618)
        self.assertEqual(chain["head"], report["migration_event_hash"])
        conn = one_store.connect(dest)
        try:
            prev = conn.execute(
                "SELECT hash FROM events WHERE seq = 7617").fetchone()["hash"]
            mig = conn.execute(
                "SELECT * FROM events WHERE seq = 7618").fetchone()
        finally:
            conn.close()
        self.assertEqual(prev, PAIR_HEAD)
        self.assertEqual(mig["kind"], "migration")
        payload = json.loads(mig["payload"])
        # Option A: stamped by the gated extractor, fresh run id.
        self.assertEqual(payload["extractor_version"], "extractor/1.1")
        self.assertEqual(payload["ingest_run_id"], "reextract-20261202")
        # The pair's run id is recorded as documented history, so
        # the copied ingest events' run_id is not dangling (V-7).
        self.assertEqual(payload["previous_run_id"], "run1-20261201")
        self.assertEqual(report["previous_run_id"], "run1-20261201")
        self.assertEqual(payload["from_schema"], "dualdb-1")
        self.assertEqual(payload["to_schema"], "onestore-1")
        self.assertEqual(payload["deltas_vs_pair"],
                         {"atoms_before": 7615, "atoms_after": 7615,
                          "missing": 0, "extra": 0})
        # Report-level deltas agree.
        self.assertEqual(report["deltas"]["atoms_missing_vs_pair"], [])
        self.assertEqual(report["deltas"]["atoms_extra_vs_pair"], [])
        self.assertEqual(report["deltas"]["run_id"], "reextract-20261202")
        self.assertEqual(report["deltas"]["by_version"],
                         {"extractor/1.1": 7615})
        # schema_meta provenance + migration_history row.
        self.assertEqual(one_store.schema_version(dest), "onestore-1")
        hist = one_store.migration_history(dest)
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["version"], "onestore-1")
        self.assertEqual(hist[0]["from_version"], "dualdb-1")
        self.assertEqual(hist[0]["method"], "re-ingest")
        # V-12 live proof: re-ingest the same fresh file, 0 new atoms.
        summary = one_store.ingest_file(
            str(ATOMS_JSONL), dest, batch_size=1000)
        self.assertEqual(summary["stored_new"], 0)
        self.assertEqual(summary["skipped_duplicate"], 7615)
        # The pair was not modified: fingerprints still match.
        fp = one_store._fingerprint_pair(str(PAIR_LIB), str(PAIR_CONT))
        self.assertEqual(fp["atomic_library_sha256"],
                         report["pair_fingerprint"]["atomic_library_sha256"])
        self.assertEqual(fp["continuity_sha256"],
                         report["pair_fingerprint"]["continuity_sha256"])
        # Backup / restore drill (V-11) on the migrated store.
        bak = one_store.backup(dest, str(self.dir / "bak"))
        self.assertTrue(bak["restore_check"]["passed"])

    @NEEDS_FIXTURES
    def test_migrate_rejects_pregate_jsonl(self):
        # Q1 ruling: the pre-gate atoms.jsonl has no extractor_version
        # / confidence and must be rejected by the migration — no
        # exemption exists anywhere in the module.
        dest = str(self.dir / "rejected.db")
        with self.assertRaises(one_store.IngestError):
            one_store.migrate_from_pair(
                str(PAIR_LIB), str(PAIR_CONT), str(OLD_ATOMS_JSONL), dest)
        # The failed migration left no usable store behind (the
        # destination was created by initialize, then ingest failed
        # before any write — 0 atoms).
        self.assertEqual(one_store.stats(dest)["atoms"], 0)

    def test_migrate_refuses_existing_destination(self):
        dest = str(self.dir / "exists.db")
        one_store.initialize(dest)
        with self.assertRaises(MigrationError):
            one_store.migrate_from_pair(
                str(PAIR_LIB), str(PAIR_CONT), str(ATOMS_JSONL), dest)

    # -- schema version / migration round-trip ---------------------------
    def test_schema_migration_round_trip(self):
        # Build a small migrated store first (fast path: 2 atoms via
        # the normal ingest, then stamp it as a migration target by
        # hand is NOT done — instead migrate a tiny pair-like input
        # is overkill; use a fresh store born onestore-1 and register
        # a test migration onestore-1 -> onestore-2).
        a1 = one_store.make_atom(
            "Migration probe atom one.", "text", "/s/a.md", "a" * 64,
            "run-mig", "2026-12-02T00:00:00Z")
        a2 = one_store.make_atom(
            "Migration probe atom two.", "text", "/s/b.md", "b" * 64,
            "run-mig", "2026-12-02T00:00:00Z")
        path = str(self.dir / "probe.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            for a in (a1, a2):
                fh.write(json.dumps(a) + "\n")
        one_store.ingest_file(path, self.db)
        before = one_store.verify_chain(self.db)
        self.assertTrue(before["valid"])
        self.assertEqual(one_store.schema_version(self.db), "onestore-1")

        def add_probe_column(conn):
            conn.execute(
                "ALTER TABLE atoms ADD COLUMN migration_probe TEXT")
            conn.execute(
                "UPDATE atoms SET migration_probe = 'ok'")

        one_store.register_migration(
            "onestore-1", "onestore-2", add_probe_column,
            "Test migration: add atoms.migration_probe (additive-only,"
            " backfilled 'ok'); no data moved, no hashes rewritten.")
        try:
            result = one_store.apply_migrations(self.db, "onestore-2")
            self.assertEqual(result["from"], "onestore-1")
            self.assertEqual(result["to"], "onestore-2")
            self.assertEqual(result["applied"], ["onestore-2"])
            self.assertEqual(one_store.schema_version(self.db), "onestore-2")
            hist = one_store.migration_history(self.db)
            self.assertEqual(len(hist), 1)
            self.assertEqual(hist[0]["version"], "onestore-2")
            self.assertEqual(hist[0]["from_version"], "onestore-1")
            conn = one_store.connect(self.db)
            try:
                probes = {r["migration_probe"] for r in conn.execute(
                    "SELECT migration_probe FROM atoms")}
                self.assertEqual(probes, {"ok"})
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM atoms").fetchone()[0],
                    2)
            finally:
                conn.close()
            # Data intact, ledger still valid after migration.
            after = one_store.verify_chain(self.db)
            self.assertTrue(after["valid"])
            self.assertEqual(after["events"], before["events"])
            self.assertEqual(after["head"], before["head"])
            # Re-applying to the same target is a no-op.
            result2 = one_store.apply_migrations(self.db, "onestore-2")
            self.assertEqual(result2["applied"], [])
            # A gap (no onestore-2 -> onestore-4 step) is refused.
            with self.assertRaises(MigrationError):
                one_store.apply_migrations(self.db, "onestore-4")
            # Re-registering the same step is refused.
            with self.assertRaises(MigrationError):
                one_store.register_migration(
                    "onestore-1", "onestore-2", add_probe_column, "again")
        finally:
            one_store.MIGRATION_REGISTRY.pop(("onestore-1", "onestore-2"),
                                             None)


if __name__ == "__main__":
    unittest.main()
