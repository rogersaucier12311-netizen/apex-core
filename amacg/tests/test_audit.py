"""Tests: gateway audit log — chaining and tamper detection."""

import os
import sqlite3
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from amacg.canonical import GENESIS
from amacg.gateway.audit import (
    ensure_audit_tables,
    log_action,
    verify_audit_chain,
)


def fresh_conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    ensure_audit_tables(conn)
    return conn


def log_three(conn):
    first = log_action(conn, "agent-muse", "read_events",
                       target_type="continuity_events", target_id="seq-1",
                       result="ok", detail={"rows": 1},
                       occurred_at="2026-12-08T11:00:00+00:00")
    second = log_action(conn, "agent-muse", "append_event",
                        target_type="continuity_events", target_id="seq-83",
                        result="ok", detail={"sequence_no": 83},
                        occurred_at="2026-12-08T11:01:00+00:00")
    third = log_action(conn, "agent-x", "read_events",
                       target_type="continuity_events", target_id="seq-1",
                       result="denied", detail={"reason": "no permission"},
                       occurred_at="2026-12-08T11:02:00+00:00")
    return first, second, third


class TestAuditLog(unittest.TestCase):
    def test_three_entries_verify_clean(self):
        conn = fresh_conn()
        log_three(conn)
        ok, problems = verify_audit_chain(conn)
        self.assertTrue(ok, problems)

    def test_genesis_linkage_and_chain_links(self):
        conn = fresh_conn()
        first, second, third = log_three(conn)
        self.assertEqual(first["previous_audit_hash"], GENESIS)
        self.assertEqual(second["previous_audit_hash"], first["audit_hash"])
        self.assertEqual(third["previous_audit_hash"], second["audit_hash"])

    def test_entry_fields_roundtrip(self):
        conn = fresh_conn()
        entry = log_action(conn, "agent-muse", "read_events",
                           target_type="continuity_events", target_id="seq-1",
                           result="ok", detail={"rows": 1})
        row = conn.execute(
            "SELECT * FROM amacg_audit_log WHERE audit_id = ?",
            (entry["audit_id"],)).fetchone()
        self.assertEqual(row["operation"], "read_events")
        self.assertEqual(row["result"], "ok")
        self.assertEqual(row["detail"], '{"rows":1}')
        self.assertEqual(row["audit_hash"], entry["audit_hash"])

    def test_empty_log_is_invalid(self):
        ok, problems = verify_audit_chain(fresh_conn())
        self.assertFalse(ok)
        self.assertTrue(any("empty" in p for p in problems))

    def test_tampered_detail_detected(self):
        conn = fresh_conn()
        _, second, _ = log_three(conn)
        conn.execute(
            "UPDATE amacg_audit_log SET detail = ? WHERE audit_id = ?",
            ('{"rows": 999}', second["audit_id"]))
        conn.commit()
        ok, problems = verify_audit_chain(conn)
        self.assertFalse(ok)
        self.assertTrue(any(second["audit_id"] in p for p in problems),
                        problems)

    def test_tampered_result_detected(self):
        conn = fresh_conn()
        _, second, _ = log_three(conn)
        conn.execute(
            "UPDATE amacg_audit_log SET result = 'ok' WHERE audit_id = ?",
            (second["audit_id"],))  # second was already 'ok'; use third
        conn.commit()
        ok, _ = verify_audit_chain(conn)
        self.assertTrue(ok)  # no-op rewrite must still verify
        first, _, third = log_three(conn)  # appends 3 more; chain still valid
        ok, problems = verify_audit_chain(conn)
        self.assertTrue(ok, problems)
        conn.execute(
            "UPDATE amacg_audit_log SET result = 'forged'"
            " WHERE audit_id = ?", (third["audit_id"],))
        conn.commit()
        ok, problems = verify_audit_chain(conn)
        self.assertFalse(ok, problems)

    def test_tampered_previous_hash_detected(self):
        conn = fresh_conn()
        _, second, _ = log_three(conn)
        conn.execute(
            "UPDATE amacg_audit_log SET previous_audit_hash = 'deadbeef'"
            " WHERE audit_id = ?", (second["audit_id"],))
        conn.commit()
        ok, problems = verify_audit_chain(conn)
        self.assertFalse(ok)
        self.assertTrue(any(second["audit_id"] in p for p in problems),
                        problems)

    def test_deleted_middle_entry_detected(self):
        conn = fresh_conn()
        _, second, _ = log_three(conn)
        conn.execute(
            "DELETE FROM amacg_audit_log WHERE audit_id = ?",
            (second["audit_id"],))
        conn.commit()
        ok, problems = verify_audit_chain(conn)
        self.assertFalse(ok, problems)

    def test_operation_required(self):
        with self.assertRaises(ValueError):
            log_action(fresh_conn(), "agent-a", "")

    def test_verify_does_not_mutate(self):
        conn = fresh_conn()
        log_three(conn)
        before = conn.execute(
            "SELECT * FROM amacg_audit_log ORDER BY rowid").fetchall()
        verify_audit_chain(conn)
        after = conn.execute(
            "SELECT * FROM amacg_audit_log ORDER BY rowid").fetchall()
        self.assertEqual([tuple(r) for r in before],
                         [tuple(r) for r in after])


if __name__ == "__main__":
    unittest.main()
