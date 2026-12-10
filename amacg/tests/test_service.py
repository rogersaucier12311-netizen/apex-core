"""Tests: gateway dispatch layer — routing, permission enforcement,
error handling, idempotency, and the one-audit-entry-per-call
guarantee.

Same TEST-ONLY fixtures as test_operations.py: a seeded in-memory
mirror plus locally registered agents with explicit grants.
"""

import os
import sqlite3
import sys
import unittest
import uuid
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from amacg.gateway.audit import ensure_audit_tables
from amacg.gateway.operations import ensure_operations_tables
from amacg.gateway.registry import (
    ensure_registry_tables,
    grant_permission,
    register_agent,
    revoke_agent,
)
from amacg.gateway.service import dispatch, ensure_idempotency_tables
from amacg.gateway.scope_enforcement import ensure_scope_tables, grant_scope, revoke_scope
from amacg.mirror import load_schema
from amacg.mirror.seed import seed_mirror

RESEARCHER = "agent-researcher"
WORKER = "agent-worker"
OWNER = "owner-operator"
GHOST = "agent-ghost"

READ_OPS = ["continuity.retrieve", "task.discover", "source.retrieve",
            "integrity.verify"]
RESEARCHER_OPS = READ_OPS + ["finding.register", "task.update.propose",
                             "handoff.create", "handoff.accept",
                             "handoff.complete"]
WORKER_OPS = RESEARCHER_OPS + ["task.update.apply", "event.append",
                               "checkpoint.create"]
OWNER_OPS = WORKER_OPS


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
    register_agent(conn, OWNER, "Owner Operator", owner="Roger")
    for op in RESEARCHER_OPS:
        grant_permission(conn, RESEARCHER, op, granted_by="Roger")
        grant_scope(conn, RESEARCHER, op, "*", granted_by="Roger")
    for op in WORKER_OPS:
        grant_permission(conn, WORKER, op, granted_by="Roger")
        grant_scope(conn, WORKER, op, "*", granted_by="Roger")
    for op in OWNER_OPS:
        grant_permission(conn, OWNER, op, granted_by="Roger")
        grant_scope(conn, OWNER, op, "*", granted_by="Roger")
    return conn


def event_count(conn):
    return conn.execute(
        "SELECT COUNT(*) FROM continuity_events").fetchone()[0]


def audit_count(conn):
    return conn.execute(
        "SELECT COUNT(*) FROM amacg_audit_log").fetchone()[0]


def audit_rows(conn):
    rows = conn.execute(
        "SELECT agent_id, operation, result, detail FROM amacg_audit_log"
        " ORDER BY rowid").fetchall()
    import json
    return [(r["agent_id"], r["operation"], r["result"],
             json.loads(r["detail"])) for r in rows]


class TestDispatchRouting(unittest.TestCase):
    def test_routes_read_operation(self):
        conn = fresh_conn()
        res = dispatch(conn, RESEARCHER, "continuity.retrieve",
                       {"from_sequence": 1, "to_sequence": 2})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["operation"], "continuity.retrieve")
        self.assertEqual(len(res["data"]["events"]), 2)
        self.assertIsNotNone(res["audit_ref"])

    def test_routes_each_operation_name(self):
        conn = fresh_conn()
        routes = {
            "task.discover": {},
            "source.retrieve": {},
            "integrity.verify": {},
        }
        for operation, params in routes.items():
            res = dispatch(conn, RESEARCHER, operation, params)
            self.assertTrue(res["ok"], (operation, res))

    def test_routes_write_operation(self):
        conn = fresh_conn()
        res = dispatch(conn, WORKER, "event.append",
                       {"workstream_id": "MOSA", "event_type": "gateway.note",
                        "title": "via dispatch", "summary": "s",
                        "payload": {}})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["data"]["sequence_no"], 6)

    def test_unknown_operation(self):
        conn = fresh_conn()
        before = audit_count(conn)
        res = dispatch(conn, RESEARCHER, "teleport.start", {})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "unknown_operation")
        self.assertEqual(res["error"]["http_status"], 404)
        self.assertEqual(audit_count(conn), before + 1)
        agent_id, operation, result, detail = audit_rows(conn)[-1]
        self.assertEqual(operation, "unknown_operation")
        self.assertEqual(result, "denied")
        self.assertEqual(detail["deny_reason"], "unknown_operation")

    def test_unknown_agent_denied(self):
        conn = fresh_conn()
        before = audit_count(conn)
        res = dispatch(conn, GHOST, "continuity.retrieve",
                       {"from_sequence": 1, "to_sequence": 2})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "no_permission")
        self.assertEqual(res["error"]["http_status"], 403)
        self.assertEqual(audit_count(conn), before + 1)

    def test_revoked_agent_denied(self):
        conn = fresh_conn()
        revoke_agent(conn, WORKER)
        res = dispatch(conn, WORKER, "event.append",
                       {"workstream_id": "MOSA", "event_type": "gateway.note",
                        "title": "t", "summary": "s", "payload": {}})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "no_permission")
        self.assertEqual(event_count(conn), 5)

    def test_missing_permission_denied_and_nothing_written(self):
        conn = fresh_conn()
        res = dispatch(conn, RESEARCHER, "event.append",
                       {"workstream_id": "MOSA", "event_type": "gateway.note",
                        "title": "t", "summary": "s", "payload": {}})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "no_permission")
        self.assertEqual(event_count(conn), 5)

    def test_validation_failure_from_operation(self):
        conn = fresh_conn()
        res = dispatch(conn, RESEARCHER, "continuity.retrieve", {})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")
        self.assertEqual(res["error"]["http_status"], 400)

    def test_params_default_to_empty(self):
        conn = fresh_conn()
        res = dispatch(conn, RESEARCHER, "task.discover")
        self.assertTrue(res["ok"], res)

    def test_operation_error_is_structured_not_raised(self):
        conn = fresh_conn()
        with mock.patch(
                "amacg.gateway.service.OPERATIONS",
                {"continuity.retrieve": mock.Mock(
                    side_effect=RuntimeError("boom"))}):
            # Permission check still runs against the real registry;
            # the mocked operation raises inside dispatch.
            res = dispatch(conn, RESEARCHER, "continuity.retrieve",
                           {"from_sequence": 1, "to_sequence": 2})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "internal_error")
        self.assertEqual(res["error"]["http_status"], 500)
        self.assertIn("boom", res["error"]["message"])
        self.assertIsNotNone(res["audit_ref"])
        agent_id, operation, result, detail = audit_rows(conn)[-1]
        self.assertEqual(result, "error")

    def test_bad_idempotency_key_rejected(self):
        conn = fresh_conn()
        res = dispatch(conn, WORKER, "event.append",
                       {"workstream_id": "MOSA", "event_type": "gateway.note",
                        "title": "t", "summary": "s", "payload": {},
                        "idempotency_key": "not-a-uuid"})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")
        self.assertEqual(event_count(conn), 5)


class TestIdempotency(unittest.TestCase):
    def test_replay_returns_original_result_and_writes_nothing(self):
        conn = fresh_conn()
        key = str(uuid.uuid4())
        params = {"workstream_id": "MOSA", "event_type": "gateway.note",
                  "title": "idem event", "summary": "s", "payload": {},
                  "idempotency_key": key}
        first = dispatch(conn, WORKER, "event.append", params)
        self.assertTrue(first["ok"], first)
        self.assertNotIn("replayed", first)
        self.assertEqual(event_count(conn), 6)
        second = dispatch(conn, WORKER, "event.append", params)
        self.assertTrue(second["ok"], second)
        self.assertTrue(second.get("replayed"))
        self.assertEqual(second["data"]["event_id"],
                         first["data"]["event_id"])
        self.assertEqual(second["data"]["sequence_no"], 6)
        self.assertEqual(event_count(conn), 6)

    def test_different_key_writes_again(self):
        conn = fresh_conn()
        base = {"workstream_id": "MOSA", "event_type": "gateway.note",
                "title": "t", "summary": "s", "payload": {}}
        first = dispatch(conn, WORKER, "event.append",
                         dict(base, idempotency_key=str(uuid.uuid4())))
        second = dispatch(conn, WORKER, "event.append",
                          dict(base, idempotency_key=str(uuid.uuid4())))
        self.assertTrue(first["ok"] and second["ok"])
        self.assertNotEqual(first["data"]["event_id"],
                            second["data"]["event_id"])
        self.assertEqual(event_count(conn), 7)

    def test_replay_after_revocation_is_denied(self):
        conn = fresh_conn()
        key = str(uuid.uuid4())
        params = {"workstream_id": "MOSA", "event_type": "gateway.note",
                  "title": "t", "summary": "s", "payload": {},
                  "idempotency_key": key}
        first = dispatch(conn, WORKER, "event.append", params)
        self.assertTrue(first["ok"], first)
        revoke_agent(conn, WORKER)
        replay = dispatch(conn, WORKER, "event.append", params)
        self.assertFalse(replay["ok"])
        self.assertEqual(replay["error"]["code"], "no_permission")
        self.assertEqual(event_count(conn), 6)

    def test_idempotency_key_is_scoped_per_agent(self):
        conn = fresh_conn()
        key = str(uuid.uuid4())
        params = {"workstream_id": "MOSA", "event_type": "gateway.note",
                  "title": "t", "summary": "s", "payload": {},
                  "idempotency_key": key}
        first = dispatch(conn, WORKER, "event.append", params)
        self.assertTrue(first["ok"], first)
        # The owner uses the same key: a different (agent, operation,
        # key) tuple, so this is a fresh write, not a replay.
        second = dispatch(conn, OWNER, "event.append", params)
        self.assertTrue(second["ok"], second)
        self.assertNotIn("replayed", second)
        self.assertEqual(event_count(conn), 7)

    def test_failed_write_is_not_stored_as_idempotent(self):
        conn = fresh_conn()
        key = str(uuid.uuid4())
        bad = {"workstream_id": "MOSA", "event_type": "not.a.real.type",
               "title": "t", "summary": "s", "payload": {},
               "idempotency_key": key}
        first = dispatch(conn, WORKER, "event.append", bad)
        self.assertFalse(first["ok"])
        good = {"workstream_id": "MOSA", "event_type": "gateway.note",
                "title": "t", "summary": "s", "payload": {},
                "idempotency_key": key}
        second = dispatch(conn, WORKER, "event.append", good)
        self.assertTrue(second["ok"], second)
        self.assertNotIn("replayed", second)
        self.assertEqual(event_count(conn), 6)


class TestAuditGuarantee(unittest.TestCase):
    def test_exactly_one_audit_row_per_call(self):
        conn = fresh_conn()
        calls = [
            (RESEARCHER, "continuity.retrieve",
             {"from_sequence": 1, "to_sequence": 2}),
            (RESEARCHER, "event.append",
             {"workstream_id": "MOSA", "event_type": "gateway.note",
              "title": "t", "summary": "s", "payload": {}}),  # denied
            (WORKER, "event.append",
             {"workstream_id": "MOSA", "event_type": "gateway.note",
              "title": "t", "summary": "s", "payload": {}}),  # allowed
            (GHOST, "task.discover", {}),  # denied
            (RESEARCHER, "no.such.operation", {}),  # unknown
        ]
        for agent_id, operation, params in calls:
            before = audit_count(conn)
            res = dispatch(conn, agent_id, operation, params)
            self.assertEqual(audit_count(conn), before + 1,
                             (operation, res))
            row = conn.execute(
                "SELECT audit_id FROM amacg_audit_log WHERE audit_id = ?",
                (res["audit_ref"],)).fetchone()
            self.assertIsNotNone(row, res)

    def test_audit_entries_carry_agent_and_operation(self):
        conn = fresh_conn()
        dispatch(conn, RESEARCHER, "continuity.retrieve",
                 {"from_sequence": 1, "to_sequence": 2})
        dispatch(conn, GHOST, "continuity.retrieve",
                 {"from_sequence": 1, "to_sequence": 2})
        rows = audit_rows(conn)
        self.assertEqual(rows[-2][0], RESEARCHER)
        self.assertEqual(rows[-2][1], "continuity.retrieve")
        self.assertEqual(rows[-2][2], "allowed")
        self.assertEqual(rows[-1][0], GHOST)
        self.assertEqual(rows[-1][2], "denied")



class TestScopeEnforcementAtDispatch(unittest.TestCase):
    def test_operation_permission_without_scope_is_denied(self):
        conn=fresh_conn()
        revoke_scope(conn,RESEARCHER,"task.discover","*")
        before=event_count(conn)
        result=dispatch(conn,RESEARCHER,"task.discover",{"workstream_id":"AGIOS_CORE"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"],"no_permission")
        self.assertEqual(event_count(conn),before)
        self.assertEqual(audit_count(conn),1)
    def test_exact_workstream_scope_is_enforced(self):
        conn=fresh_conn()
        revoke_scope(conn,RESEARCHER,"task.discover","*")
        grant_scope(conn,RESEARCHER,"task.discover","AGIOS_CORE",granted_by="Roger")
        allowed=dispatch(conn,RESEARCHER,"task.discover",{"workstream_id":"AGIOS_CORE"})
        denied=dispatch(conn,RESEARCHER,"task.discover",{"workstream_id":"OTHER"})
        self.assertTrue(allowed["ok"],allowed)
        self.assertFalse(denied["ok"])
    def test_missing_scope_table_fails_closed_at_dispatch(self):
        conn=fresh_conn()
        conn.execute("DROP TABLE amacg_agent_scopes")
        result=dispatch(conn,RESEARCHER,"task.discover",{})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["http_status"],403)

if __name__ == "__main__":
    unittest.main()
