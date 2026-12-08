"""Tests: local SQLite storage adapter (inventory B3/B5, Tier 1).

All fixtures are scratch SQLite copies in tmp — never the live
one-store file, never a phone/Lenovo database.
"""

import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from amacg.storage.common import StorageError, read_manifest
from amacg.storage.local_sqlite import LocalSqliteAdapter

RECORD = {"record_id": "rec-001", "kind": "continuity_event",
          "payload": {"sequence_no": 99, "event_type": "gateway.note",
                      "title": "test record"}}


class TestLocalSqliteWriteRead(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="storage-local-")
        self.db = os.path.join(self.tmp, "store.db")
        self.manifest = os.path.join(self.tmp, "manifest.jsonl")
        self.adapter = LocalSqliteAdapter(
            self.db, manifest_path=self.manifest)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_write_then_read_returns_provenance(self):
        out = self.adapter.write(dict(RECORD))
        self.assertEqual(out["outcome"], "written")
        record = self.adapter.read("rec-001")
        self.assertEqual(record["payload"], RECORD["payload"])
        prov = record["provenance"]
        self.assertEqual(prov["location"], "local")
        self.assertEqual(prov["inventory_ref"], "B3")
        self.assertEqual(prov["adapter"], "local_sqlite")
        self.assertEqual(prov["approval_status"], "in-assignment")
        self.assertEqual(prov["content_sha256"],
                         record["content_sha256"])
        from amacg.canonical import canonical_json, sha256_hex
        self.assertEqual(
            record["content_sha256"],
            sha256_hex(canonical_json(RECORD["payload"])))

    def test_write_records_manifest_entry(self):
        self.adapter.write(dict(RECORD))
        entries = read_manifest(self.manifest)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["kind"], "write")
        self.assertEqual(entries[0]["outcome"], "written")
        self.assertEqual(entries[0]["record_id"], "rec-001")

    def test_idempotent_replay_writes_nothing_twice(self):
        key = "11111111-1111-4111-8111-111111111111"
        first = self.adapter.write(dict(RECORD), idempotency_key=key)
        second = self.adapter.write(
            {"record_id": "rec-OTHER", "kind": "continuity_event",
             "payload": {"sequence_no": 100}},
            idempotency_key=key)
        self.assertFalse(first["replayed"])
        self.assertTrue(second["replayed"])
        self.assertEqual(second["record"]["record_id"], "rec-001")
        self.assertEqual(len(self.adapter.list_records()), 1)

    def test_duplicate_record_id_without_key_is_rejected(self):
        self.adapter.write(dict(RECORD))
        with self.assertRaises(StorageError) as ctx:
            self.adapter.write(dict(RECORD))
        self.assertEqual(ctx.exception.code, "validation_failed")
        self.assertEqual(ctx.exception.http_status, 400)

    def test_read_missing_record_is_404(self):
        self.adapter.write(dict(RECORD))
        with self.assertRaises(StorageError) as ctx:
            self.adapter.read("no-such-record")
        self.assertEqual(ctx.exception.code, "storage_unavailable")
        self.assertEqual(ctx.exception.http_status, 404)

    def test_missing_store_file_is_404(self):
        adapter = LocalSqliteAdapter(
            os.path.join(self.tmp, "absent.db"))
        with self.assertRaises(StorageError) as ctx:
            adapter.read("rec-001")
        self.assertEqual(ctx.exception.http_status, 404)

    def test_delete_is_refused(self):
        with self.assertRaises(StorageError) as ctx:
            self.adapter.delete("rec-001")
        self.assertEqual(ctx.exception.code, "delete_refused")

    def test_b5_inventory_ref(self):
        adapter = LocalSqliteAdapter(self.db, inventory_ref="B5")
        adapter.write(dict(RECORD))
        record = adapter.read("rec-001")
        self.assertEqual(record["provenance"]["inventory_ref"], "B5")


class TestLocalSqliteSnapshot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="storage-snap-")
        self.db = os.path.join(self.tmp, "store.db")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_wal_db(self):
        """WAL-mode DB: batch 1 checkpointed, batch 2 committed but
        still only in -wal (connection kept open so the last close
        does not checkpoint it away)."""
        conn = sqlite3.connect(self.db)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
        conn.execute("INSERT INTO t VALUES (1, 'batch1')")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.execute("INSERT INTO t VALUES (2, 'batch2')")
        conn.commit()
        wal = self.db + "-wal"
        self.assertTrue(os.path.exists(wal))
        self.assertGreater(os.path.getsize(wal), 0)
        return conn

    def test_backup_api_captures_uncheckpointed_wal_rows(self):
        conn = self._make_wal_db()
        try:
            adapter = LocalSqliteAdapter(self.db)
            dest_dir = os.path.join(self.tmp, "snaps")
            report = adapter.snapshot(dest_dir, label="wal-test")
            check = sqlite3.connect(report["dest"])
            try:
                rows = check.execute(
                    "SELECT id FROM t ORDER BY id").fetchall()
            finally:
                check.close()
            self.assertEqual([r[0] for r in rows], [1, 2])
            self.assertTrue(report["verified"])
            self.assertEqual(report["counts"]["t"], 2)
        finally:
            conn.close()

    def test_cp_of_live_wal_db_drops_uncheckpointed_rows(self):
        """The reason the backup API is mandatory: `cp` on a live
        WAL-mode DB silently drops committed transactions still in
        -wal. This test proves the failure shape on a fixture."""
        conn = self._make_wal_db()
        try:
            copied = os.path.join(self.tmp, "copied.db")
            shutil.copyfile(self.db, copied)
            check = sqlite3.connect(copied)
            try:
                rows = check.execute(
                    "SELECT id FROM t ORDER BY id").fetchall()
            finally:
                check.close()
            # The cp copy opens and passes integrity_check — and is
            # short. That is the dangerous shape.
            self.assertEqual([r[0] for r in rows], [1])
            integrity = sqlite3.connect(copied)
            try:
                self.assertEqual(
                    integrity.execute("PRAGMA integrity_check")
                    .fetchone()[0], "ok")
            finally:
                integrity.close()
        finally:
            conn.close()

    def test_snapshot_of_missing_store_is_404(self):
        adapter = LocalSqliteAdapter(
            os.path.join(self.tmp, "absent.db"))
        with self.assertRaises(StorageError) as ctx:
            adapter.snapshot(os.path.join(self.tmp, "snaps"))
        self.assertEqual(ctx.exception.http_status, 404)

    def test_snapshot_of_corrupt_store_is_refused(self):
        with open(self.db, "wb") as handle:
            handle.write(b"not a sqlite database at all" * 10)
        adapter = LocalSqliteAdapter(self.db)
        with self.assertRaises(StorageError) as ctx:
            adapter.snapshot(os.path.join(self.tmp, "snaps"))
        self.assertEqual(ctx.exception.code, "storage_corrupt")

    def test_count_mismatch_quarantines_never_deletes(self):
        import amacg.storage.local_sqlite as mod
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO t VALUES (1), (2), (3)")
        conn.commit()
        conn.close()
        adapter = LocalSqliteAdapter(self.db)
        real_counts = mod._table_counts
        calls = {"n": 0}

        def tampered(conn):
            calls["n"] += 1
            counts = real_counts(conn)
            if calls["n"] == 2:
                counts = dict(counts)
                counts["t"] = 999
            return counts

        dest_dir = os.path.join(self.tmp, "snaps")
        mod._table_counts = tampered
        try:
            with self.assertRaises(StorageError) as ctx:
                adapter.snapshot(dest_dir, label="q-test")
        finally:
            mod._table_counts = real_counts
        self.assertEqual(ctx.exception.code, "storage_corrupt")
        quarantined = [n for n in os.listdir(dest_dir)
                       if ".QUARANTINED-" in n]
        self.assertEqual(len(quarantined), 1)
        # The quarantined file still exists (never deleted).
        self.assertTrue(os.path.exists(
            os.path.join(dest_dir, quarantined[0])))
        self.assertEqual(
            [e for e in adapter.manifest_entries
             if e["kind"] == "quarantine"][0]["outcome"], "quarantined")


class TestLocalSqliteVerify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="storage-verify-")
        self.db = os.path.join(self.tmp, "store.db")
        self.adapter = LocalSqliteAdapter(self.db)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_verify_missing_store_is_fail(self):
        result = self.adapter.verify()
        self.assertEqual(result["verdict"], "FAIL")

    def test_verify_without_snapshot_is_unverified(self):
        self.adapter.write(dict(RECORD))
        result = self.adapter.verify()
        # Integrity ok, but no snapshot + restore check exists: a
        # copy is not a proven backup (worker-B §2.7).
        self.assertEqual(result["verdict"], "UNVERIFIED")

    def test_verify_after_snapshot_is_current(self):
        self.adapter.write(dict(RECORD))
        self.adapter.snapshot(os.path.join(self.tmp, "snaps"))
        result = self.adapter.verify()
        self.assertEqual(result["verdict"], "CURRENT")

    def test_verify_corrupt_store_is_fail(self):
        with open(self.db, "wb") as handle:
            handle.write(b"\x00" * 64)
        result = self.adapter.verify()
        self.assertEqual(result["verdict"], "FAIL")


if __name__ == "__main__":
    unittest.main()
