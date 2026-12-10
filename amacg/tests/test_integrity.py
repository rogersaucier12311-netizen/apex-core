"""Tests: integrity verifiers on good and tampered chains."""

import os
import sqlite3
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from amacg.gateway.integrity import (
    verify_checkpoint_chain,
    verify_event_chain,
    verify_references,
)
from amacg.mirror import load_schema
from amacg.mirror.seed import seed_mirror


def seeded_conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    load_schema(conn)
    seed_mirror(conn)
    # Integrity unit tests deliberately simulate privileged DB tampering.
    # The separate mirror tests verify ordinary UPDATE/DELETE immutability.
    for trigger in ("continuity_events_immutable_update","continuity_events_immutable_delete",
                    "checkpoints_immutable_update","checkpoints_immutable_delete"):
        conn.execute("DROP TRIGGER IF EXISTS "+trigger)
    return conn


class TestEventChainGood(unittest.TestCase):
    def test_seeded_chain_is_valid(self):
        ok, problems = verify_event_chain(seeded_conn())
        self.assertTrue(ok, problems)

    def test_empty_chain_is_invalid(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        load_schema(conn)
        ok, problems = verify_event_chain(conn)
        self.assertFalse(ok)
        self.assertTrue(any("empty" in p for p in problems))

    def test_verifier_does_not_mutate(self):
        conn = seeded_conn()
        before = conn.execute(
            "SELECT * FROM continuity_events ORDER BY sequence_no").fetchall()
        verify_event_chain(conn)
        after = conn.execute(
            "SELECT * FROM continuity_events ORDER BY sequence_no").fetchall()
        self.assertEqual([tuple(r) for r in before],
                         [tuple(r) for r in after])


class TestEventChainTampered(unittest.TestCase):
    def test_wrong_previous_hash_detected(self):
        conn = seeded_conn()
        conn.execute(
            "UPDATE continuity_events SET previous_event_hash = 'deadbeef'"
            " WHERE sequence_no = 3")
        conn.commit()
        ok, problems = verify_event_chain(conn)
        self.assertFalse(ok)
        self.assertTrue(any("3" in p and "previous_event_hash" in p
                            for p in problems), problems)

    def test_tampered_payload_detected(self):
        conn = seeded_conn()
        conn.execute(
            "UPDATE continuity_events SET payload = '{\"tampered\": true}'"
            " WHERE sequence_no = 2")
        conn.commit()
        ok, problems = verify_event_chain(conn)
        self.assertFalse(ok)
        self.assertTrue(any("2" in p and "event_hash" in p
                            for p in problems), problems)

    def test_tampered_title_detected(self):
        conn = seeded_conn()
        conn.execute(
            "UPDATE continuity_events SET title = 'forged title'"
            " WHERE sequence_no = 4")
        conn.commit()
        ok, problems = verify_event_chain(conn)
        self.assertFalse(ok, problems)

    def test_gap_in_sequence_detected(self):
        conn = seeded_conn()
        conn.execute("DELETE FROM continuity_events WHERE sequence_no = 3")
        conn.commit()
        ok, problems = verify_event_chain(conn)
        self.assertFalse(ok)
        self.assertTrue(any("4" in p for p in problems), problems)

    def test_missing_first_event_detected(self):
        conn = seeded_conn()
        conn.execute("DELETE FROM continuity_events WHERE sequence_no = 1")
        conn.commit()
        ok, problems = verify_event_chain(conn)
        self.assertFalse(ok)
        self.assertTrue(any("expected 1" in p for p in problems), problems)


class TestCheckpointChain(unittest.TestCase):
    def test_seeded_checkpoints_valid(self):
        ok, problems = verify_checkpoint_chain(seeded_conn())
        self.assertTrue(ok, problems)

    def test_broken_supersede_link_detected(self):
        conn = seeded_conn()
        v14 = conn.execute(
            "SELECT checkpoint_id FROM continuity_checkpoints"
            " WHERE version = 'v1.4'").fetchone()[0]
        # FK enforcement must be off to plant the dangling link the
        # verifier is supposed to catch (a mirror loaded without
        # enforcement, or edited by hand, can hold one).
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            "UPDATE continuity_checkpoints SET supersedes_checkpoint_id = ?"
            " WHERE checkpoint_id = ?",
            ("00000000-0000-0000-0000-000000000000", v14))
        conn.commit()
        ok, problems = verify_checkpoint_chain(conn)
        self.assertFalse(ok)
        self.assertTrue(any("missing checkpoint" in p for p in problems),
                        problems)

    def test_supersede_cycle_detected(self):
        conn = seeded_conn()
        rows = conn.execute(
            "SELECT checkpoint_id FROM continuity_checkpoints").fetchall()
        first, second = rows[0][0], rows[1][0]
        conn.execute(
            "UPDATE continuity_checkpoints SET supersedes_checkpoint_id = ?"
            " WHERE checkpoint_id = ?", (second, first))
        conn.execute(
            "UPDATE continuity_checkpoints SET supersedes_checkpoint_id = ?"
            " WHERE checkpoint_id = ?", (first, second))
        conn.commit()
        ok, problems = verify_checkpoint_chain(conn)
        self.assertFalse(ok)
        self.assertTrue(any("cycle" in p for p in problems), problems)

    def test_self_supersede_detected(self):
        conn = seeded_conn()
        row = conn.execute(
            "SELECT checkpoint_id FROM continuity_checkpoints"
            " WHERE version = 'v1.0'").fetchone()
        conn.execute(
            "UPDATE continuity_checkpoints SET supersedes_checkpoint_id = ?"
            " WHERE checkpoint_id = ?", (row[0], row[0]))
        conn.commit()
        ok, problems = verify_checkpoint_chain(conn)
        self.assertFalse(ok)
        self.assertTrue(any("itself" in p for p in problems), problems)

    def test_valid_supersede_link_passes(self):
        conn = seeded_conn()
        v10 = conn.execute(
            "SELECT checkpoint_id FROM continuity_checkpoints"
            " WHERE version = 'v1.0'").fetchone()[0]
        v14 = conn.execute(
            "SELECT checkpoint_id FROM continuity_checkpoints"
            " WHERE version = 'v1.4'").fetchone()[0]
        # v1.4 supersedes v1.0 (fixture link; live it supersedes v1.3).
        conn.execute(
            "UPDATE continuity_checkpoints SET supersedes_checkpoint_id = ?"
            " WHERE checkpoint_id = ?", (v10, v14))
        conn.commit()
        ok, problems = verify_checkpoint_chain(conn)
        self.assertTrue(ok, problems)


class TestReferences(unittest.TestCase):
    def test_seeded_mirror_references_valid(self):
        ok, problems = verify_references(seeded_conn())
        self.assertTrue(ok, problems)

    def test_dangling_depends_on_detected(self):
        conn = seeded_conn()
        conn.execute(
            "INSERT INTO tasks (task_id, workstream_id, title,"
            " depends_on) VALUES (?, 'CONTINUITY', 't', ?)",
            ("task-a", '["no-such-task"]'))
        conn.commit()
        ok, problems = verify_references(conn)
        self.assertFalse(ok)
        self.assertTrue(any("depends_on" in p and "no-such-task" in p
                            for p in problems), problems)

    def test_dangling_parent_task_detected(self):
        conn = seeded_conn()
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            "INSERT INTO tasks (task_id, workstream_id, parent_task_id,"
            " title) VALUES (?, 'CONTINUITY', ?, 't')",
            ("task-a", "no-such-parent"))
        conn.commit()
        ok, problems = verify_references(conn)
        self.assertFalse(ok)
        self.assertTrue(any("parent_task_id" in p for p in problems), problems)

    def test_dangling_workstream_detected(self):
        conn = seeded_conn()
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            "INSERT INTO tasks (task_id, workstream_id, title)"
            " VALUES (?, 'NO_SUCH_WORKSTREAM', 't')",
            ("task-a",))
        conn.execute(
            "INSERT INTO artifact_registry (artifact_id, artifact_name,"
            " artifact_type, workstream_id)"
            " VALUES (?, 'a', 't', 'NO_SUCH_WORKSTREAM')",
            ("artifact-a",))
        conn.commit()
        ok, problems = verify_references(conn)
        self.assertFalse(ok)
        self.assertEqual(len([p for p in problems
                              if "NO_SUCH_WORKSTREAM" in p]), 2, problems)

    def test_malformed_depends_on_detected(self):
        conn = seeded_conn()
        conn.execute(
            "INSERT INTO tasks (task_id, workstream_id, title, depends_on)"
            " VALUES (?, 'CONTINUITY', 't', 'not-json')",
            ("task-a",))
        conn.commit()
        ok, problems = verify_references(conn)
        self.assertFalse(ok)
        self.assertTrue(any("depends_on" in p and "malformed" in p
                            for p in problems), problems)

    def test_valid_task_references_pass(self):
        conn = seeded_conn()
        conn.execute(
            "INSERT INTO tasks (task_id, workstream_id, title, depends_on)"
            " VALUES ('task-parent', 'CONTINUITY', 'parent', '[]')")
        conn.execute(
            "INSERT INTO tasks (task_id, workstream_id, parent_task_id,"
            " title, depends_on)"
            " VALUES ('task-child', 'CONTINUITY', 'task-parent', 'child',"
            " '[\"task-parent\"]')")
        conn.commit()
        ok, problems = verify_references(conn)
        self.assertTrue(ok, problems)


if __name__ == "__main__":
    unittest.main()
