#!/usr/bin/env python3
"""Tests for the self-orienting continuity bootstrap.

Temp stores are built with the REAL one-store / dual-db initializers
and ingest paths — never fixtures that fake the ledger. Nothing here
touches the live store, Supabase, or any existing file.
"""

import importlib.util
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BOOTSTRAP_DIR = REPO_ROOT / "bootstrap"

sys.path.insert(0, str(REPO_ROOT))


def _load_core():
    spec = importlib.util.spec_from_file_location(
        "bootstrap_core_under_test", BOOTSTRAP_DIR / "bootstrap.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bootstrap_core_under_test"] = mod
    spec.loader.exec_module(mod)
    return mod


core = _load_core()
one_store = core._load_one_store()
dual_db = core._load_dual_db()

from calibration import components as cal_components  # noqa: E402
from calibration import store as cal_store  # noqa: E402

SOURCE_SHA = "ab" * 32
RUN_ID = "bootstrap-test-run-1"
EXTRACTED_AT = "2026-12-08T00:00:00Z"

# Near-duplicate pair: 20 words, differing only in the last word.
# 5-word shingles: 16 each, 15 shared -> Jaccard 15/17 ~= 0.88, which
# is >= FLAG_JACCARD (0.80) and < AUTO_MERGE_JACCARD (0.95), so the
# second atom is flagged needs_review instead of auto-merged.
ATOM_A = ("the quick brown fox jumps over the lazy dog near the river"
          " bank at dawn in winter light")
ATOM_B = ("the quick brown fox jumps over the lazy dog near the river"
          " bank at dawn in winter frost")
ATOM_C = ("a completely different record about ledger checkpoints and"
          " continuity events for the apex build system")


def _write_jsonl(path, atoms):
    with open(path, "w", encoding="utf-8") as fh:
        for atom in atoms:
            fh.write(json.dumps(atom) + "\n")


def _build_one_store(tmpdir, atoms):
    """Return the path of a one-store file ingested with ``atoms``."""
    store = Path(tmpdir) / "agios_store.db"
    one_store.initialize(store)
    if atoms:
        jsonl = Path(tmpdir) / "atoms.jsonl"
        _write_jsonl(jsonl, atoms)
        one_store.ingest_file(jsonl, store)
    return store


def _build_dual_db(tmpdir, atoms):
    """Return the directory holding an ingested dual-db pair."""
    pair_dir = Path(tmpdir) / "pair"
    pair_dir.mkdir()
    lib, cont = dual_db.paths_for(pair_dir)
    dual_db.initialize(lib, cont)
    if atoms:
        jsonl = Path(tmpdir) / "atoms.jsonl"
        _write_jsonl(jsonl, atoms)
        dual_db.ingest_file(jsonl, lib, cont)
    return pair_dir


def _make_atoms(lib):
    return [
        lib.make_atom(ATOM_A, "fact", "src/a.txt", SOURCE_SHA, RUN_ID,
                      EXTRACTED_AT),
        lib.make_atom(ATOM_B, "fact", "src/a.txt", SOURCE_SHA, RUN_ID,
                      EXTRACTED_AT),
        lib.make_atom(ATOM_C, "fact", "src/b.txt", SOURCE_SHA, RUN_ID,
                      EXTRACTED_AT),
    ]


def _tasks_input(tmpdir):
    path = Path(tmpdir) / "tasks.json"
    tasks = [
        {"id": "task-1", "title": "First open task", "status": "ready"},
        {"id": "task-2", "title": "Second open task", "status": "open"},
        {"id": "task-3", "title": "Done task", "status": "done"},
        {"id": "task-4", "title": "Blocked task",
         "status": "blocked"},
    ]
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"tasks": tasks}, fh)
    return path


def _checkpoints_input(tmpdir):
    path = Path(tmpdir) / "checkpoints.json"
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"checkpoints": [
            {"name": "continuity-v1.6", "version": "v1.6",
             "created_at": "2026-12-07T05:00:00Z"},
            {"name": "continuity-v1.7", "version": "v1.7",
             "created_at": "2026-12-07T05:05:00Z"},
        ]}, fh)
    return path


def _calibration_db(tmpdir):
    path = Path(tmpdir) / "calibration.db"
    cal_store.initialize(path)
    return path


class TestOrientationOneStore(unittest.TestCase):
    def test_valid_store_head_checkpoint_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            atoms = _make_atoms(one_store)
            store = _build_one_store(tmp, atoms)
            brief = core.orient(
                store, tasks=_tasks_input(tmp),
                checkpoints=_checkpoints_input(tmp),
                calibration_db=_calibration_db(tmp))
            self.assertEqual(brief["store"]["kind"], "one-store")
            self.assertEqual(brief["store"]["schema_version"], "onestore-1")
            self.assertTrue(brief["ledger"]["valid"])
            self.assertGreaterEqual(brief["ledger"]["events"], 4)
            head = brief["ledger"]["head"]
            self.assertIsInstance(head, str)
            self.assertEqual(len(head), 64)
            # Cross-check the head against the library's own verifier.
            chain = one_store.verify_chain(store)
            self.assertEqual(head, chain["head"])
            self.assertEqual(brief["atoms"]["total"], 3)
            self.assertEqual(brief["atoms"]["by_status"].get("needs_review"),
                             1)
            self.assertEqual(brief["needs_review"]["count"], 1)
            oldest = brief["needs_review"]["oldest"]
            self.assertEqual(oldest["id"], atoms[1]["id"])
            self.assertEqual(oldest["extracted_at"], EXTRACTED_AT)
            # Checkpoint from the input file: latest wins.
            self.assertEqual(brief["checkpoint"]["name"], "continuity-v1.7")
            self.assertEqual(brief["checkpoint"]["version"], "v1.7")
            self.assertEqual(brief["checkpoint"]["source"], "input")
            # Tasks by status from the input file.
            self.assertEqual(brief["tasks"]["total"], 4)
            self.assertEqual(brief["tasks"]["open_count"], 3)
            self.assertEqual(brief["tasks"]["by_status"]["ready"], 1)
            self.assertEqual(brief["tasks"]["by_status"]["done"], 1)
            # Calibration DB: freshly initialised, nothing calibrated.
            self.assertEqual(brief["calibration"]["status"], "read")
            self.assertEqual(
                sorted(brief["calibration"]["uncalibrated"]),
                sorted(cal_components.list_components()))
            self.assertEqual(brief["calibration"]["not_present"], [])
            # The blocked task is a pending decision for a human.
            kinds = [d["kind"] for d in brief["pending_decisions"]]
            self.assertIn("needs_review_atom", kinds)
            self.assertIn("task_awaiting_decision", kinds)
            self.assertEqual(brief["undetermined"], [])

    def test_valid_store_without_optional_inputs_is_honest(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = _build_one_store(tmp, _make_atoms(one_store))
            brief = core.orient(store)
            self.assertTrue(brief["ledger"]["valid"])
            self.assertIsNone(brief["checkpoint"]["name"])
            self.assertFalse(brief["checkpoint"]["determined"])
            self.assertFalse(brief["tasks"]["determined"])
            self.assertIsNone(brief["tasks"]["total"])
            self.assertEqual(brief["calibration"]["status"], "unknown")
            self.assertEqual(len(brief["undetermined"]), 3)
            self.assertTrue(any("checkpoint" in u
                                for u in brief["undetermined"]))
            self.assertTrue(any("tasks" in u
                                for u in brief["undetermined"]))
            self.assertTrue(any("calibration" in u
                                for u in brief["undetermined"]))

    def test_empty_store_nothing_determined(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = _build_one_store(tmp, [])
            brief = core.orient(store)
            self.assertTrue(brief["ledger"]["valid"])
            self.assertEqual(brief["ledger"]["events"], 0)
            self.assertIsNone(brief["ledger"]["head"])
            self.assertEqual(brief["atoms"]["total"], 0)
            self.assertEqual(brief["needs_review"]["count"], 0)
            self.assertIsNone(brief["needs_review"]["oldest"])
            self.assertFalse(brief["checkpoint"]["determined"])
            self.assertFalse(brief["tasks"]["determined"])
            self.assertEqual(brief["calibration"]["status"], "unknown")
            self.assertEqual(brief["pending_decisions"], [])
            self.assertGreaterEqual(len(brief["undetermined"]), 3)

    def test_missing_store_raises(self):
        with self.assertRaises(core.BootstrapError):
            core.orient("/nonexistent/path/agios_store.db")


class TestOrientationDualDb(unittest.TestCase):
    def test_valid_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            pair_dir = _build_dual_db(tmp, _make_atoms(dual_db))
            brief = core.orient(pair_dir)
            self.assertEqual(brief["store"]["kind"], "dual-db")
            self.assertTrue(brief["ledger"]["valid"])
            self.assertGreaterEqual(brief["ledger"]["events"], 4)
            self.assertEqual(brief["atoms"]["total"], 3)
            self.assertEqual(brief["needs_review"]["count"], 1)
            self.assertEqual(brief["needs_review"]["oldest"]["id"],
                             _make_atoms(dual_db)[1]["id"])

    def test_empty_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            pair_dir = _build_dual_db(tmp, [])
            brief = core.orient(pair_dir)
            self.assertTrue(brief["ledger"]["valid"])
            self.assertEqual(brief["ledger"]["events"], 0)
            self.assertEqual(brief["atoms"]["total"], 0)


class TestReviewAndLoop(unittest.TestCase):
    def _brief_and_loop(self, tmp):
        store = _build_one_store(tmp, _make_atoms(one_store))
        brief = core.orient(store, tasks=_tasks_input(tmp),
                            calibration_db=_calibration_db(tmp))
        return store, brief, core.Loop(store)

    def test_review_ranked_with_reasons_and_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, brief, loop = self._brief_and_loop(tmp)
            proposals = loop.review(brief)
            self.assertGreaterEqual(len(proposals), 3)
            ranks = [p["rank"] for p in proposals]
            self.assertEqual(ranks, sorted(ranks))
            self.assertEqual(proposals[0]["kind"], "digest_needs_review")
            self.assertTrue(proposals[0]["executable"])
            for p in proposals:
                self.assertTrue(p["reason"])
                self.assertIsInstance(p["evidence"], dict)
                self.assertTrue(p["evidence"])
                self.assertTrue(p["id"].startswith("prop_"))
            kinds = [p["kind"] for p in proposals]
            self.assertIn("digest_open_tasks", kinds)
            self.assertIn("write_orientation_digest", kinds)
            # Calibration advisory is listed but not executable.
            cal = [p for p in proposals
                   if p["kind"] == "calibration_uncalibrated"]
            self.assertEqual(len(cal), 1)
            self.assertFalse(cal[0]["executable"])

    def test_execute_without_approval_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, brief, loop = self._brief_and_loop(tmp)
            proposals = loop.review(brief)
            pid = proposals[0]["id"]
            with self.assertRaises(core.ApprovalRequiredError):
                loop.execute(pid, brief=brief)
            # Nothing was recorded: no run log, no execution.
            self.assertFalse((Path(tmp) / core.RUNS_FILENAME).exists())
            self.assertEqual(loop.status()["counts"]["executed"], 0)
            # The store itself is untouched: ledger still verifies.
            self.assertTrue(one_store.verify_chain(store)["valid"])

    def test_approve_then_execute_records_outcome(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, brief, loop = self._brief_and_loop(tmp)
            proposals = loop.review(brief)
            pid = proposals[0]["id"]
            record = loop.approve(pid, actor="Roger",
                                  rationale="review the flagged atoms first")
            self.assertEqual(record["actor"], "Roger")
            self.assertEqual(record["rationale"],
                             "review the flagged atoms first")
            self.assertIn("approved_at", record)
            outcome = loop.execute(pid, brief=brief)
            self.assertEqual(outcome["status"], "ok")
            self.assertEqual(outcome["proposal_id"], pid)
            self.assertEqual(outcome["executor"], "digest")
            self.assertEqual(outcome["approval"]["actor"], "Roger")
            self.assertEqual(outcome["ledger_head_at_run"],
                             brief["ledger"]["head"])
            # Digest file written beside the store, carrying the brief.
            digest_path = Path(outcome["result"]["path"])
            self.assertTrue(digest_path.exists())
            with open(digest_path, encoding="utf-8") as fh:
                content = json.load(fh)
            self.assertEqual(content["needs_review"]["count"], 1)
            # Run log: one line, carrying proposal + approval + outcome.
            runs_path = Path(tmp) / core.RUNS_FILENAME
            self.assertTrue(runs_path.exists())
            with open(runs_path, encoding="utf-8") as fh:
                lines = [json.loads(line) for line in fh if line.strip()]
            self.assertEqual(len(lines), 1)
            self.assertEqual(lines[0]["proposal_id"], pid)
            self.assertEqual(lines[0]["approval"]["actor"], "Roger")
            self.assertEqual(lines[0]["status"], "ok")
            # The store's own ledger gained NO bootstrap event.
            kinds = {r["kind"] for r in _event_kinds(store)}
            self.assertNotIn("bootstrap_executed", kinds)

    def test_rereview_after_execution_proposes_next_item(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, brief, loop = self._brief_and_loop(tmp)
            first = loop.review(brief)
            first_ids = {p["id"] for p in first}
            top = first[0]
            loop.approve(top["id"], actor="Roger",
                         rationale="do the review digest first")
            loop.execute(top["id"], brief=brief)
            second = loop.review(brief)
            second_ids = {p["id"] for p in second}
            self.assertNotIn(top["id"], second_ids)
            self.assertTrue(second_ids - {top["id"]})
            self.assertEqual(second[0]["kind"], "digest_open_tasks")
            # Executing everything leaves nothing new to propose.
            for p in list(second):
                if p["executable"]:
                    loop.approve(p["id"], actor="Roger",
                                 rationale="proceed")
                    loop.execute(p["id"], brief=brief)
            third = loop.review(brief)
            self.assertEqual(
                [p for p in third if p["executable"]], [])

    def test_approve_requires_actor_and_rationale(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, brief, loop = self._brief_and_loop(tmp)
            pid = loop.review(brief)[0]["id"]
            with self.assertRaises(core.BootstrapError):
                loop.approve(pid, actor="", rationale="because")
            with self.assertRaises(core.BootstrapError):
                loop.approve(pid, actor="Roger", rationale="  ")
            with self.assertRaises(core.UnknownProposalError):
                loop.approve("prop_nope_0000000000000000",
                            actor="Roger", rationale="x")

    def test_execute_twice_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, brief, loop = self._brief_and_loop(tmp)
            pid = loop.review(brief)[0]["id"]
            loop.approve(pid, actor="Roger", rationale="go")
            loop.execute(pid, brief=brief)
            with self.assertRaises(core.BootstrapError):
                loop.execute(pid, brief=brief)

    def test_status_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, brief, loop = self._brief_and_loop(tmp)
            proposals = loop.review(brief)
            st = loop.status()
            self.assertEqual(st["counts"]["open"], len(proposals))
            self.assertEqual(st["counts"]["approved"], 0)
            self.assertEqual(st["counts"]["executed"], 0)
            loop.approve(proposals[0]["id"], actor="Roger",
                         rationale="go")
            loop.execute(proposals[0]["id"], brief=brief)
            st = loop.status()
            self.assertEqual(st["counts"]["executed"], 1)
            self.assertEqual(st["counts"]["approved"], 0)
            self.assertEqual(st["counts"]["open"], len(proposals) - 1)


class TestTamperedLedger(unittest.TestCase):
    def test_tamper_reported_invalid_and_nothing_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = _build_one_store(tmp, _make_atoms(one_store))
            conn = sqlite3.connect(str(store))
            try:
                conn.execute("UPDATE events SET hash=? WHERE seq=1",
                             ("00" * 32,))
                conn.commit()
            finally:
                conn.close()
            brief = core.orient(store)
            self.assertFalse(brief["ledger"]["valid"])
            self.assertEqual(brief["ledger"]["failed_seq"], 1)
            self.assertIsNotNone(brief["ledger"]["reason"])
            self.assertTrue(any("untrustworthy" in u
                                for u in brief["undetermined"]))
            proposals = core.review_proposals(brief)
            self.assertTrue(proposals)
            self.assertEqual(
                [p for p in proposals if p["executable"]], [])
            self.assertEqual(proposals[0]["kind"], "ledger_invalid")

    def test_empty_store_review_proposes_nothing_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = _build_one_store(tmp, [])
            brief = core.orient(store)
            proposals = core.review_proposals(brief)
            self.assertEqual(len(proposals), 1)
            self.assertEqual(proposals[0]["kind"], "empty_store")
            self.assertFalse(proposals[0]["executable"])


class TestExecutors(unittest.TestCase):
    def test_noop_executor_changes_nothing(self):
        result = core.noop_executor({"id": "prop_x"}, {})
        self.assertEqual(result["status"], "noop")

    def test_register_custom_executor(self):
        calls = []

        def _echo(proposal, context):
            calls.append(proposal["id"])
            return {"status": "echoed"}

        core.register_executor("echo-test", _echo)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                store = _build_one_store(tmp, _make_atoms(one_store))
                brief = core.orient(store)
                loop = core.Loop(store)
                proposals = loop.review(brief)
                pid = proposals[0]["id"]
                # Point the proposal at the custom executor.
                loop.proposals[pid]["executor"] = "echo-test"
                loop.approve(pid, actor="Roger", rationale="test")
                outcome = loop.execute(pid, brief=brief)
                self.assertEqual(outcome["result"], {"status": "echoed"})
                self.assertEqual(calls, [pid])
        finally:
            core.EXECUTORS.pop("echo-test", None)


class TestCli(unittest.TestCase):
    def test_cli_orient_review_approve_run_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = _build_one_store(tmp, _make_atoms(one_store))
            cli = str(BOOTSTRAP_DIR / "cli.py")

            def _run(*args):
                return subprocess.run(
                    [sys.executable, cli, *args],
                    capture_output=True, text=True, cwd=str(REPO_ROOT))

            out = _run("orient", "--store", str(store))
            self.assertEqual(out.returncode, 0, out.stderr)
            brief = json.loads(out.stdout)
            self.assertTrue(brief["ledger"]["valid"])

            out = _run("review", "--store", str(store))
            self.assertEqual(out.returncode, 0, out.stderr)
            review = json.loads(out.stdout)
            pid = review["proposals"][0]["id"]

            # run refuses without approval
            out = _run("run", "--store", str(store), "--proposal", pid)
            self.assertEqual(out.returncode, 2)
            self.assertIn("REFUSED", out.stderr)

            out = _run("approve", "--store", str(store), "--proposal", pid,
                       "--actor", "Roger", "--rationale", "cli test")
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertEqual(json.loads(out.stdout)["approved"]["actor"],
                             "Roger")

            out = _run("run", "--store", str(store), "--proposal", pid)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertEqual(
                json.loads(out.stdout)["executed"]["status"], "ok")

            out = _run("status", "--store", str(store))
            self.assertEqual(out.returncode, 0, out.stderr)
            status = json.loads(out.stdout)
            self.assertEqual(status["counts"]["executed"], 1)


def _event_kinds(store_path):
    conn = sqlite3.connect(str(store_path))
    try:
        return [dict(kind=r[0]) for r in
                conn.execute("SELECT kind FROM events")]
    finally:
        conn.close()


if __name__ == "__main__":
    unittest.main()
