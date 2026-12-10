"""Tests: gateway operations — the 10 operations of DESIGN §3.

Fixtures are TEST-ONLY: a seeded in-memory mirror (5 events seq 1-5,
8 workstreams, 2 checkpoints, 3 sources, 3 artifacts, 0 tasks) plus
locally registered agents with explicit grants. No live data, no
network. Task/event ids are deterministic uuid5 values over
fixed TEST-ONLY names.
"""

import os
import sqlite3
import sys
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from amacg.canonical import canonical_json
from amacg.gateway.audit import ensure_audit_tables, verify_audit_chain
from amacg.gateway.integrity import verify_event_chain
from amacg.gateway.operations import (
    checkpoint_create,
    continuity_retrieve,
    ensure_operations_tables,
    event_append,
    finding_register,
    handoff_accept,
    handoff_complete,
    handoff_create,
    integrity_verify,
    source_retrieve,
    task_discover,
    task_update_apply,
    task_update_propose,
)
from amacg.gateway.registry import (
    ensure_registry_tables,
    grant_permission,
    register_agent,
    revoke_agent,
)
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


def _test_uuid(kind, key):
    return str(uuid.uuid5(uuid.NAMESPACE_URL,
                          "amacg-test:%s:%s" % (kind, key)))


def seeded_conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    load_schema(conn)
    seed_mirror(conn)
    # Operation-unit tests deliberately tamper with seeded rows to verify
    # detection and refusal paths; schema immutability is tested in test_mirror.
    for trigger in ("continuity_events_immutable_update","continuity_events_immutable_delete",
                    "checkpoints_immutable_update","checkpoints_immutable_delete"):
        conn.execute("DROP TRIGGER IF EXISTS "+trigger)
    ensure_registry_tables(conn)
    ensure_operations_tables(conn)
    ensure_audit_tables(conn)
    register_agent(conn, RESEARCHER, "Meta Muse", owner="Roger")
    register_agent(conn, WORKER, "Worker Agent", owner="Roger")
    register_agent(conn, OWNER, "Owner Operator", owner="Roger")
    for op in RESEARCHER_OPS:
        grant_permission(conn, RESEARCHER, op, granted_by="Roger")
    for op in WORKER_OPS:
        grant_permission(conn, WORKER, op, granted_by="Roger")
    for op in OWNER_OPS:
        grant_permission(conn, OWNER, op, granted_by="Roger")
    return conn


def insert_task(conn, task_id, workstream="AGIOS_CORE", status="planned",
                priority=50, depends_on=None, title="Test task",
                updated_at="2026-12-07T00:00:00+00:00"):
    conn.execute(
        "INSERT INTO tasks (task_id, workstream_id, parent_task_id,"
        " title, objective, status, priority, execution_lane,"
        " build_level, depends_on, acceptance_criteria, evidence,"
        " metadata, created_at, updated_at)"
        " VALUES (?, ?, NULL, ?, ?, ?, ?, 'lane-a', 'atomic', ?, '[]', '[]',"
        " '{}', '2026-12-07T00:00:00+00:00', ?)",
        (task_id, workstream, title, "test objective", status, priority,
         canonical_json(depends_on or []), updated_at))
    conn.commit()


def seeded_event_id(seq):
    return _test_uuid("continuity-event", str(seq))


def seeded_checkpoint_id(version):
    return _test_uuid("checkpoint", version)


def event_count(conn):
    return conn.execute(
        "SELECT COUNT(*) FROM continuity_events").fetchone()[0]


def audit_count(conn):
    return conn.execute(
        "SELECT COUNT(*) FROM amacg_audit_log").fetchone()[0]


def audit_decisions(conn):
    rows = conn.execute(
        "SELECT result, detail FROM amacg_audit_log ORDER BY rowid").fetchall()
    import json
    return [(r["result"], json.loads(r["detail"])) for r in rows]


def propose(conn, proposer, task_id, change, rationale="test rationale"):
    return task_update_propose(
        conn, proposer, task_id=task_id, proposed_change=change,
        rationale=rationale)


class TestContinuityRetrieve(unittest.TestCase):
    def test_retrieve_by_event_id(self):
        conn = seeded_conn()
        res = continuity_retrieve(conn, RESEARCHER,
                                  event_id=seeded_event_id(1))
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(res["data"]["events"]), 1)
        self.assertEqual(res["data"]["events"][0]["sequence_no"], 1)
        self.assertIsNotNone(res["audit_ref"])

    def test_retrieve_by_sequence_range(self):
        conn = seeded_conn()
        res = continuity_retrieve(conn, RESEARCHER,
                                  from_sequence=2, to_sequence=4)
        self.assertTrue(res["ok"], res)
        self.assertEqual([e["sequence_no"] for e in res["data"]["events"]],
                         [2, 3, 4])
        self.assertEqual(res["data"]["total_in_range"], 3)
        self.assertIsNone(res["data"]["next_cursor"])

    def test_retrieve_pagination(self):
        conn = seeded_conn()
        first = continuity_retrieve(conn, RESEARCHER, from_sequence=1,
                                    to_sequence=5, limit=2)
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["data"]["next_cursor"], "2")
        second = continuity_retrieve(conn, RESEARCHER, from_sequence=1,
                                     to_sequence=5, limit=2,
                                     cursor=first["data"]["next_cursor"])
        self.assertEqual(
            [e["sequence_no"] for e in second["data"]["events"]], [3, 4])

    def test_retrieve_by_workstream(self):
        conn = seeded_conn()
        event_append(conn, WORKER, workstream_id="AGIOS_CORE",
                     event_type="gateway.note", title="ws event",
                     summary="for workstream filter", payload={})
        res = continuity_retrieve(conn, RESEARCHER,
                                  workstream_id="AGIOS_CORE")
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(res["data"]["events"]), 1)
        self.assertEqual(res["data"]["events"][0]["sequence_no"], 6)

    def test_retrieve_checkpoint_by_id(self):
        conn = seeded_conn()
        res = continuity_retrieve(conn, RESEARCHER,
                                  checkpoint_id=seeded_checkpoint_id("v1.0"))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["data"]["checkpoint"]["version"], "v1.0")
        self.assertEqual(
            res["data"]["checkpoint"]["checkpoint_name"],
            "AGIOS CONTINUITY ACTIVATION CHECKPOINT")

    def test_event_97_returns_404_in_mirror(self):
        conn = seeded_conn()
        res = continuity_retrieve(
            conn, RESEARCHER,
            event_id="6746a6bb-4598-46c2-8855-578f1d74e271")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "not_found")
        self.assertEqual(res["error"]["http_status"], 404)

    def test_no_selector_rejected(self):
        res = continuity_retrieve(seeded_conn(), RESEARCHER)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")

    def test_bad_limit_and_range_rejected(self):
        conn = seeded_conn()
        self.assertEqual(
            continuity_retrieve(conn, RESEARCHER, from_sequence=1,
                                to_sequence=5, limit=0)["error"]["code"],
            "validation_failed")
        self.assertEqual(
            continuity_retrieve(conn, RESEARCHER, from_sequence=5,
                                to_sequence=1)["error"]["code"],
            "validation_failed")
        self.assertEqual(
            continuity_retrieve(conn, RESEARCHER,
                                workstream_id="NOPE",
                                from_sequence=1)["error"]["code"],
            "validation_failed")

    def test_unknown_agent_denied_and_audited(self):
        conn = seeded_conn()
        before = audit_count(conn)
        res = continuity_retrieve(conn, GHOST, from_sequence=1, to_sequence=2)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "no_permission")
        self.assertEqual(audit_count(conn), before + 1)
        decision, detail = audit_decisions(conn)[-1]
        self.assertEqual(decision, "denied")
        self.assertEqual(detail["deny_reason"], "no_permission")

    def test_retrieve_does_not_mutate_events(self):
        conn = seeded_conn()
        before = conn.execute(
            "SELECT * FROM continuity_events ORDER BY sequence_no").fetchall()
        continuity_retrieve(conn, RESEARCHER, from_sequence=1, to_sequence=5)
        after = conn.execute(
            "SELECT * FROM continuity_events ORDER BY sequence_no").fetchall()
        self.assertEqual([tuple(r) for r in before],
                         [tuple(r) for r in after])


class TestTaskDiscover(unittest.TestCase):
    def _conn_with_tasks(self):
        conn = seeded_conn()
        t1 = _test_uuid("task", "alpha")
        t2 = _test_uuid("task", "beta")
        t3 = _test_uuid("task", "gamma")
        insert_task(conn, t1, status="completed")
        insert_task(conn, t2, status="planned", depends_on=[t1])
        insert_task(conn, t3, status="planned", depends_on=[t2])
        return conn, t1, t2, t3

    def test_list_by_status(self):
        conn, _, _, _ = self._conn_with_tasks()
        res = task_discover(conn, RESEARCHER, status="planned")
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(res["data"]["tasks"]), 2)

    def test_ready_only_and_blocked_by(self):
        conn, t1, t2, t3 = self._conn_with_tasks()
        res = task_discover(conn, RESEARCHER, ready_only=True)
        self.assertTrue(res["ok"], res)
        ready_ids = [t["task_id"] for t in res["data"]["tasks"]]
        self.assertIn(t2, ready_ids)
        self.assertNotIn(t3, ready_ids)
        all_res = task_discover(conn, RESEARCHER)
        by_id = {t["task_id"]: t for t in all_res["data"]["tasks"]}
        self.assertEqual(by_id[t2]["blocked_by"], [])
        self.assertTrue(by_id[t2]["ready"])
        self.assertEqual(by_id[t3]["blocked_by"], [t2])
        self.assertFalse(by_id[t3]["ready"])

    def test_unknown_filter_value_is_rejected(self):
        conn, _, _, _ = self._conn_with_tasks()
        res = task_discover(conn, RESEARCHER, status="no-such-status")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")
        self.assertEqual(res["error"]["http_status"], 400)

    def test_discover_denied_without_permission(self):
        conn = seeded_conn()
        register_agent(conn, "agent-noperm", "No Perm", owner="Roger")
        res = task_discover(conn, "agent-noperm", status="planned")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "no_permission")


class TestSourceRetrieve(unittest.TestCase):
    def test_single_source_fetch(self):
        conn = seeded_conn()
        res = source_retrieve(
            conn, RESEARCHER,
            source_id="agios-system-master-specification.md",
            workstream_id="AGIOS_CORE")
        self.assertTrue(res["ok"], res)
        self.assertEqual(
            res["data"]["original_name"],
            "agios-system-master-specification.md")
        self.assertEqual(res["data"]["linked_artifacts"], [])
        self.assertEqual(res["data"]["citing_events"], [])
        self.assertIsNotNone(res["data"]["sha256"])

    def test_citing_events_link(self):
        conn = seeded_conn()
        source_id = "agios-system-master-specification.md"
        event_append(conn, WORKER, workstream_id="AGIOS_CORE",
                     event_type="gateway.note", title="cites source",
                     summary="cites the spec", payload={},
                     source_refs=[source_id])
        res = source_retrieve(conn, RESEARCHER, source_id=source_id,
                              workstream_id="AGIOS_CORE")
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(res["data"]["citing_events"]), 1)

    def test_unknown_source_404(self):
        res = source_retrieve(seeded_conn(), RESEARCHER,
                              source_id="no-such-source.md",
                              workstream_id="AGIOS_CORE")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "not_found")

    def test_list_sources(self):
        res = source_retrieve(seeded_conn(), RESEARCHER)
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(res["data"]["sources"]), 3)


class TestFindingRegister(unittest.TestCase):
    def test_happy_path_with_artifact_and_proposal(self):
        conn = seeded_conn()
        task_id = _test_uuid("task", "finding-task")
        insert_task(conn, task_id)
        finding = {"summary": "gap found",
                   "proposed_change": {"status": "active"},
                   "rationale": "evidence in the corpus"}
        res = finding_register(
            conn, RESEARCHER, workstream_id="AGIOS_CORE", task_id=task_id,
            title="Finding: gap in task", summary="a gap was found",
            finding=finding,
            artifact={"artifact_name": "Test Finding Artifact",
                      "artifact_type": "report", "version": "v0.1",
                      "storage_uri": "test://finding",
                      "content_hash": "a" * 64, "derived_from": []})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["data"]["sequence_no"], 6)
        self.assertIsNotNone(res["data"]["artifact_id"])
        self.assertIsNotNone(res["data"]["proposal_id"])
        art = conn.execute(
            "SELECT status FROM artifact_registry WHERE artifact_id = ?",
            (res["data"]["artifact_id"],)).fetchone()
        self.assertEqual(art["status"], "draft")
        prop = conn.execute(
            "SELECT status FROM amacg_proposals WHERE proposal_id = ?",
            (res["data"]["proposal_id"],)).fetchone()
        self.assertEqual(prop["status"], "open")
        task = conn.execute(
            "SELECT status FROM tasks WHERE task_id = ?",
            (task_id,)).fetchone()
        self.assertEqual(task["status"], "planned")  # finding never edits tasks

    def test_finding_without_artifact_or_proposal(self):
        conn = seeded_conn()
        res = finding_register(conn, RESEARCHER, workstream_id="CONTINUITY",
                               title="Plain finding", summary="noted",
                               finding={"note": "observed"})
        self.assertTrue(res["ok"], res)
        self.assertIsNone(res["data"]["artifact_id"])
        self.assertIsNone(res["data"]["proposal_id"])

    def test_duplicate_artifact_rejected(self):
        conn = seeded_conn()
        artifact = {"artifact_name": "Dup Artifact", "artifact_type": "x",
                    "version": "v1", "content_hash": "b" * 64,
                    "derived_from": []}
        first = finding_register(conn, RESEARCHER, workstream_id="MOSA",
                                 title="f1", summary="s", finding={},
                                 artifact=artifact)
        self.assertTrue(first["ok"], first)
        second = finding_register(conn, RESEARCHER, workstream_id="MOSA",
                                  title="f2", summary="s", finding={},
                                  artifact=artifact)
        self.assertFalse(second["ok"])
        self.assertEqual(second["error"]["code"], "duplicate_artifact")

    def test_unresolvable_source_ref_rejected(self):
        conn = seeded_conn()
        res = finding_register(conn, RESEARCHER, workstream_id="MOSA",
                               title="f", summary="s", finding={},
                               source_refs=["no-such-source"])
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")

    def test_bad_content_hash_rejected(self):
        conn = seeded_conn()
        res = finding_register(
            conn, RESEARCHER, workstream_id="MOSA", title="f", summary="s",
            finding={},
            artifact={"artifact_name": "A", "artifact_type": "x",
                      "version": "v1", "content_hash": "not-a-hash"})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")

    def test_finding_denied_for_ungranted_agent(self):
        conn = seeded_conn()
        register_agent(conn, "agent-readonly", "Read Only", owner="Roger")
        grant_permission(conn, "agent-readonly", "continuity.retrieve")
        res = finding_register(conn, "agent-readonly",
                               workstream_id="MOSA", title="f", summary="s",
                               finding={})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "no_permission")
        self.assertEqual(event_count(conn), 5)  # nothing appended


class TestTaskUpdatePropose(unittest.TestCase):
    def test_propose_happy_path(self):
        conn = seeded_conn()
        task_id = _test_uuid("task", "propose-task")
        insert_task(conn, task_id)
        res = propose(conn, RESEARCHER, task_id, {"status": "active"})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["data"]["status"], "open")
        self.assertEqual(res["data"]["sequence_no"], 6)
        event = conn.execute(
            "SELECT event_type FROM continuity_events WHERE event_id = ?",
            (res["data"]["event_id"],)).fetchone()
        self.assertEqual(event["event_type"], "task.update.proposed")

    def test_forbidden_field_rejected(self):
        conn = seeded_conn()
        task_id = _test_uuid("task", "propose-task-2")
        insert_task(conn, task_id)
        res = propose(conn, RESEARCHER, task_id, {"title": "new title"})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")

    def test_duplicate_open_proposal_rejected(self):
        conn = seeded_conn()
        task_id = _test_uuid("task", "propose-task-3")
        insert_task(conn, task_id)
        first = propose(conn, RESEARCHER, task_id, {"status": "blocked"})
        self.assertTrue(first["ok"], first)
        second = propose(conn, RESEARCHER, task_id, {"status": "blocked"})
        self.assertFalse(second["ok"])
        self.assertEqual(second["error"]["code"], "duplicate_proposal")

    def test_propose_unknown_task_404(self):
        res = propose(seeded_conn(), RESEARCHER,
                      _test_uuid("task", "missing"), {"status": "blocked"})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "not_found")

    def test_propose_empty_rationale_rejected(self):
        conn = seeded_conn()
        task_id = _test_uuid("task", "propose-task-4")
        insert_task(conn, task_id)
        res = task_update_propose(conn, RESEARCHER, task_id=task_id,
                                  proposed_change={"status": "blocked"},
                                  rationale="")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")


class TestTaskUpdateApply(unittest.TestCase):
    def _proposed(self, conn, task_id, change=None):
        res = propose(conn, RESEARCHER, task_id,
                      change or {"status": "active"})
        self.assertTrue(res["ok"], res)
        return res["data"]["proposal_id"]

    def test_apply_by_different_agent(self):
        conn = seeded_conn()
        task_id = _test_uuid("task", "apply-task")
        insert_task(conn, task_id)
        proposal_id = self._proposed(conn, task_id)
        res = task_update_apply(conn, WORKER, proposal_id=proposal_id,
                                decision="approved",
                                review_note="looks right")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["data"]["status"], "applied")
        self.assertEqual(res["data"]["applied_change"],
                         {"status": "active"})
        task = conn.execute(
            "SELECT status FROM tasks WHERE task_id = ?",
            (task_id,)).fetchone()
        self.assertEqual(task["status"], "active")
        prop = conn.execute(
            "SELECT status, reviewed_by FROM amacg_proposals"
            " WHERE proposal_id = ?", (proposal_id,)).fetchone()
        self.assertEqual(prop["status"], "applied")
        self.assertEqual(prop["reviewed_by"], WORKER)
        event = conn.execute(
            "SELECT event_type FROM continuity_events WHERE event_id = ?",
            (res["data"]["event_id"],)).fetchone()
        self.assertEqual(event["event_type"], "task.update.applied")

    def test_apply_by_author_rejected_separation_of_duties(self):
        conn = seeded_conn()
        task_id = _test_uuid("task", "apply-task-2")
        insert_task(conn, task_id)
        # WORKER holds task.update.apply AND authors the proposal, so
        # the permission gate passes and separation of duties fires.
        res = propose(conn, WORKER, task_id, {"status": "active"})
        self.assertTrue(res["ok"], res)
        proposal_id = res["data"]["proposal_id"]
        before = audit_count(conn)
        res = task_update_apply(conn, WORKER, proposal_id=proposal_id,
                                decision="approved")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "separation_of_duties")
        self.assertEqual(res["error"]["http_status"], 403)
        self.assertEqual(audit_count(conn), before + 1)
        decision, detail = audit_decisions(conn)[-1]
        self.assertEqual(decision, "denied")
        self.assertEqual(detail["deny_reason"], "separation_of_duties")
        task = conn.execute(
            "SELECT status FROM tasks WHERE task_id = ?",
            (task_id,)).fetchone()
        self.assertEqual(task["status"], "planned")

    def test_owner_may_apply_own_proposal(self):
        conn = seeded_conn()
        task_id = _test_uuid("task", "apply-task-owner")
        insert_task(conn, task_id)
        proposal_id = self._proposed(conn, task_id)
        # Owner did not author it; owner applies a researcher's proposal.
        res = task_update_apply(conn, OWNER, proposal_id=proposal_id,
                                decision="approved")
        self.assertTrue(res["ok"], res)

    def test_owner_exempt_from_separation_of_duties(self):
        conn = seeded_conn()
        task_id = _test_uuid("task", "apply-task-owner-2")
        insert_task(conn, task_id)
        res = propose(conn, OWNER, task_id, {"status": "active"})
        self.assertTrue(res["ok"], res)
        applied = task_update_apply(conn, OWNER,
                                    proposal_id=res["data"]["proposal_id"],
                                    decision="approved")
        self.assertTrue(applied["ok"], applied)

    def test_apply_twice_rejected(self):
        conn = seeded_conn()
        task_id = _test_uuid("task", "apply-task-3")
        insert_task(conn, task_id)
        proposal_id = self._proposed(conn, task_id)
        first = task_update_apply(conn, WORKER, proposal_id=proposal_id,
                                  decision="approved")
        self.assertTrue(first["ok"], first)
        second = task_update_apply(conn, WORKER, proposal_id=proposal_id,
                                   decision="approved")
        self.assertFalse(second["ok"])
        self.assertEqual(second["error"]["code"], "proposal_not_open")
        self.assertEqual(second["error"]["http_status"], 409)

    def test_reject_leaves_task_untouched(self):
        conn = seeded_conn()
        task_id = _test_uuid("task", "apply-task-4")
        insert_task(conn, task_id)
        proposal_id = self._proposed(conn, task_id)
        res = task_update_apply(conn, WORKER, proposal_id=proposal_id,
                                decision="rejected",
                                review_note="not enough evidence")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["data"]["status"], "rejected")
        task = conn.execute(
            "SELECT status FROM tasks WHERE task_id = ?",
            (task_id,)).fetchone()
        self.assertEqual(task["status"], "open")
        event = conn.execute(
            "SELECT event_type FROM continuity_events WHERE event_id = ?",
            (res["data"]["event_id"],)).fetchone()
        self.assertEqual(event["event_type"], "task.update.rejected")

    def test_task_changed_since_proposal(self):
        conn = seeded_conn()
        task_id = _test_uuid("task", "apply-task-5")
        insert_task(conn, task_id,
                    updated_at="2026-12-07T00:00:00+00:00")
        res = propose(conn, RESEARCHER, task_id, {"status": "active"})
        proposal_id = res["data"]["proposal_id"]
        # Someone else changes the task after the proposal was created
        # (updated_at strictly later than the proposal's created_at).
        from datetime import datetime, timedelta, timezone
        later = (datetime.now(timezone.utc)
                 + timedelta(hours=1)).isoformat()
        conn.execute(
            "UPDATE tasks SET status = 'blocked',"
            " updated_at = ? WHERE task_id = ?",
            (later, task_id))
        conn.commit()
        applied = task_update_apply(conn, WORKER, proposal_id=proposal_id,
                                    decision="approved")
        self.assertFalse(applied["ok"])
        self.assertEqual(applied["error"]["code"],
                         "task_changed_since_proposal")
        prop = conn.execute(
            "SELECT status FROM amacg_proposals WHERE proposal_id = ?",
            (proposal_id,)).fetchone()
        self.assertEqual(prop["status"], "superseded")
        task = conn.execute(
            "SELECT status FROM tasks WHERE task_id = ?",
            (task_id,)).fetchone()
        self.assertEqual(task["status"], "blocked")

    def test_apply_without_permission_denied(self):
        conn = seeded_conn()
        task_id = _test_uuid("task", "apply-task-6")
        insert_task(conn, task_id)
        proposal_id = self._proposed(conn, task_id)
        res = task_update_apply(conn, RESEARCHER, proposal_id=proposal_id,
                                decision="approved")
        # Researcher lacks task.update.apply AND is the author; the
        # permission denial comes first.
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "no_permission")


class TestEventAppend(unittest.TestCase):
    def test_append_happy_path(self):
        conn = seeded_conn()
        res = event_append(conn, WORKER, workstream_id="CONTINUITY",
                           event_type="gateway.note", title="a note",
                           summary="operator note", payload={"n": 1})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["data"]["sequence_no"], 6)
        head = conn.execute(
            "SELECT previous_event_hash, event_hash FROM continuity_events"
            " WHERE sequence_no = 6").fetchone()
        prev = conn.execute(
            "SELECT event_hash FROM continuity_events"
            " WHERE sequence_no = 5").fetchone()
        self.assertEqual(head["previous_event_hash"], prev["event_hash"])
        ok, problems = verify_event_chain(conn)
        self.assertTrue(ok, problems)

    def test_caller_supplied_chain_fields_rejected(self):
        conn = seeded_conn()
        for forbidden in ("sequence_no", "previous_event_hash",
                          "event_hash", "recorded_at"):
            res = event_append(conn, WORKER, workstream_id="CONTINUITY",
                               event_type="gateway.note", title="t",
                               summary="s", payload={},
                               **{forbidden: "x"})
            self.assertFalse(res["ok"], forbidden)
            self.assertEqual(res["error"]["code"], "validation_failed")

    def test_unknown_event_type_rejected(self):
        res = event_append(seeded_conn(), WORKER, workstream_id="CONTINUITY",
                           event_type="not.a.real.type", title="t",
                           summary="s", payload={})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")

    def test_append_refused_when_chain_tampered(self):
        conn = seeded_conn()
        conn.execute(
            "UPDATE continuity_events SET previous_event_hash = 'deadbeef'"
            " WHERE sequence_no = 3")
        conn.commit()
        before = event_count(conn)
        res = event_append(conn, WORKER, workstream_id="CONTINUITY",
                           event_type="gateway.note", title="t",
                           summary="s", payload={})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "integrity_failed")
        self.assertEqual(res["error"]["http_status"], 503)
        self.assertEqual(event_count(conn), before)
        # Reads still work on a broken chain.
        read = continuity_retrieve(conn, RESEARCHER, from_sequence=1,
                                   to_sequence=5)
        self.assertTrue(read["ok"], read)

    def test_append_denied_for_researcher(self):
        conn = seeded_conn()
        res = event_append(conn, RESEARCHER, workstream_id="CONTINUITY",
                           event_type="gateway.note", title="t",
                           summary="s", payload={})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "no_permission")
        self.assertEqual(event_count(conn), 5)

    def test_append_denied_for_revoked_agent(self):
        conn = seeded_conn()
        revoke_agent(conn, WORKER)
        res = event_append(conn, WORKER, workstream_id="CONTINUITY",
                           event_type="gateway.note", title="t",
                           summary="s", payload={})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "no_permission")

    def test_three_appends_sequence_83_84_85_style(self):
        # Seeded mirror has 5 events; three appends must be 6/7/8 with
        # correct linkage (the live analogue is 83/84/85).
        conn = seeded_conn()
        seqs = []
        for i in range(3):
            res = event_append(conn, WORKER, workstream_id="MOSA",
                               event_type="gateway.note", title="n%d" % i,
                               summary="s", payload={"i": i})
            self.assertTrue(res["ok"], res)
            seqs.append(res["data"]["sequence_no"])
        self.assertEqual(seqs, [6, 7, 8])
        ok, problems = verify_event_chain(conn)
        self.assertTrue(ok, problems)


class TestCheckpointCreate(unittest.TestCase):
    def _head(self, conn):
        row = conn.execute(
            "SELECT sequence_no, event_hash FROM continuity_events"
            " ORDER BY sequence_no DESC LIMIT 1").fetchone()
        return {"sequence_no": row["sequence_no"],
                "event_hash": row["event_hash"]}

    def _params(self, conn, **overrides):
        params = {
            "checkpoint_name":
                "AGIOS UNIVERSAL CONTINUITY AND PORTABLE HANDOFF STANDARD",
            "version": "v1.5",
            "state": {"phase": "test"},
            "executive_summary": "test checkpoint",
            "checkpoint_payload": {"continuity_head": self._head(conn)},
            "supersedes_checkpoint_id": seeded_checkpoint_id("v1.4"),
        }
        params.update(overrides)
        return params

    def test_create_happy_path(self):
        conn = seeded_conn()
        res = checkpoint_create(conn, WORKER, **self._params(conn))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["data"]["version"], "v1.5")
        self.assertIsNotNone(res["data"]["integrity_hash"])
        self.assertEqual(res["data"]["sequence_no"], 6)
        row = conn.execute(
            "SELECT supersedes_checkpoint_id FROM continuity_checkpoints"
            " WHERE checkpoint_id = ?",
            (res["data"]["checkpoint_id"],)).fetchone()
        self.assertEqual(row["supersedes_checkpoint_id"],
                         seeded_checkpoint_id("v1.4"))

    def test_duplicate_version_rejected(self):
        conn = seeded_conn()
        res = checkpoint_create(conn, WORKER, **self._params(
            conn, version="v1.4",
            supersedes_checkpoint_id=seeded_checkpoint_id("v1.0")))
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "duplicate_checkpoint_version")

    def test_supersede_non_head_rejected(self):
        conn = seeded_conn()
        first = checkpoint_create(conn, WORKER, **self._params(conn))
        self.assertTrue(first["ok"], first)
        # v1.4 is no longer a head (v1.5 supersedes it now).
        second = checkpoint_create(conn, WORKER, **self._params(
            conn, version="v1.6",
            supersedes_checkpoint_id=seeded_checkpoint_id("v1.4")))
        self.assertFalse(second["ok"])
        self.assertEqual(second["error"]["code"], "checkpoint_not_head")

    def test_bad_continuity_head_rejected(self):
        conn = seeded_conn()
        bad = {"continuity_head": {"sequence_no": 999,
                                   "event_hash": "0" * 64}}
        res = checkpoint_create(conn, WORKER, **self._params(
            conn, checkpoint_payload=bad))
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")

    def test_missing_continuity_head_rejected(self):
        conn = seeded_conn()
        res = checkpoint_create(conn, WORKER, **self._params(
            conn, checkpoint_payload={"note": "no head"}))
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")

    def test_create_refused_when_checkpoint_chain_broken(self):
        conn = seeded_conn()
        v10 = seeded_checkpoint_id("v1.0")
        v14 = seeded_checkpoint_id("v1.4")
        conn.execute(
            "UPDATE continuity_checkpoints SET supersedes_checkpoint_id = ?"
            " WHERE checkpoint_id = ?", (v14, v10))
        conn.execute(
            "UPDATE continuity_checkpoints SET supersedes_checkpoint_id = ?"
            " WHERE checkpoint_id = ?", (v10, v14))
        conn.commit()
        before = conn.execute(
            "SELECT COUNT(*) FROM continuity_checkpoints").fetchone()[0]
        res = checkpoint_create(conn, WORKER, **self._params(conn))
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "integrity_failed")
        after = conn.execute(
            "SELECT COUNT(*) FROM continuity_checkpoints").fetchone()[0]
        self.assertEqual(after, before)

    def test_checkpoint_create_denied_for_researcher(self):
        conn = seeded_conn()
        res = checkpoint_create(conn, RESEARCHER, **self._params(conn))
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "no_permission")


class TestIntegrityVerify(unittest.TestCase):
    def test_valid_mirror_writes_verified_event(self):
        conn = seeded_conn()
        res = integrity_verify(conn, RESEARCHER)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["data"]["valid"])
        self.assertEqual(res["data"]["checked"]["events"], 5)
        self.assertEqual(res["data"]["checked"]["checkpoints"], 2)
        self.assertEqual(res["data"]["head"]["sequence_no"], 5)
        self.assertEqual(res["data"]["failures"], [])
        self.assertIsNotNone(res["data"]["event_id"])
        event = conn.execute(
            "SELECT event_type, sequence_no FROM continuity_events"
            " WHERE event_id = ?", (res["data"]["event_id"],)).fetchone()
        self.assertEqual(event["event_type"], "gateway.integrity_verified")
        self.assertEqual(event["sequence_no"], 6)
        ok, problems = verify_event_chain(conn)
        self.assertTrue(ok, problems)

    def test_tampered_chain_reports_failure_and_appends_nothing(self):
        conn = seeded_conn()
        conn.execute(
            "UPDATE continuity_events SET payload = '{\"tampered\": true}'"
            " WHERE sequence_no = 2")
        conn.commit()
        before = event_count(conn)
        res = integrity_verify(conn, RESEARCHER)
        self.assertTrue(res["ok"], res)  # the operation ran
        self.assertFalse(res["data"]["valid"])
        self.assertTrue(any(f["kind"] == "hash_mismatch"
                            for f in res["data"]["failures"]), res["data"])
        self.assertTrue(any(f["at"] == "2"
                            for f in res["data"]["failures"]), res["data"])
        self.assertIsNone(res["data"]["event_id"])
        self.assertEqual(event_count(conn), before)
        # Reads still work after a failed verification.
        read = continuity_retrieve(conn, RESEARCHER, from_sequence=1,
                                   to_sequence=5)
        self.assertTrue(read["ok"], read)

    def test_sequence_gap_detected(self):
        conn = seeded_conn()
        conn.execute(
            "DELETE FROM continuity_events WHERE sequence_no = 4")
        conn.commit()
        res = integrity_verify(conn, RESEARCHER)
        self.assertFalse(res["data"]["valid"])
        self.assertTrue(any(f["kind"] == "sequence_gap"
                            for f in res["data"]["failures"]), res["data"])

    def test_range_verification(self):
        conn = seeded_conn()
        res = integrity_verify(conn, RESEARCHER, from_sequence=2,
                               to_sequence=4)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["data"]["valid"], res["data"])
        conn.execute(
            "UPDATE continuity_events SET title = 'forged'"
            " WHERE sequence_no = 3")
        conn.commit()
        res = integrity_verify(conn, RESEARCHER, from_sequence=2,
                               to_sequence=4)
        self.assertFalse(res["data"]["valid"])
        self.assertTrue(any(f["at"] == "3"
                            for f in res["data"]["failures"]), res["data"])

    def test_counts_mismatch_reported(self):
        conn = seeded_conn()
        # Delete a middle row: count (4) != head sequence_no (5).
        conn.execute(
            "DELETE FROM continuity_events WHERE sequence_no = 3")
        conn.commit()
        res = integrity_verify(conn, RESEARCHER, verify=["counts"])
        self.assertFalse(res["data"]["valid"])
        self.assertTrue(any(f["kind"] == "count_mismatch"
                            for f in res["data"]["failures"]), res["data"])

    def test_verify_denied_without_permission(self):
        conn = seeded_conn()
        register_agent(conn, "agent-noperm", "No Perm", owner="Roger")
        res = integrity_verify(conn, "agent-noperm")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "no_permission")


class TestHandoffs(unittest.TestCase):
    def _bundle(self, **overrides):
        bundle = {
            "summary": "Handing over the continuity audit",
            "state_summary": {"task_status": "open", "completed": ["audit"],
                              "remaining": ["report"],
                              "blocked_by": []},
            "context": {"key_facts": ["chain is valid"],
                        "source_refs": [],
                        "open_questions": ["who reviews?"],
                        "decisions_made": []},
            "instructions": "Finish the report and hand it back.",
            "constraints": ["do not modify production"],
        }
        bundle.update(overrides)
        return bundle

    def _create(self, conn, creator=RESEARCHER, to=WORKER, task_id=None):
        return handoff_create(conn, creator, to_agent_id=to,
                              task_id=task_id, workstream_id="AGIOS_CORE",
                              context_bundle=self._bundle())

    def test_create_accept_complete_flow(self):
        conn = seeded_conn()
        task_id = _test_uuid("task", "handoff-task")
        insert_task(conn, task_id)
        created = self._create(conn, task_id=task_id)
        self.assertTrue(created["ok"], created)
        self.assertEqual(created["data"]["state"], "open")
        self.assertEqual(created["data"]["sequence_no"], 6)
        handoff_id = created["data"]["handoff_id"]
        accepted = handoff_accept(conn, WORKER, handoff_id=handoff_id)
        self.assertTrue(accepted["ok"], accepted)
        self.assertEqual(accepted["data"]["state"], "accepted")
        self.assertEqual(accepted["data"]["sequence_no"], 7)
        completed = handoff_complete(conn, WORKER, handoff_id=handoff_id,
                                     outcome="Report finished.",
                                     event_id=accepted["data"]["event_id"])
        self.assertTrue(completed["ok"], completed)
        self.assertEqual(completed["data"]["state"], "completed")
        self.assertEqual(completed["data"]["sequence_no"], 8)
        row = conn.execute(
            "SELECT state, accepted_by, outcome FROM amacg_handoffs"
            " WHERE handoff_id = ?", (handoff_id,)).fetchone()
        self.assertEqual(row["state"], "completed")
        self.assertEqual(row["accepted_by"], WORKER)
        self.assertEqual(row["outcome"], "Report finished.")

    def test_accept_by_wrong_agent_rejected(self):
        conn = seeded_conn()
        created = self._create(conn)
        res = handoff_accept(conn, RESEARCHER,
                             handoff_id=created["data"]["handoff_id"])
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "handoff_not_recipient")
        self.assertEqual(res["error"]["http_status"], 403)

    def test_accept_twice_rejected(self):
        conn = seeded_conn()
        created = self._create(conn)
        first = handoff_accept(conn, WORKER,
                               handoff_id=created["data"]["handoff_id"])
        self.assertTrue(first["ok"], first)
        second = handoff_accept(conn, WORKER,
                                handoff_id=created["data"]["handoff_id"])
        self.assertFalse(second["ok"])
        self.assertEqual(second["error"]["code"], "handoff_not_open")

    def test_complete_by_non_recipient_rejected(self):
        conn = seeded_conn()
        created = self._create(conn)
        handoff_accept(conn, WORKER, handoff_id=created["data"]["handoff_id"])
        res = handoff_complete(conn, RESEARCHER,
                               handoff_id=created["data"]["handoff_id"],
                               outcome="not mine to finish")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "handoff_not_recipient")

    def test_secret_field_in_bundle_rejected(self):
        conn = seeded_conn()
        bundle = self._bundle()
        bundle["context"]["api_key"] = "should-not-be-here"
        res = handoff_create(conn, RESEARCHER, to_agent_id=WORKER,
                             workstream_id="AGIOS_CORE",
                             context_bundle=bundle)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")

    def test_key_facts_field_is_allowed(self):
        # The specified §5.2 "key_facts" field must not trip the
        # secret-field scan (see operations.py deviation 6).
        conn = seeded_conn()
        res = self._create(conn)
        self.assertTrue(res["ok"], res)

    def test_expired_handoff_cannot_be_accepted(self):
        conn = seeded_conn()
        res = handoff_create(
            conn, RESEARCHER, to_agent_id=WORKER,
            workstream_id="AGIOS_CORE",
            context_bundle=self._bundle(),
            expires_at="2020-01-01T00:00:00+00:00")
        self.assertTrue(res["ok"], res)
        accepted = handoff_accept(conn, WORKER,
                                  handoff_id=res["data"]["handoff_id"])
        self.assertFalse(accepted["ok"])
        self.assertEqual(accepted["error"]["code"], "handoff_expired")
        row = conn.execute(
            "SELECT state FROM amacg_handoffs WHERE handoff_id = ?",
            (res["data"]["handoff_id"],)).fetchone()
        self.assertEqual(row["state"], "expired")

    def test_create_to_unknown_agent_rejected(self):
        conn = seeded_conn()
        res = handoff_create(conn, RESEARCHER, to_agent_id="agent-nobody",
                             workstream_id="AGIOS_CORE",
                             context_bundle=self._bundle())
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")

    def test_create_to_star_requires_task(self):
        conn = seeded_conn()
        res = handoff_create(conn, RESEARCHER, to_agent_id="*",
                             workstream_id="AGIOS_CORE",
                             context_bundle=self._bundle())
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "validation_failed")
        task_id = _test_uuid("task", "star-task")
        insert_task(conn, task_id)
        ok_res = handoff_create(conn, RESEARCHER, to_agent_id="*",
                                task_id=task_id, workstream_id="AGIOS_CORE",
                                context_bundle=self._bundle())
        self.assertTrue(ok_res["ok"], ok_res)
        # Any active agent may accept a "*" handoff and becomes the
        # recorded recipient.
        accepted = handoff_accept(conn, WORKER,
                                  handoff_id=ok_res["data"]["handoff_id"])
        self.assertTrue(accepted["ok"], accepted)
        row = conn.execute(
            "SELECT to_agent_id FROM amacg_handoffs WHERE handoff_id = ?",
            (ok_res["data"]["handoff_id"],)).fetchone()
        self.assertEqual(row["to_agent_id"], WORKER)


class TestAuditCoverage(unittest.TestCase):
    def test_allowed_and_denied_attempts_are_audited(self):
        conn = seeded_conn()
        before = audit_count(conn)
        ok_res = continuity_retrieve(conn, RESEARCHER, from_sequence=1,
                                     to_sequence=2)
        self.assertTrue(ok_res["ok"])
        denied = event_append(conn, RESEARCHER, workstream_id="MOSA",
                              event_type="gateway.note", title="t",
                              summary="s", payload={})
        self.assertFalse(denied["ok"])
        self.assertEqual(audit_count(conn), before + 2)
        decisions = audit_decisions(conn)[-2:]
        self.assertEqual(decisions[0][0], "allowed")
        self.assertEqual(decisions[1][0], "denied")
        self.assertEqual(decisions[1][1]["deny_reason"], "no_permission")

    def test_audit_chain_verifies_after_mixed_calls(self):
        conn = seeded_conn()
        continuity_retrieve(conn, RESEARCHER, from_sequence=1, to_sequence=5)
        event_append(conn, WORKER, workstream_id="MOSA",
                     event_type="gateway.note", title="t", summary="s",
                     payload={})
        event_append(conn, GHOST, workstream_id="MOSA",
                     event_type="gateway.note", title="t", summary="s",
                     payload={})
        integrity_verify(conn, RESEARCHER)
        ok, problems = verify_audit_chain(conn)
        self.assertTrue(ok, problems)

    def test_every_operation_returns_an_audit_ref(self):
        conn = seeded_conn()
        task_id = _test_uuid("task", "audit-task")
        insert_task(conn, task_id)
        results = [
            continuity_retrieve(conn, RESEARCHER, from_sequence=1,
                                to_sequence=2),
            task_discover(conn, RESEARCHER),
            source_retrieve(conn, RESEARCHER),
            finding_register(conn, RESEARCHER, workstream_id="MOSA",
                             title="f", summary="s", finding={}),
            propose(conn, RESEARCHER, task_id, {"status": "blocked"}),
            event_append(conn, WORKER, workstream_id="MOSA",
                         event_type="gateway.note", title="t", summary="s",
                         payload={}),
            integrity_verify(conn, RESEARCHER),
        ]
        for res in results:
            self.assertIsNotNone(res["audit_ref"], res)
            row = conn.execute(
                "SELECT audit_id FROM amacg_audit_log WHERE audit_id = ?",
                (res["audit_ref"],)).fetchone()
            self.assertIsNotNone(row, res)


if __name__ == "__main__":
    unittest.main()
