"""Tests: storage dispatch — the ``storage.*`` operations behind the
gateway's permission / idempotency / audit discipline.

Uses the same TEST-ONLY mirror fixtures as test_service.py, plus
scratch adapters (local SQLite in tmp, fake Dropbox/Drive facades).
Core and storage dispatch are separate entry points, but both now
enforce the same operation-permission and per-workstream scope gate.
The core dispatch table remains exactly the 12 core operations.
"""

import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from amacg.gateway.audit import ensure_audit_tables
from amacg.gateway.operations import ensure_operations_tables
from amacg.gateway.registry import (
    ensure_registry_tables,
    grant_permission,
    register_agent,
)
from amacg.gateway.service import OPERATIONS as CORE_OPERATIONS
from amacg.gateway.service import dispatch as core_dispatch
from amacg.gateway.service import ensure_idempotency_tables
from amacg.gateway.scope_enforcement import ensure_scope_tables, grant_scope, revoke_scope
from amacg.mirror import load_schema
from amacg.mirror.seed import seed_mirror
from amacg.storage.dispatch import storage_dispatch
from amacg.storage.drive import DriveAdapter, FakeDriveFacade
from amacg.storage.dropbox import DropboxAdapter, FakeDropboxFacade
from amacg.storage.local_sqlite import LocalSqliteAdapter
from amacg.storage.registry import clear_backends, register_backend

RESEARCHER = "agent-researcher"
WORKER = "agent-worker"
GHOST = "agent-ghost"

STORAGE_OPS = ["storage.retrieve", "storage.replicate",
               "storage.snapshot", "storage.verify"]


def fresh_conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    load_schema(conn)
    seed_mirror(conn)
    ensure_registry_tables(conn)
    ensure_scope_tables(conn)
    ensure_operations_tables(conn)
    ensure_idempotency_tables(conn)
    ensure_audit_tables(conn)
    register_agent(conn, RESEARCHER, "Meta Muse", owner="Roger")
    register_agent(conn, WORKER, "Worker Agent", owner="Roger")
    for op in STORAGE_OPS:
        grant_permission(conn, RESEARCHER, op, granted_by="Roger")
        grant_permission(conn, WORKER, op, granted_by="Roger")
        grant_scope(conn, RESEARCHER, op, "*", granted_by="Roger")
        grant_scope(conn, WORKER, op, "*", granted_by="Roger")
    # Core-op grant, only so the "core dispatch still works" check
    # below can run; storage tests do not depend on it.
    grant_permission(conn, RESEARCHER, "continuity.retrieve",
                     granted_by="Roger")
    grant_scope(conn, RESEARCHER, "continuity.retrieve", "*", granted_by="Roger")
    return conn


def audit_count(conn):
    return conn.execute(
        "SELECT COUNT(*) FROM amacg_audit_log").fetchone()[0]


class StorageDispatchTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="storage-dispatch-")
        self.db = os.path.join(self.tmp, "store.db")
        self.local = LocalSqliteAdapter(self.db)
        self.local.write({"record_id": "rec-001",
                          "kind": "continuity_event",
                          "payload": {"sequence_no": 99}})
        self.dropbox = DropboxAdapter(FakeDropboxFacade())
        self.drive = DriveAdapter(FakeDriveFacade(files={
            "/corpus/master.md": (b"content", "main")}))
        clear_backends()
        register_backend("local", self.local)
        register_backend("dropbox", self.dropbox)
        register_backend("drive", self.drive)
        self.conn = fresh_conn()

    def tearDown(self):
        clear_backends()
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestStorageDispatchBasics(StorageDispatchTestCase):
    def test_core_dispatch_table_unchanged(self):
        # service.py is NOT modified by this package: exactly the 12
        # core operations, no storage operations smuggled in.
        self.assertEqual(len(CORE_OPERATIONS), 12)
        self.assertNotIn("storage.retrieve", CORE_OPERATIONS)

    def test_core_dispatch_still_works(self):
        res = core_dispatch(self.conn, RESEARCHER, "continuity.retrieve",
                            {"from_sequence": 1, "to_sequence": 2})
        self.assertTrue(res["ok"], res)

    def test_retrieve_routes_and_audits(self):
        before = audit_count(self.conn)
        res = storage_dispatch(self.conn, RESEARCHER, "storage.retrieve",
                               {"location": "local",
                                "record_id": "rec-001"})
        self.assertTrue(res["ok"], res)
        self.assertEqual(
            res["data"]["record"]["provenance"]["inventory_ref"], "B3")
        self.assertEqual(audit_count(self.conn), before + 1)

    def test_storage_scope_denied_even_with_operation_permission(self):
        revoke_scope(self.conn,RESEARCHER,"storage.retrieve","*")
        result=storage_dispatch(self.conn,RESEARCHER,"storage.retrieve",
                                {"location":"local","record_id":"rec-001"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["http_status"],403)
    def test_storage_workstream_scope_is_envelope_only(self):
        revoke_scope(self.conn,RESEARCHER,"storage.retrieve","*")
        grant_scope(self.conn,RESEARCHER,"storage.retrieve","AGIOS_CORE",granted_by="Roger")
        result=storage_dispatch(self.conn,RESEARCHER,"storage.retrieve",
                                {"workstream_id":"AGIOS_CORE","location":"local","record_id":"rec-001"})
        self.assertTrue(result["ok"],result)
    def test_unknown_operation_is_404_and_audited(self):
        before = audit_count(self.conn)
        res = storage_dispatch(self.conn, RESEARCHER, "storage.teleport",
                               {})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "unknown_operation")
        self.assertEqual(res["error"]["http_status"], 404)
        self.assertEqual(audit_count(self.conn), before + 1)

    def test_ungranted_agent_is_denied(self):
        res = storage_dispatch(self.conn, GHOST, "storage.retrieve",
                               {"location": "local",
                                "record_id": "rec-001"})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "no_permission")
        self.assertEqual(res["error"]["http_status"], 403)

    def test_unknown_location_is_rejected(self):
        res = storage_dispatch(self.conn, RESEARCHER, "storage.retrieve",
                               {"location": "atlantis",
                                "record_id": "rec-001"})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")

    def test_unregistered_location_is_unavailable(self):
        clear_backends()
        register_backend("local", self.local)
        res = storage_dispatch(self.conn, RESEARCHER, "storage.retrieve",
                               {"location": "drive",
                                "record_id": "/corpus/master.md"})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "storage_unavailable")

    def test_bad_idempotency_key_is_400(self):
        res = storage_dispatch(self.conn, WORKER, "storage.replicate",
                               {"location": "local",
                                "record": {"record_id": "r2",
                                           "kind": "k", "payload": {}},
                                "idempotency_key": "not-a-uuid"})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")


class TestStorageDispatchWrites(StorageDispatchTestCase):
    def test_replicate_idempotent_replay_at_dispatch(self):
        key = str(uuid.uuid4())
        params = {"location": "local",
                  "record": {"record_id": "rec-002",
                             "kind": "continuity_event",
                             "payload": {"sequence_no": 100}},
                  "idempotency_key": key}
        first = storage_dispatch(self.conn, WORKER, "storage.replicate",
                                 dict(params))
        self.assertTrue(first["ok"], first)
        second = storage_dispatch(self.conn, WORKER, "storage.replicate",
                                  dict(params))
        self.assertTrue(second["ok"], second)
        self.assertTrue(second["replayed"])
        # The adapter wrote exactly once (dispatch replay never
        # reaches the adapter the second time).
        self.assertEqual(len(self.local.list_records()), 2)

    def test_replicate_to_overfull_dropbox_is_ok_skipped(self):
        """The key continuity guarantee: a failed backup never blocks
        the continuity write — the op succeeds with outcome skipped."""
        res = storage_dispatch(
            self.conn, WORKER, "storage.replicate",
            {"location": "dropbox",
             "record": {"record_id": "/continuity/rec-001.json",
                        "kind": "continuity_event",
                        "payload": {"sequence_no": 99}}})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["data"]["outcome"], "skipped")
        self.assertEqual(res["data"]["reason"], "dropbox_over_quota")

    def test_snapshot_via_dispatch(self):
        dest_dir = os.path.join(self.tmp, "snaps")
        res = storage_dispatch(self.conn, WORKER, "storage.snapshot",
                               {"location": "local",
                                "dest_dir": dest_dir,
                                "label": "dispatch-test"})
        self.assertTrue(res["ok"], res)
        self.assertTrue(os.path.exists(res["data"]["snapshot"]["dest"]))
        self.assertTrue(res["data"]["snapshot"]["verified"])

    def test_verify_via_dispatch(self):
        res = storage_dispatch(self.conn, RESEARCHER, "storage.verify",
                               {"location": "drive"})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["data"]["verdict"], "UNVERIFIED")
        self.assertEqual(res["data"]["inventory_ref"], "B10/B11")

    def test_replicate_validates_record_shape(self):
        res = storage_dispatch(self.conn, WORKER, "storage.replicate",
                               {"location": "local",
                                "record": {"kind": "k", "payload": {}}})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")


if __name__ == "__main__":
    unittest.main()
