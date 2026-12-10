"""Seed the local SQLite mirror with values actually read from the project.

TEST-ONLY HASH RULE — READ FIRST:
    Every hash in this file (``event_hash``, ``previous_event_hash``,
    ``integrity_hash``, ``sha256``, ``content_hash``) is computed LOCALLY
    by this script over the seeded fixture content, using
    ``amacg.canonical``. These are TEST FIXTURES for exercising the
    gateway verifiers. They are NOT values from the live Supabase
    project AGIOS-CONTINUITY-CORE and must never be presented, stored,
    or compared as if they were. The live project's real hashes were
    not part of the Dec 7, 2026 read-only review and are not reproduced
    here.

What is seeded — only values from that Dec 7 read:
    * 8 workstreams: AGIOS_CORE, BUSINESS_OPS, CONTINUITY,
      INTERNAL_ASSETS, MONETIZATION, MOSA, REVENUE (status ``active``)
      and WORKFORCE (status ``planned``). The review gave ids and
      statuses only; ``name`` is set to the id verbatim (the only name
      value actually read) and every other column is NULL / ``{}``.
    * 5 continuity events, sequence_no 1-5. The review confirmed the
      chain runs sequence_no 1-82 but did NOT list the titles of
      events 1-5. Required text fields therefore use explicit
      TEST-ONLY placeholders, not invented live titles or summaries.
      The chain linkage (GENESIS -> ... ) is structural and TEST-ONLY
      in hash value.
    * 2 checkpoints: v1.0 "AGIOS CONTINUITY ACTIVATION CHECKPOINT"
      and v1.4 "AGIOS UNIVERSAL CONTINUITY AND PORTABLE HANDOFF
      STANDARD" (exact names/versions from the review). Required
      fields absent from the source read use TEST-ONLY placeholders
      or the actual schema default. The v1.4 supersede link is left
      NULL: v1.3 was not seeded and a link must not be invented.
    * 3 sources: "AGIOS_Master_Report_Continuity_Protocol_v1.md",
      "agios-system-master-specification.md",
      "APEX_AGIOS_COMPLETE_SYSTEM_BUILD_AND_AGENT_WORKFORCE_SPEC.md".
    * 3 artifacts: "AGIOS Universal Continuity and Portable Handoff
      Standard" (continuity_standard), "AGIOS Pre-Report Readiness
      Gap Audit" (readiness_audit), "AGIOS Master Reconstruction and
      Evidence Control Framework" (governance_framework).

NOT seeded (content not in the read — do not invent it):
    * tasks (31 live rows, none named in the read), events 6-82,
      checkpoints v1.1-v1.3, the other 6 sources / 31 artifacts.
      Known anchors from the assignment itself — continuity event 97
      (6746a6bb-4598-46c2-8855-578f1d74e271) and task
      e78eb9cb-a875-4d37-8e44-90c0b6cea660 — are recorded in
      ``amacg/README.md`` but not seeded, because their titles and
      payloads were not in the read.

Idempotency: every insert is ``INSERT OR IGNORE`` on the primary key
and every id is deterministic (uuid5 over a fixed TEST-ONLY name), so
re-running the seed changes nothing. Required-but-unobserved fields
use explicit TEST-ONLY markers or schema defaults so the fixture
satisfies the verified live NOT NULL/CHECK contract. Such values are
never treated as observed project facts.

Usage:
    python3 -m amacg.mirror.seed [path/to/mirror.db]
    (default path: amacg/mirror.db next to this package's parent)
"""

import argparse
import sqlite3
import sys
import uuid
from pathlib import Path

from amacg.canonical import (
    GENESIS,
    canonical_json,
    compute_checkpoint_hash,
    compute_event_hash,
    sha256_hex,
)
from amacg.mirror import load_schema, open_mirror

# Fixed timestamp for every seeded row: the date of the read-only review.
# Deterministic so re-seeding produces identical rows and hashes.
SEED_TIMESTAMP = "2026-12-07T00:00:00+00:00"

SEED_NOTE = "TEST-ONLY fixture: seeded locally Dec 8, 2026; not a live value"


def _test_uuid(kind, key):
    """Deterministic TEST-ONLY uuid for a seeded row."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "amacg-test:%s:%s" % (kind, key)))


# --- Values actually read (Dec 7, 2026 review) ---------------------------

# (workstream_id, status). Name is the id verbatim; nothing else was read.
KNOWN_WORKSTREAMS = [
    ("AGIOS_CORE", "active"),
    ("BUSINESS_OPS", "active"),
    ("CONTINUITY", "active"),
    ("INTERNAL_ASSETS", "active"),
    ("MONETIZATION", "active"),
    ("MOSA", "active"),
    ("REVENUE", "active"),
    ("WORKFORCE", "planned"),
]

# (version, checkpoint_name). Only v1.0 and v1.4 names were in the read.
KNOWN_CHECKPOINTS = [
    ("v1.0", "AGIOS CONTINUITY ACTIVATION CHECKPOINT"),
    ("v1.4", "AGIOS UNIVERSAL CONTINUITY AND PORTABLE HANDOFF STANDARD"),
]

# Original file names, exactly as read. source_id is the name verbatim.
KNOWN_SOURCES = [
    "AGIOS_Master_Report_Continuity_Protocol_v1.md",
    "agios-system-master-specification.md",
    "APEX_AGIOS_COMPLETE_SYSTEM_BUILD_AND_AGENT_WORKFORCE_SPEC.md",
]

# (artifact_name, artifact_type). Versions/statuses were not in the read.
KNOWN_ARTIFACTS = [
    ("AGIOS Universal Continuity and Portable Handoff Standard",
     "continuity_standard"),
    ("AGIOS Pre-Report Readiness Gap Audit", "readiness_audit"),
    ("AGIOS Master Reconstruction and Evidence Control Framework",
     "governance_framework"),
]

# Event sequence numbers confirmed present (chain runs 1-82 live).
# Titles were NOT in the read, so they are seeded NULL (see header).
KNOWN_EVENT_SEQUENCES = [1, 2, 3, 4, 5]


def _seed_workstreams(conn):
    for workstream_id, status in KNOWN_WORKSTREAMS:
        conn.execute(
            "INSERT OR IGNORE INTO workstreams"
            "(workstream_id, name, objective, status, priority,"
            " parallel_lane, constraints, current_state,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 50, ?, '{}', '{}', ?, ?)",
            (workstream_id, workstream_id, "TEST FIXTURE — objective not in source snapshot",
             status, "unspecified_test_fixture", SEED_TIMESTAMP, SEED_TIMESTAMP),
        )


def _seed_events(conn):
    previous_hash = GENESIS
    for seq in KNOWN_EVENT_SEQUENCES:
        event_id = _test_uuid("continuity-event", str(seq))
        row = {
            "sequence_no": seq,
            "occurred_at": SEED_TIMESTAMP,
            "recorded_at": SEED_TIMESTAMP,
            "event_type": "test_fixture_unclassified",
            "workstream_id": None,
            "title": "TEST FIXTURE — title not in source snapshot",
            "summary": "TEST FIXTURE — summary not in source snapshot",
            "payload": "{}",
            "source_refs": "[]",
            # Provenance marks the fixture; it is part of the hashed content.
            "provenance": canonical_json({"seed_note": SEED_NOTE}),
        }
        # TEST-ONLY: hash computed locally over this fixture content.
        event_hash = compute_event_hash(row, previous_hash)
        conn.execute(
            "INSERT OR IGNORE INTO continuity_events"
            "(event_id, sequence_no, occurred_at, recorded_at, event_type,"
            " workstream_id, title, summary, payload, source_refs,"
            " provenance, previous_event_hash, event_hash)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (event_id, seq, row["occurred_at"], row["recorded_at"],
             row["event_type"], row["workstream_id"], row["title"],
             row["summary"], row["payload"], row["source_refs"],
             row["provenance"], previous_hash, event_hash),
        )
        previous_hash = event_hash


def _seed_checkpoints(conn):
    for version, name in KNOWN_CHECKPOINTS:
        checkpoint_id = _test_uuid("checkpoint", version)
        row = {
            "checkpoint_name": name,
            "version": version,
            "created_at": SEED_TIMESTAMP,
            "state": "active",  # verified schema default; fixture-only
            "executive_summary": "TEST FIXTURE — summary not in source snapshot",
            "checkpoint_payload": "{}",
            "source_refs": "[]",
            # v1.4 supersedes v1.3 live, but v1.3's id was not in the
            # read, so no link is invented here.
            "supersedes_checkpoint_id": None,
        }
        # TEST-ONLY: integrity hash computed locally over this fixture.
        integrity_hash = compute_checkpoint_hash(row)
        conn.execute(
            "INSERT OR IGNORE INTO continuity_checkpoints"
            "(checkpoint_id, checkpoint_name, version, created_at, state,"
            " executive_summary, checkpoint_payload, source_refs,"
            " integrity_hash, supersedes_checkpoint_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (checkpoint_id, name, version, row["created_at"], row["state"],
             row["executive_summary"], row["checkpoint_payload"],
             row["source_refs"], integrity_hash,
             row["supersedes_checkpoint_id"]),
        )


def _seed_sources(conn):
    for original_name in KNOWN_SOURCES:
        # TEST-ONLY: sha256 computed locally over the seeded name only.
        digest = sha256_hex(canonical_json({"original_name": original_name}))
        conn.execute(
            "INSERT OR IGNORE INTO source_registry"
            "(source_id, original_name, source_type, storage_uri,"
            " content_type, byte_size, sha256, source_created_at,"
            " ingested_at, processing_state, metadata)"
            " VALUES (?, ?, 'test_fixture_unspecified', NULL, NULL, NULL, ?, NULL, ?, 'unprocessed', ?)",
            (original_name, original_name, digest, SEED_TIMESTAMP,
             canonical_json({"seed_note": SEED_NOTE})),
        )


def _seed_artifacts(conn):
    for artifact_name, artifact_type in KNOWN_ARTIFACTS:
        artifact_id = _test_uuid("artifact", artifact_name)
        # TEST-ONLY: content hash computed locally over name + type.
        digest = sha256_hex(canonical_json(
            {"artifact_name": artifact_name, "artifact_type": artifact_type}))
        conn.execute(
            "INSERT OR IGNORE INTO artifact_registry"
            "(artifact_id, artifact_name, artifact_type, version,"
            " workstream_id, storage_uri, content_hash, status,"
            " derived_from, metadata, created_at)"
            " VALUES (?, ?, ?, NULL, NULL, NULL, ?, 'draft', '[]', ?, ?)",
            (artifact_id, artifact_name, artifact_type, digest,
             canonical_json({"seed_note": SEED_NOTE}), SEED_TIMESTAMP),
        )


def seed_mirror(conn):
    """Seed the mirror tables on *conn*. Idempotent; returns row counts."""
    load_schema(conn)
    _seed_workstreams(conn)
    _seed_events(conn)
    _seed_checkpoints(conn)
    _seed_sources(conn)
    _seed_artifacts(conn)
    conn.commit()
    counts = {}
    for table in ("workstreams", "tasks", "continuity_events",
                  "continuity_checkpoints", "source_registry",
                  "artifact_registry"):
        counts[table] = conn.execute(
            "SELECT COUNT(*) FROM %s" % table).fetchone()[0]
    return counts


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Seed the AMACG local SQLite mirror (TEST-ONLY data).")
    parser.add_argument(
        "db_path", nargs="?",
        default=str(Path(__file__).resolve().parent.parent / "mirror.db"),
        help="SQLite mirror file to create/seed (default: amacg/mirror.db)")
    args = parser.parse_args(argv)
    conn = open_mirror(args.db_path)
    try:
        counts = seed_mirror(conn)
    finally:
        conn.close()
    for table, count in counts.items():
        print("%s: %d" % (table, count))
    print("Seeded TEST-ONLY fixture data into %s" % args.db_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
