"""Tests: agent registry — register/revoke/permissions, default deny."""

import os
import sqlite3
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from amacg.gateway.registry import (
    check_permission,
    ensure_registry_tables,
    get_agent,
    grant_permission,
    list_agents,
    register_agent,
    revoke_agent,
    revoke_permission,
)


def fresh_conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    ensure_registry_tables(conn)
    return conn


class TestRegisterAndGet(unittest.TestCase):
    def test_register_get_roundtrip(self):
        conn = fresh_conn()
        agent = register_agent(conn, "agent-muse", "Meta Muse",
                               owner="roger.saucier12311",
                               capabilities=["read_events", "write_events"])
        self.assertEqual(agent["agent_id"], "agent-muse")
        self.assertEqual(agent["name"], "Meta Muse")
        self.assertEqual(agent["owner"], "roger.saucier12311")
        self.assertEqual(agent["capabilities"],
                         ["read_events", "write_events"])
        self.assertEqual(agent["status"], "active")
        self.assertEqual(get_agent(conn, "agent-muse"), agent)

    def test_get_unknown_agent_returns_none(self):
        self.assertIsNone(get_agent(fresh_conn(), "nope"))

    def test_duplicate_registration_rejected(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        with self.assertRaises(ValueError):
            register_agent(conn, "agent-a", "A again")

    def test_empty_agent_id_rejected(self):
        with self.assertRaises(ValueError):
            register_agent(fresh_conn(), "", "Nameless")

    def test_capabilities_default_to_empty_list(self):
        agent = register_agent(fresh_conn(), "agent-a", "A")
        self.assertEqual(agent["capabilities"], [])


class TestListAndRevoke(unittest.TestCase):
    def test_list_agents_and_status_filter(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        register_agent(conn, "agent-b", "B")
        revoke_agent(conn, "agent-b")
        self.assertEqual([a["agent_id"] for a in list_agents(conn)],
                         ["agent-a", "agent-b"])
        self.assertEqual([a["agent_id"] for a in list_agents(conn, "active")],
                         ["agent-a"])
        self.assertEqual([a["agent_id"]
                          for a in list_agents(conn, "revoked")],
                         ["agent-b"])

    def test_revoke_returns_true_and_changes_status(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        self.assertTrue(revoke_agent(conn, "agent-a"))
        self.assertEqual(get_agent(conn, "agent-a")["status"], "revoked")

    def test_revoke_unknown_returns_false(self):
        self.assertFalse(revoke_agent(fresh_conn(), "ghost"))


class TestPermissions(unittest.TestCase):
    def test_default_deny_unknown_agent(self):
        self.assertFalse(check_permission(fresh_conn(), "ghost", "read"))

    def test_default_deny_ungranted_operation(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        self.assertFalse(check_permission(conn, "agent-a", "read_events"))

    def test_grant_then_allow(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        row = grant_permission(conn, "agent-a", "read_events",
                               granted_by="roger.saucier12311")
        self.assertTrue(row["allowed"])
        self.assertTrue(check_permission(conn, "agent-a", "read_events"))
        # A different operation is still denied.
        self.assertFalse(check_permission(conn, "agent-a", "write_events"))

    def test_revoke_permission_denies_again(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        grant_permission(conn, "agent-a", "read_events")
        self.assertTrue(revoke_permission(conn, "agent-a", "read_events"))
        self.assertFalse(check_permission(conn, "agent-a", "read_events"))

    def test_revoked_agent_denied_despite_grant(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        grant_permission(conn, "agent-a", "read_events")
        revoke_agent(conn, "agent-a")
        self.assertFalse(check_permission(conn, "agent-a", "read_events"))

    def test_grant_for_unknown_agent_rejected(self):
        with self.assertRaises(ValueError):
            grant_permission(fresh_conn(), "ghost", "read_events")

    def test_check_permission_fails_closed_without_tables(self):
        # A connection where the registry tables were never created:
        # default deny, no exception.
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        self.assertFalse(check_permission(conn, "agent-a", "read_events"))

    def test_explicit_deny_grant_stays_denied(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        grant_permission(conn, "agent-a", "read_events", allowed=False)
        self.assertFalse(check_permission(conn, "agent-a", "read_events"))


if __name__ == "__main__":
    unittest.main()
