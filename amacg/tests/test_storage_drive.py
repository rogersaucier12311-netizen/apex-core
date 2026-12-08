"""Tests: Google Drive storage adapter (inventory B10/B11).

Read-mostly, stage-only writes, never delete. No network, no
credentials, no live account — the fake facade only.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from amacg.storage.common import StorageError
from amacg.storage.drive import DriveAdapter, FakeDriveFacade

MAIN_FILE = b"corpus content from main account"
APEX_FILE = b"module library content from apex account"

RECORD = {"record_id": "/continuity/rec-001.json",
          "kind": "continuity_event",
          "payload": {"sequence_no": 99, "event_type": "gateway.note"}}


def make_facade(**kwargs):
    return FakeDriveFacade(
        files={"/corpus/master.md": (MAIN_FILE, "main"),
               "/apex/modules/xovei.py": (APEX_FILE, "apex"),
               "/takeout-20261126T151356Z-001.zip": (b"zipbytes", "main")},
        **kwargs)


class TestDriveRead(unittest.TestCase):
    def setUp(self):
        self.adapter = DriveAdapter(make_facade())

    def test_read_main_account_carries_b10(self):
        record = self.adapter.read("/corpus/master.md")
        self.assertEqual(record["provenance"]["inventory_ref"], "B10")
        self.assertEqual(record["account"], "main")
        self.assertEqual(record["content"], MAIN_FILE)

    def test_read_apex_account_carries_b11(self):
        record = self.adapter.read("/apex/modules/xovei.py")
        self.assertEqual(record["provenance"]["inventory_ref"], "B11")
        self.assertEqual(record["account"], "apex")
        self.assertEqual(record["content"], APEX_FILE)

    def test_takeout_read_flags_incomplete(self):
        record = self.adapter.read("/takeout-20261126T151356Z-001.zip")
        # The live Nov 18 Takeout set is incomplete (B10).
        self.assertIn("takeout_complete", record)
        self.assertFalse(record["takeout_complete"])

    def test_read_missing_path_is_404(self):
        with self.assertRaises(StorageError) as ctx:
            self.adapter.read("/no/such/file")
        self.assertEqual(ctx.exception.http_status, 404)

    def test_list_records(self):
        rows = self.adapter.list_records("/")
        self.assertEqual(len(rows), 3)
        refs = {r["record_id"]: r["provenance"]["inventory_ref"]
                for r in rows}
        self.assertEqual(refs["/corpus/master.md"], "B10")
        self.assertEqual(refs["/apex/modules/xovei.py"], "B11")


class TestDriveWriteIsStageOnly(unittest.TestCase):
    def setUp(self):
        self.facade = make_facade()
        self.adapter = DriveAdapter(self.facade)

    def test_write_stages_never_uploads_live(self):
        out = self.adapter.write(dict(RECORD))
        self.assertEqual(out["outcome"], "staged")
        # Staged into the facade's staging area only.
        self.assertIn("/continuity/rec-001.json", self.facade.staged)
        self.assertNotIn("/continuity/rec-001.json", self.facade.files)
        self.assertEqual(
            self.adapter.manifest_entries[0]["outcome"], "staged")

    def test_write_replay_stages_once(self):
        key = "22222222-2222-4222-8222-222222222222"
        first = self.adapter.write(dict(RECORD), idempotency_key=key)
        second = self.adapter.write(dict(RECORD), idempotency_key=key)
        self.assertFalse(first["replayed"])
        self.assertTrue(second["replayed"])
        self.assertEqual(len(self.facade.staged), 1)

    def test_write_unreachable_reports_unavailable(self):
        adapter = DriveAdapter(FakeDriveFacade(reachable=False))
        with self.assertRaises(StorageError) as ctx:
            adapter.write(dict(RECORD))
        self.assertEqual(ctx.exception.code, "storage_unavailable")


class TestDriveVerifyAndRefusals(unittest.TestCase):
    def test_verify_is_unverified_with_takeout_flag(self):
        adapter = DriveAdapter(make_facade())
        result = adapter.verify()
        self.assertEqual(result["verdict"], "UNVERIFIED")
        takeout = [c for c in result["checks"]
                   if c["name"] == "takeout_complete"][0]
        self.assertFalse(takeout["detail"]["takeout_complete"])

    def test_verify_unreachable_is_fail(self):
        adapter = DriveAdapter(FakeDriveFacade(reachable=False))
        self.assertEqual(adapter.verify()["verdict"], "FAIL")

    def test_delete_is_refused(self):
        adapter = DriveAdapter(make_facade())
        with self.assertRaises(StorageError) as ctx:
            adapter.delete("/corpus/master.md")
        self.assertEqual(ctx.exception.code, "delete_refused")

    def test_snapshot_is_unsupported(self):
        adapter = DriveAdapter(make_facade())
        with self.assertRaises(StorageError) as ctx:
            adapter.snapshot("/tmp")
        self.assertEqual(ctx.exception.code, "unsupported_location")


if __name__ == "__main__":
    unittest.main()
