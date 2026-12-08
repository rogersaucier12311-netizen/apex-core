"""Tests: mirror schema creation, seed content, seed idempotency."""

import os
import sqlite3
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from amacg.canonical import compute_checkpoint_hash, compute_event_hash, GENESIS
from amacg.gateway.integrity import verify_event_chain
from amacg.mirror import load_schema
from amacg.mirror.seed import (
    KNOWN_ARTIFACTS,
    KNOWN_CHECKPOINTS,
    KNOWN_EVENT_SEQUENCES,
    KNOWN_SOURCES,
    KNOWN_WORKSTREAMS,
    seed_mirror,
)


def fresh_conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    load_schema(conn)
    return conn


EXPECTED_COLUMNS = {
    "workstreams": ["workstream_id", "name", "objective", "status",
                    "priority", "parallel_lane", "constraints",
                    "current_state", "created_at", "updated_at"],
    "tasks": ["task_id", "workstream_id", "parent_task_id", "title",
              "objective", "status", "priority", "execution_lane",
              "build_level", "depends_on", "acceptance_criteria",
              "evidence", "metadata", "created_at", "updated_at"],
    "continuity_events": ["event_id", "sequence_no", "occurred_at",
                          "recorded_at", "event_type", "workstream_id",
                          "title", "summary", "payload", "source_refs",
                          "provenance", "previous_event_hash", "event_hash"],
    "continuity_checkpoints": ["checkpoint_id", "checkpoint_name", "version",
                               "created_at", "state", "executive_summary",
                               "checkpoint_payload", "source_refs",
                               "integrity_hash", "supersedes_checkpoint_id"],
    "source_registry": ["source_id", "original_name", "source_type",
                        "storage_uri", "content_type", "byte_size", "sha256",
                        "source_created_at", "ingested_at",
                        "processing_state", "metadata"],
    "artifact_registry": ["artifact_id", "artifact_name", "artifact_type",
                          "version", "workstream_id", "storage_uri",
                          "content_hash", "status", "derived_from",
                          "metadata", "created_at"],
}


class TestSchema(unittest.TestCase):
    def test_all_six_tables_created(self):
        conn = fresh_conn()
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        for table in EXPECTED_COLUMNS:
            self.assertIn(table, tables)

    def test_columns_match_live_names(self):
        conn = fresh_conn()
        for table, expected in EXPECTED_COLUMNS.items():
            actual = [r[1] for r in conn.execute(
                "PRAGMA table_info(%s)" % table)]
            self.assertEqual(actual, expected, table)

    def test_load_schema_is_idempotent(self):
        conn = fresh_conn()
        load_schema(conn)  # second load must not raise
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        for table in EXPECTED_COLUMNS:
            self.assertIn(table, tables)


class TestSeed(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_conn()

    def test_seed_counts(self):
        counts = seed_mirror(self.conn)
        self.assertEqual(counts["workstreams"], 8)
        self.assertEqual(counts["continuity_events"], 5)
        self.assertEqual(counts["continuity_checkpoints"], 2)
        self.assertEqual(counts["source_registry"], 3)
        self.assertEqual(counts["artifact_registry"], 3)
        self.assertEqual(counts["tasks"], 0)

    def test_seed_workstream_ids_and_statuses(self):
        seed_mirror(self.conn)
        rows = self.conn.execute(
            "SELECT workstream_id, status FROM workstreams").fetchall()
        found = {r["workstream_id"]: r["status"] for r in rows}
        self.assertEqual(found, dict(KNOWN_WORKSTREAMS))
        self.assertEqual(found["WORKFORCE"], "planned")
        for wid, _status in KNOWN_WORKSTREAMS:
            if wid != "WORKFORCE":
                self.assertEqual(found[wid], "active")

    def test_seed_checkpoint_names_and_versions(self):
        seed_mirror(self.conn)
        rows = self.conn.execute(
            "SELECT version, checkpoint_name FROM continuity_checkpoints"
        ).fetchall()
        found = {(r["version"], r["checkpoint_name"]) for r in rows}
        self.assertEqual(found, set(KNOWN_CHECKPOINTS))

    def test_seed_source_names(self):
        seed_mirror(self.conn)
        rows = self.conn.execute(
            "SELECT source_id, original_name FROM source_registry").fetchall()
        found = {r["original_name"] for r in rows}
        self.assertEqual(found, set(KNOWN_SOURCES))
        for row in rows:
            self.assertEqual(row["source_id"], row["original_name"])

    def test_seed_artifact_names_and_types(self):
        seed_mirror(self.conn)
        rows = self.conn.execute(
            "SELECT artifact_name, artifact_type FROM artifact_registry"
        ).fetchall()
        found = {(r["artifact_name"], r["artifact_type"]) for r in rows}
        self.assertEqual(found, set(KNOWN_ARTIFACTS))

    def test_seed_event_sequences(self):
        seed_mirror(self.conn)
        seqs = [r[0] for r in self.conn.execute(
            "SELECT sequence_no FROM continuity_events ORDER BY sequence_no")]
        self.assertEqual(seqs, KNOWN_EVENT_SEQUENCES)

    def test_seed_idempotent(self):
        first = seed_mirror(self.conn)
        hashes_first = [r[0] for r in self.conn.execute(
            "SELECT event_hash FROM continuity_events ORDER BY sequence_no")]
        second = seed_mirror(self.conn)
        hashes_second = [r[0] for r in self.conn.execute(
            "SELECT event_hash FROM continuity_events ORDER BY sequence_no")]
        self.assertEqual(first, second)
        self.assertEqual(hashes_first, hashes_second)

    def test_seeded_event_hashes_recompute(self):
        """Stored TEST-ONLY hashes match the canonical recomputation."""
        seed_mirror(self.conn)
        rows = self.conn.execute(
            "SELECT * FROM continuity_events ORDER BY sequence_no").fetchall()
        previous = GENESIS
        for row in rows:
            self.assertEqual(row["previous_event_hash"], previous)
            self.assertEqual(row["event_hash"],
                             compute_event_hash(dict(row), previous))
            previous = row["event_hash"]

    def test_seeded_checkpoint_hashes_recompute(self):
        seed_mirror(self.conn)
        rows = self.conn.execute(
            "SELECT * FROM continuity_checkpoints").fetchall()
        for row in rows:
            self.assertEqual(row["integrity_hash"],
                             compute_checkpoint_hash(dict(row)))

    def test_seeded_chain_verifies_clean(self):
        seed_mirror(self.conn)
        ok, problems = verify_event_chain(self.conn)
        self.assertTrue(ok, problems)


if __name__ == "__main__":
    unittest.main()
