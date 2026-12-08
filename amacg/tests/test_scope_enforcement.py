"""Tests: per-workstream scope enforcement (staged proposal).

Covers amacg.gateway.scope_enforcement — grant/revoke/list,
default-deny scope checks, wildcard matching, revoked/unknown
agents, fail-closed behaviour on missing tables, and the combined
authorize() gate. Uses an in-memory SQLite connection; no live
system is touched.
"""

import os
import sqlite3
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from amacg.gateway.registry import (
    check_permission,
    ensure_registry_tables,
    grant_permission,
    register_agent,
    revoke_agent,
)
from amacg.gateway.scope_enforcement import (
    authorize,
    check_scope,
    ensure_scope_tables,
    grant_scope,
    list_scopes,
    revoke_scope,
)


def fresh_conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    ensure_registry_tables(conn)
    ensure_scope_tables(conn)
    return conn


def seeded_conn():
    """One agent with continuity.retrieve on AGIOS_CORE only,
    plus the operation-level grant to match."""
    conn = fresh_conn()
    register_agent(conn, "agent-muse", "Meta Muse", owner="roger")
    grant_permission(conn, "agent-muse", "continuity.retrieve")
    grant_scope(conn, "agent-muse", "continuity.retrieve", "AGIOS_CORE",
                granted_by="roger")
    return conn


class TestGrantAndList(unittest.TestCase):
    def test_grant_scope_roundtrip(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        row = grant_scope(conn, "agent-a", "task.discover", "CONTINUITY",
                          granted_by="roger")
        self.assertEqual(row["agent_id"], "agent-a")
        self.assertEqual(row["operation"], "task.discover")
        self.assertEqual(row["workstream_id"], "CONTINUITY")
        self.assertTrue(row["allowed"])
        self.assertEqual(row["granted_by"], "roger")
        self.assertIsNotNone(row["granted_at"])

    def test_grant_scope_unknown_agent_rejected(self):
        with self.assertRaises(ValueError):
            grant_scope(fresh_conn(), "nope", "task.discover", "CONTINUITY")

    def test_grant_scope_empty_operation_rejected(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        with self.assertRaises(ValueError):
            grant_scope(conn, "agent-a", "", "CONTINUITY")

    def test_grant_scope_empty_workstream_rejected(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        with self.assertRaises(ValueError):
            grant_scope(conn, "agent-a", "task.discover", "  ")

    def test_grant_scope_explicit_deny(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        row = grant_scope(conn, "agent-a", "task.discover", "CONTINUITY",
                          allowed=False)
        self.assertFalse(row["allowed"])
        self.assertFalse(check_scope(conn, "agent-a", "task.discover",
                                     "CONTINUITY"))

    def test_list_scopes(self):
        conn = seeded_conn()
        grant_scope(conn, "agent-muse", "task.discover", "CONTINUITY")
        rows = list_scopes(conn, "agent-muse")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["operation"], "continuity.retrieve")
        self.assertEqual(rows[1]["operation"], "task.discover")
        filtered = list_scopes(conn, "agent-muse", "task.discover")
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["workstream_id"], "CONTINUITY")

    def test_list_scopes_unknown_agent_empty(self):
        self.assertEqual(list_scopes(fresh_conn(), "nope"), [])


class TestRevokeScope(unittest.TestCase):
    def test_revoke_scope_denies_afterwards(self):
        conn = seeded_conn()
        self.assertTrue(check_scope(conn, "agent-muse",
                                    "continuity.retrieve", "AGIOS_CORE"))
        self.assertTrue(revoke_scope(conn, "agent-muse",
                                     "continuity.retrieve", "AGIOS_CORE"))
        self.assertFalse(check_scope(conn, "agent-muse",
                                     "continuity.retrieve", "AGIOS_CORE"))
        # Row is kept as an explicit denial, not deleted.
        rows = list_scopes(conn, "agent-muse")
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["allowed"])

    def test_revoke_scope_unknown_row_returns_false(self):
        conn = seeded_conn()
        self.assertFalse(revoke_scope(conn, "agent-muse",
                                      "task.discover", "CONTINUITY"))

    def test_regrant_after_revoke_restores_access(self):
        conn = seeded_conn()
        revoke_scope(conn, "agent-muse", "continuity.retrieve", "AGIOS_CORE")
        grant_scope(conn, "agent-muse", "continuity.retrieve", "AGIOS_CORE")
        self.assertTrue(check_scope(conn, "agent-muse",
                                    "continuity.retrieve", "AGIOS_CORE"))


class TestCheckScopeDefaultDeny(unittest.TestCase):
    def test_exact_scope_allowed(self):
        conn = seeded_conn()
        self.assertTrue(check_scope(conn, "agent-muse",
                                    "continuity.retrieve", "AGIOS_CORE"))

    def test_other_workstream_denied(self):
        # The core gap this module closes: an operation grant alone
        # must not authorise a different workstream.
        conn = seeded_conn()
        self.assertFalse(check_scope(conn, "agent-muse",
                                     "continuity.retrieve", "CONTINUITY"))
        self.assertFalse(check_scope(conn, "agent-muse",
                                     "continuity.retrieve", "REVENUE"))

    def test_other_operation_denied(self):
        conn = seeded_conn()
        self.assertFalse(check_scope(conn, "agent-muse",
                                     "task.discover", "AGIOS_CORE"))

    def test_unknown_agent_denied(self):
        conn = seeded_conn()
        self.assertFalse(check_scope(conn, "ghost",
                                     "continuity.retrieve", "AGIOS_CORE"))

    def test_agent_without_any_scope_denied(self):
        conn = fresh_conn()
        register_agent(conn, "agent-b", "B")
        self.assertFalse(check_scope(conn, "agent-b",
                                     "continuity.retrieve", "AGIOS_CORE"))

    def test_revoked_agent_denied(self):
        conn = seeded_conn()
        revoke_agent(conn, "agent-muse")
        self.assertFalse(check_scope(conn, "agent-muse",
                                     "continuity.retrieve", "AGIOS_CORE"))

    def test_missing_tables_fail_closed(self):
        # No tables created at all: deny, do not raise.
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        self.assertFalse(check_scope(conn, "agent-muse",
                                     "continuity.retrieve", "AGIOS_CORE"))

    def test_empty_operation_denied(self):
        conn = seeded_conn()
        self.assertFalse(check_scope(conn, "agent-muse", "", "AGIOS_CORE"))


class TestWildcardScopes(unittest.TestCase):
    def test_workstream_wildcard_covers_all_workstreams(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        grant_scope(conn, "agent-a", "continuity.retrieve", "*")
        for ws in ("AGIOS_CORE", "CONTINUITY", "MOSA", "REVENUE"):
            self.assertTrue(check_scope(conn, "agent-a",
                                        "continuity.retrieve", ws))

    def test_workstream_wildcard_does_not_cover_other_operations(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        grant_scope(conn, "agent-a", "continuity.retrieve", "*")
        self.assertFalse(check_scope(conn, "agent-a",
                                     "task.discover", "AGIOS_CORE"))

    def test_operation_wildcard_covers_all_operations(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        grant_scope(conn, "agent-a", "*", "CONTINUITY")
        for op in ("continuity.retrieve", "task.discover", "event.append"):
            self.assertTrue(check_scope(conn, "agent-a", op, "CONTINUITY"))
        self.assertFalse(check_scope(conn, "agent-a",
                                     "task.discover", "AGIOS_CORE"))

    def test_double_wildcard_is_owner_scope(self):
        conn = fresh_conn()
        register_agent(conn, "owner-operator", "Owner")
        grant_scope(conn, "owner-operator", "*", "*")
        self.assertTrue(check_scope(conn, "owner-operator",
                                    "event.append", "MOSA"))
        self.assertTrue(check_scope(conn, "owner-operator",
                                    "integrity.verify", None))


class TestGlobalCalls(unittest.TestCase):
    def test_global_call_requires_wildcard_workstream(self):
        conn = seeded_conn()
        # Named-workstream grant does not authorise a global call.
        self.assertFalse(check_scope(conn, "agent-muse",
                                     "continuity.retrieve", None))

    def test_global_call_allowed_with_wildcard_workstream(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        grant_scope(conn, "agent-a", "integrity.verify", "*")
        self.assertTrue(check_scope(conn, "agent-a",
                                    "integrity.verify", None))
        # ...but the wildcard workstream row does not authorise a
        # named-workstream call for a different operation.
        self.assertFalse(check_scope(conn, "agent-a",
                                     "continuity.retrieve", None))


class TestAuthorize(unittest.TestCase):
    def test_authorize_allowed_when_both_grants_present(self):
        conn = seeded_conn()
        allowed, reason = authorize(conn, "agent-muse",
                                    "continuity.retrieve", "AGIOS_CORE")
        self.assertTrue(allowed)
        self.assertIsNone(reason)

    def test_authorize_no_permission_when_operation_missing(self):
        conn = seeded_conn()
        allowed, reason = authorize(conn, "agent-muse",
                                    "task.discover", "AGIOS_CORE")
        self.assertFalse(allowed)
        self.assertEqual(reason, "no_permission")

    def test_authorize_scope_denied_when_scope_missing(self):
        # Operation granted, scope not: distinct reason, and the
        # scope check must not run before the permission check.
        conn = seeded_conn()
        allowed, reason = authorize(conn, "agent-muse",
                                    "continuity.retrieve", "CONTINUITY")
        self.assertFalse(allowed)
        self.assertEqual(reason, "scope_denied")

    def test_authorize_unknown_agent_is_no_permission(self):
        conn = seeded_conn()
        allowed, reason = authorize(conn, "ghost",
                                    "continuity.retrieve", "AGIOS_CORE")
        self.assertFalse(allowed)
        self.assertEqual(reason, "no_permission")

    def test_authorize_revoked_agent_is_no_permission(self):
        conn = seeded_conn()
        revoke_agent(conn, "agent-muse")
        allowed, reason = authorize(conn, "agent-muse",
                                    "continuity.retrieve", "AGIOS_CORE")
        self.assertFalse(allowed)
        self.assertEqual(reason, "no_permission")

    def test_authorize_wildcard_scope_allows(self):
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        grant_permission(conn, "agent-a", "event.append")
        grant_scope(conn, "agent-a", "event.append", "*")
        allowed, reason = authorize(conn, "agent-a", "event.append",
                                    "REVENUE")
        self.assertTrue(allowed)
        self.assertIsNone(reason)

    def test_authorize_scope_alone_does_not_grant_operation(self):
        # Scope without the operation-level permission is still denied.
        conn = fresh_conn()
        register_agent(conn, "agent-a", "A")
        grant_scope(conn, "agent-a", "event.append", "AGIOS_CORE")
        self.assertFalse(check_permission(conn, "agent-a", "event.append"))
        allowed, reason = authorize(conn, "agent-a", "event.append",
                                    "AGIOS_CORE")
        self.assertFalse(allowed)
        self.assertEqual(reason, "no_permission")


if __name__ == "__main__":
    unittest.main()
