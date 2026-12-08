"""Tests: Dropbox storage adapter (inventory B9).

The fake facade defaults to the live degraded state (221.99% full,
sync paused, uploads blocked) so the skip-and-record path is the
default exercise. No network, no credentials, no live account.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from amacg.storage.common import StorageError, read_manifest
from amacg.storage.dropbox import DropboxAdapter, FakeDropboxFacade

RECORD = {"record_id": "/continuity/rec-001.json",
          "kind": "continuity_event",
          "payload": {"sequence_no": 99, "event_type": "gateway.note"}}


class TestDropboxOverQuota(unittest.TestCase):
    """Live state (B9): 221.99% full, sync paused, uploads blocked."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="storage-dropbox-")
        self.manifest = os.path.join(self.tmp, "manifest.jsonl")
        # Default facade == live degraded state.
        self.facade = FakeDropboxFacade()
        self.adapter = DropboxAdapter(self.facade,
                                      manifest_path=self.manifest)

    def test_write_is_skipped_not_an_error(self):
        out = self.adapter.write(dict(RECORD))
        self.assertEqual(out["outcome"], "skipped")
        self.assertEqual(out["reason"], "dropbox_over_quota")
        self.assertEqual(out["content_sha256"] is not None, True)
        # Nothing was attempted against the store.
        self.assertEqual(self.facade.put_calls, 0)
        self.assertEqual(self.facade.files, {})

    def test_skip_is_recorded_in_manifest(self):
        self.adapter.write(dict(RECORD))
        entries = read_manifest(self.manifest)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["outcome"], "skipped")
        self.assertEqual(entries[0]["reason"], "dropbox_over_quota")
        self.assertEqual(entries[0]["detail"]["used_percent"], 221.99)

    def test_verify_reports_unverified_with_quota_visible(self):
        result = self.adapter.verify()
        self.assertEqual(result["verdict"], "UNVERIFIED")
        quota = [c for c in result["checks"] if c["name"] == "quota"][0]
        self.assertFalse(quota["ok"])
        self.assertEqual(quota["detail"]["used_percent"], 221.99)


class TestDropboxWithHeadroom(unittest.TestCase):
    """Future state (owner-confirmed headroom): writes go through."""

    def setUp(self):
        self.facade = FakeDropboxFacade(
            used_percent=10.0, sync_paused=False, uploads_blocked=False)
        self.adapter = DropboxAdapter(self.facade)

    def test_write_goes_through_with_provenance(self):
        out = self.adapter.write(dict(RECORD))
        self.assertEqual(out["outcome"], "written")
        record = out["record"]
        self.assertEqual(record["provenance"]["location"], "dropbox")
        self.assertEqual(record["provenance"]["inventory_ref"], "B9")
        self.assertEqual(record["provenance"]["approval_status"],
                         "in-assignment")
        self.assertEqual(record["content_sha256"],
                         record["provenance"]["content_sha256"])

    def test_read_returns_content_and_provenance(self):
        self.adapter.write(dict(RECORD))
        record = self.adapter.read("/continuity/rec-001.json")
        self.assertEqual(record["byte_size"], len(record["content"]))
        self.assertEqual(record["provenance"]["inventory_ref"], "B9")
        from amacg.canonical import canonical_json
        self.assertEqual(record["content"],
                         canonical_json(RECORD["payload"]).encode("utf-8"))

    def test_read_missing_path_is_404(self):
        with self.assertRaises(StorageError) as ctx:
            self.adapter.read("/no/such/file.json")
        self.assertEqual(ctx.exception.http_status, 404)

    def test_list_records(self):
        self.adapter.write(dict(RECORD))
        rows = self.adapter.list_records("/continuity/")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["record_id"], "/continuity/rec-001.json")


class TestDropboxUnreachable(unittest.TestCase):
    def setUp(self):
        self.facade = FakeDropboxFacade(reachable=False)
        self.adapter = DropboxAdapter(self.facade)

    def test_write_skips_and_records(self):
        out = self.adapter.write(dict(RECORD))
        self.assertEqual(out["outcome"], "skipped")
        self.assertEqual(out["reason"], "dropbox_unreachable")
        self.assertEqual(self.facade.put_calls, 0)
        self.assertEqual(
            self.adapter.manifest_entries[0]["reason"],
            "dropbox_unreachable")

    def test_read_reports_unavailable(self):
        with self.assertRaises(StorageError) as ctx:
            self.adapter.read("/continuity/rec-001.json")
        self.assertEqual(ctx.exception.code, "dropbox_unreachable")

    def test_verify_is_fail(self):
        result = self.adapter.verify()
        self.assertEqual(result["verdict"], "FAIL")


class TestDropboxNeverDeletes(unittest.TestCase):
    def test_delete_is_refused(self):
        adapter = DropboxAdapter(FakeDropboxFacade())
        with self.assertRaises(StorageError) as ctx:
            adapter.delete("/continuity/rec-001.json")
        self.assertEqual(ctx.exception.code, "delete_refused")

    def test_snapshot_is_unsupported(self):
        adapter = DropboxAdapter(FakeDropboxFacade())
        with self.assertRaises(StorageError) as ctx:
            adapter.snapshot("/tmp")
        self.assertEqual(ctx.exception.code, "unsupported_location")


if __name__ == "__main__":
    unittest.main()
