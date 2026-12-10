"""Tests: expansion adapters + location registry (Batch 2, PROPOSED).

Covers the four expansion locations (github B14/B15, staged_payloads
B13, takeout B12, phone_lenovo B7), the location registry
(``register_location`` + one record per location + approval status),
and the unreviewed second Supabase project (B20: no adapter, never
a target). All fixtures are scratch dirs/files in tmp.
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from amacg.storage.common import (
    LOCATIONS,
    StorageError,
    location_record,
    register_location,
)
from amacg.storage.dispatch import storage_dispatch
from amacg.storage.github import FakeRepoFacade, GitHubAdapter
from amacg.storage.phone_lenovo import PhoneLenovoAdapter
from amacg.storage.registry import (
    clear_backends,
    get_backend,
    register_backend,
)
from amacg.storage.staged_payloads import (
    StagedPayloadAdapter,
    validate_payload_shape,
)
from amacg.storage.takeout import TakeoutAdapter

PAYLOAD = {"tasks": [{"task_id": "t-1", "title": "t",
                      "priority": 50}],
           "events": [{"event_id": "e-1", "event_type": "gateway.note"}]}


class TestLocationRegistry(unittest.TestCase):
    def test_original_four_are_in_assignment(self):
        for name in ("supabase", "local", "dropbox", "drive"):
            self.assertEqual(LOCATIONS[name]["approval_status"],
                             "in-assignment", name)

    def test_expansions_are_proposed(self):
        for name in ("github", "staged_payloads", "takeout",
                     "phone_lenovo"):
            self.assertEqual(LOCATIONS[name]["approval_status"],
                             "proposed", name)

    def test_second_supabase_is_unknown_with_no_adapter(self):
        record = location_record("second_supabase")
        self.assertEqual(record["approval_status"], "unknown")
        self.assertIsNone(record["adapter"])
        self.assertEqual(record["inventory_refs"], ("B20",))
        with self.assertRaises(StorageError) as ctx:
            get_backend("second_supabase")
        self.assertEqual(ctx.exception.code, "storage_unavailable")

    def test_register_location_adds_a_record(self):
        record = register_location(
            "test_location_xyz", "test_adapter", ["B16"],
            "B16 local corpus working copy (test record)",
            approval_status="proposed")
        try:
            self.assertEqual(record["approval_status"], "proposed")
            self.assertEqual(LOCATIONS["test_location_xyz"], record)
            self.assertEqual(location_record("test_location_xyz"),
                             record)
        finally:
            del LOCATIONS["test_location_xyz"]

    def test_register_location_rejects_duplicates_and_bad_refs(self):
        with self.assertRaises(ValueError):
            register_location("local", "x", ["B3"], "dup")
        with self.assertRaises(ValueError):
            register_location("nope", "x", [], "no refs")
        with self.assertRaises(ValueError):
            register_location("nope", "x", ["B3"], "n",
                              approval_status="approved")

    def test_every_location_has_inventory_provenance(self):
        for name, record in LOCATIONS.items():
            self.assertTrue(record["inventory_refs"], name)
            self.assertTrue(record["inventory_note"], name)
            self.assertIn(record["approval_status"],
                          ("in-assignment", "proposed", "unknown"), name)


class TestGitHubAdapter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="storage-github-")
        self.repo = os.path.join(self.tmp, "apex-core")
        self.facade = FakeRepoFacade(self.repo, repo_name="apex-core")
        self.adapter = GitHubAdapter(self.facade)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_write_stages_a_file_never_pushes(self):
        out = self.adapter.write(
            {"record_id": "batch2-payload", "kind": "continuity_payload",
             "payload": PAYLOAD})
        self.assertEqual(out["outcome"], "staged")
        self.assertFalse(self.facade.pushed)
        staged = os.path.join(
            self.repo, "staged-payloads", "batch2-payload.json")
        self.assertTrue(os.path.exists(staged))
        with open(staged, "r", encoding="utf-8") as handle:
            stored = json.load(handle)
        self.assertEqual(stored["payload"], PAYLOAD)
        self.assertEqual(
            out["record"]["provenance"]["inventory_ref"], "B14")
        self.assertEqual(
            out["record"]["provenance"]["approval_status"], "proposed")

    def test_write_rejects_bad_continuity_payload_shape(self):
        with self.assertRaises(StorageError) as ctx:
            self.adapter.write(
                {"record_id": "bad", "kind": "continuity_payload",
                 "payload": {"tasks": []}})
        self.assertEqual(ctx.exception.code, "validation_failed")

    def test_read_after_stage(self):
        self.adapter.write(
            {"record_id": "batch2-payload", "kind": "continuity_payload",
             "payload": PAYLOAD})
        record = self.adapter.read("staged-payloads/batch2-payload.json")
        self.assertEqual(record["repo"], "apex-core")
        self.assertEqual(record["provenance"]["inventory_ref"], "B14")

    def test_proof_of_work_repo_carries_b15(self):
        facade = FakeRepoFacade(os.path.join(self.tmp, "pow"),
                                repo_name="proof-of-work")
        adapter = GitHubAdapter(facade)
        out = adapter.write({"record_id": "proof-1", "kind": "proof",
                             "payload": {"a": 1}})
        self.assertEqual(
            out["record"]["provenance"]["inventory_ref"], "B15")

    def test_delete_is_refused_and_no_push_method_exists(self):
        with self.assertRaises(StorageError) as ctx:
            self.adapter.delete("staged-payloads/x.json")
        self.assertEqual(ctx.exception.code, "delete_refused")
        self.assertFalse(hasattr(self.adapter, "push"))

    def test_verify_current_after_clean_stage(self):
        self.adapter.write(
            {"record_id": "batch2-payload", "kind": "continuity_payload",
             "payload": PAYLOAD})
        self.assertEqual(self.adapter.verify()["verdict"], "CURRENT")


class TestStagedPayloadAdapter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="storage-payloads-")
        self.dir = os.path.join(self.tmp, "payloads")
        self.adapter = StagedPayloadAdapter(self.dir)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_write_creates_content_addressed_file(self):
        out = self.adapter.write(
            {"record_id": "workforce_batch2", "kind": "staged_payload",
             "payload": PAYLOAD})
        self.assertEqual(out["outcome"], "written")
        self.assertEqual(out["record"]["tasks"], 1)
        self.assertEqual(out["record"]["events"], 1)
        files = os.listdir(self.dir)
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].startswith("workforce_batch2-"))
        self.assertTrue(files[0].endswith(".json"))

    def test_write_never_overwrites(self):
        self.adapter.write(
            {"record_id": "batch2", "kind": "staged_payload",
             "payload": PAYLOAD})
        other = {"tasks": [{"task_id": "t-2", "title": "t",
                            "priority": 25}],
                 "events": []}
        # Same stem, different content: the content-addressed name
        # differs, so this is a second file — the first is untouched.
        self.adapter.write(
            {"record_id": "batch2", "kind": "staged_payload",
             "payload": other})
        self.assertEqual(len(os.listdir(self.dir)), 2)
        # And if a file with the exact content-addressed name already
        # exists with DIFFERENT content, the write is refused, never
        # an overwrite.
        from amacg.canonical import canonical_json, sha256_hex
        digest = sha256_hex(canonical_json(other).encode("utf-8"))
        planted = os.path.join(self.dir, "batch2-%s.json" % digest[:12])
        with open(planted, "w", encoding="utf-8") as handle:
            handle.write("planted different content")
        with self.assertRaises(StorageError) as ctx:
            self.adapter.write(
                {"record_id": "batch2", "kind": "staged_payload",
                 "payload": other})
        self.assertEqual(ctx.exception.code, "validation_failed")
        with open(planted, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "planted different content")

    def test_write_rejects_bad_shape(self):
        bad = {"tasks": [{"task_id": "t-1", "priority": 7}], "events": []}
        self.assertTrue(validate_payload_shape(bad))
        with self.assertRaises(StorageError) as ctx:
            self.adapter.write(
                {"record_id": "bad", "kind": "staged_payload",
                 "payload": bad})
        self.assertEqual(ctx.exception.code, "validation_failed")

    def test_duplicate_event_ids_are_flagged(self):
        dup = {"tasks": [], "events": [
            {"event_id": "e-1"}, {"event_id": "e-1"}]}
        self.assertTrue(validate_payload_shape(dup))

    def test_read_validates_and_counts(self):
        out = self.adapter.write(
            {"record_id": "batch2", "kind": "staged_payload",
             "payload": PAYLOAD})
        record = self.adapter.read(out["record"]["record_id"])
        self.assertEqual(record["tasks"], 1)
        self.assertEqual(record["events"], 1)
        self.assertEqual(record["provenance"]["inventory_ref"], "B13")

    def test_read_corrupt_file_is_storage_corrupt(self):
        bad = os.path.join(self.dir, "bad.json")
        with open(bad, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        with self.assertRaises(StorageError) as ctx:
            self.adapter.read("bad.json")
        self.assertEqual(ctx.exception.code, "storage_corrupt")

    def test_verify_current_when_clean_fail_when_bad(self):
        self.adapter.write(
            {"record_id": "batch2", "kind": "staged_payload",
             "payload": PAYLOAD})
        self.assertEqual(self.adapter.verify()["verdict"], "CURRENT")
        with open(os.path.join(self.dir, "bad.json"), "w",
                  encoding="utf-8") as handle:
            handle.write("{not json")
        result = self.adapter.verify()
        self.assertEqual(result["verdict"], "FAIL")

    def test_delete_is_refused(self):
        with self.assertRaises(StorageError) as ctx:
            self.adapter.delete("batch2.json")
        self.assertEqual(ctx.exception.code, "delete_refused")


class TestTakeoutAdapter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="storage-takeout-")
        self.dir = os.path.join(self.tmp, "takeouts")
        os.makedirs(self.dir)
        zip_path = os.path.join(self.dir, "takeout-20261126T151356Z.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("spec/agios-system-master-specification.md",
                        b"# master spec\n")
            zf.writestr("notes/readme.txt", b"readme\n")
        self.adapter = TakeoutAdapter(self.dir)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_read_member_returns_bytes_and_hash(self):
        record = self.adapter.read(
            "takeout-20261126T151356Z.zip/spec/"
            "agios-system-master-specification.md")
        self.assertEqual(record["content"], b"# master spec\n")
        self.assertEqual(record["provenance"]["inventory_ref"], "B12")
        self.assertEqual(
            record["provenance"]["approval_status"], "proposed")

    def test_list_records(self):
        rows = self.adapter.list_records()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["provenance"]["inventory_ref"] == "B12"
                            for r in rows))

    def test_write_is_refused_read_only(self):
        with self.assertRaises(StorageError) as ctx:
            self.adapter.write(
                {"record_id": "takeout-20261126T151356Z.zip/new.txt",
                 "kind": "takeout_member", "payload": {}})
        self.assertEqual(ctx.exception.code, "read_only_location")

    def test_verify_current_when_clean(self):
        self.assertEqual(self.adapter.verify()["verdict"], "CURRENT")

    def test_verify_fail_on_corrupt_zip(self):
        bad = os.path.join(self.dir, "takeout-bad.zip")
        with open(bad, "wb") as handle:
            handle.write(b"not a zip")
        result = self.adapter.verify()
        self.assertEqual(result["verdict"], "FAIL")

    def test_delete_is_refused(self):
        with self.assertRaises(StorageError) as ctx:
            self.adapter.delete("takeout-20261126T151356Z.zip/x")
        self.assertEqual(ctx.exception.code, "delete_refused")


class TestPhoneLenovoAdapter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="storage-phonelenovo-")
        self.db = os.path.join(self.tmp, "continuity.db")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_write_skips_and_records_when_store_absent(self):
        # The normal state on this VM: the Lenovo/phone DBs are not here.
        adapter = PhoneLenovoAdapter(self.db)
        out = adapter.write(
            {"record_id": "rec-001", "kind": "continuity_event",
             "payload": {"sequence_no": 99}})
        self.assertEqual(out["outcome"], "skipped")
        self.assertEqual(out["reason"], "phone_lenovo_unreachable")
        self.assertEqual(
            adapter.manifest_entries[0]["reason"],
            "phone_lenovo_unreachable")

    def test_snapshot_skips_when_store_absent(self):
        adapter = PhoneLenovoAdapter(self.db)
        out = adapter.snapshot(os.path.join(self.tmp, "snaps"))
        self.assertEqual(out["outcome"], "skipped")
        self.assertEqual(out["reason"], "phone_lenovo_unreachable")

    def test_verify_fail_when_store_absent(self):
        adapter = PhoneLenovoAdapter(self.db)
        result = adapter.verify()
        self.assertEqual(result["verdict"], "FAIL")
        self.assertIn("not on this VM",
                      result["checks"][0]["detail"])

    def test_write_works_when_fixture_copy_present(self):
        # A fixture copy stands in for a future Syncthing-synced copy.
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
        conn.commit()
        conn.close()
        adapter = PhoneLenovoAdapter(self.db)
        out = adapter.write(
            {"record_id": "rec-001", "kind": "continuity_event",
             "payload": {"sequence_no": 99}})
        self.assertEqual(out["outcome"], "written")
        record = adapter.read("rec-001")
        self.assertEqual(record["provenance"]["inventory_ref"], "B7")
        self.assertEqual(record["provenance"]["location"], "phone_lenovo")

    def test_delete_is_refused(self):
        adapter = PhoneLenovoAdapter(self.db)
        with self.assertRaises(StorageError) as ctx:
            adapter.delete("rec-001")
        self.assertEqual(ctx.exception.code, "delete_refused")


class TestExpansionDispatch(unittest.TestCase):
    """Expansion adapters work through the same gateway dispatch."""

    def test_github_replicate_via_dispatch(self):
        import sqlite3 as _sqlite3
        from amacg.gateway.audit import ensure_audit_tables
        from amacg.gateway.operations import ensure_operations_tables
        from amacg.gateway.registry import (
            ensure_registry_tables, grant_permission, register_agent)
        from amacg.gateway.service import ensure_idempotency_tables
        from amacg.gateway.scope_enforcement import ensure_scope_tables, grant_scope
        from amacg.mirror import load_schema
        from amacg.mirror.seed import seed_mirror
        tmp = tempfile.mkdtemp(prefix="storage-exp-dispatch-")
        try:
            conn = _sqlite3.connect(":memory:")
            conn.row_factory = _sqlite3.Row
            load_schema(conn)
            seed_mirror(conn)
            ensure_registry_tables(conn)
            ensure_scope_tables(conn)
            ensure_operations_tables(conn)
            ensure_idempotency_tables(conn)
            ensure_audit_tables(conn)
            register_agent(conn, "agent-worker", "Worker", owner="Roger")
            grant_permission(conn, "agent-worker", "storage.replicate",
                             granted_by="Roger")
            grant_scope(conn, "agent-worker", "storage.replicate", "*",
                        granted_by="Roger")
            clear_backends()
            repo = os.path.join(tmp, "apex-core")
            register_backend("github", GitHubAdapter(
                FakeRepoFacade(repo, repo_name="apex-core")))
            res = storage_dispatch(
                conn, "agent-worker", "storage.replicate",
                {"location": "github",
                 "record": {"record_id": "batch2-payload",
                            "kind": "continuity_payload",
                            "payload": PAYLOAD}})
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["data"]["outcome"], "staged")
            self.assertTrue(os.path.exists(os.path.join(
                repo, "staged-payloads", "batch2-payload.json")))
        finally:
            clear_backends()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
