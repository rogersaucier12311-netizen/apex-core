#!/usr/bin/env python3
"""Tests for the bootstrap <-> assets wiring (asset_loop).

Temp one-store files are built with the REAL one-store initializer
and ingest path; temp registries are real SQLite registry files.
Nothing here touches the live store, Supabase, or any existing file.
The store's ledger must gain no bootstrap event kind in any test.
"""

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BOOTSTRAP_DIR = REPO_ROOT / "bootstrap"

sys.path.insert(0, str(REPO_ROOT))


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


core = _load_module("bootstrap_core_under_test_al", BOOTSTRAP_DIR / "bootstrap.py")
asset_loop_mod = _load_module("asset_loop_under_test", BOOTSTRAP_DIR / "asset_loop.py")
one_store = core._load_one_store()

from assets import registry as registry_mod  # noqa: E402

AssetLoop = asset_loop_mod.AssetLoop
# Exception classes must come from asset_loop's own bootstrap load:
# asset_loop loads bootstrap.py under its own module name, so its
# exception classes are distinct objects from the test's direct load.
BootstrapError = asset_loop_mod.BootstrapError
ApprovalRequiredError = asset_loop_mod.ApprovalRequiredError

SOURCE_SHA = "ab" * 32
RUN_ID = "asset-loop-test-run-1"
EXTRACTED_AT = "2026-12-08T00:00:00Z"

ATOM_A = ("the quick brown fox jumps over the lazy dog near the river"
          " bank at dawn in winter light")
ATOM_B = ("a completely different record about ledger checkpoints and"
          " continuity events for the apex build system")


def _write_jsonl(path, atoms):
    with open(path, "w", encoding="utf-8") as fh:
        for atom in atoms:
            fh.write(json.dumps(atom) + "\n")


def _build_one_store(tmpdir, atoms):
    store = Path(tmpdir) / "agios_store.db"
    one_store.initialize(store)
    if atoms:
        jsonl = Path(tmpdir) / "atoms.jsonl"
        _write_jsonl(jsonl, atoms)
        one_store.ingest_file(jsonl, store)
    return store


def _make_atoms(lib):
    return [
        lib.make_atom(ATOM_A, "fact", "src/a.txt", SOURCE_SHA, RUN_ID,
                      EXTRACTED_AT),
        lib.make_atom(ATOM_B, "fact", "src/b.txt", SOURCE_SHA, RUN_ID,
                      EXTRACTED_AT),
    ]


def _tasks_input(tmpdir):
    path = Path(tmpdir) / "tasks.json"
    tasks = [
        {"id": "task-research", "title": "Research the corpus",
         "status": "ready"},
        {"id": "task-review", "title": "Review the checkpoint",
         "status": "ready"},
        {"id": "task-unmet", "title": "Needs a capability nobody has",
         "status": "ready"},
        {"id": "task-noreq", "title": "No requirements supplied",
         "status": "ready"},
        {"id": "task-done", "title": "Already done", "status": "done"},
    ]
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"tasks": tasks}, fh)
    return path


REQUIREMENTS = {
    "task-research": [{"capability": "research", "min_level": 0.5,
                       "weight": 1.0}],
    "task-review": [{"capability": "review", "min_level": 0.5,
                     "weight": 1.0}],
    "task-unmet": [{"capability": "quantum_teleport", "min_level": 0.9,
                    "weight": 1.0}],
}


def _seed_registry(db_path):
    reg = registry_mod.Registry(db_path)
    reg.register("meta-muse", "Meta Muse", "researcher",
                 capabilities=[{"capability": "research", "level": 0.9},
                               {"capability": "review", "level": 0.6}],
                 cost_value=0.0, cost_unit="usd/call", status="active")
    reg.register("verifier-1", "Verifier One", "verifier",
                 capabilities=[{"capability": "review", "level": 0.95}],
                 cost_value=0.01, cost_unit="usd/call", status="active")
    reg.register("weak-tool", "Weak Tool", "tool",
                 capabilities=[{"capability": "research", "level": 0.2}],
                 status="active")
    reg.register("standby-only", "Standby Only", "researcher",
                 capabilities=[{"capability": "research", "level": 1.0}],
                 status="standby")
    return reg


class AssetLoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmp.name)
        self.store = _build_one_store(
            self.tmpdir, _make_atoms(one_store))
        self.registry_db = self.tmpdir / "assets.db"
        _seed_registry(self.registry_db)
        self.loop = AssetLoop(self.store, self.registry_db,
                              task_requirements=REQUIREMENTS)
        self.brief = self.loop.orient(
            tasks=_tasks_input(self.tmpdir))

    def tearDown(self):
        self.tmp.cleanup()

    # -- orient ------------------------------------------------------
    def test_orient_brief_has_open_tasks(self):
        self.assertTrue(self.brief["ledger"]["valid"])
        self.assertEqual(self.brief["tasks"]["open_count"], 4)
        self.assertEqual(
            {t["id"] for t in self.brief["tasks"]["open"]},
            {"task-research", "task-review", "task-unmet", "task-noreq"})

    # -- research ----------------------------------------------------
    def test_research_best_fit_picks_capability_match(self):
        research = self.loop.research(self.brief)
        by_task = {r["task_id"]: r for r in research["researched"]}
        self.assertEqual(by_task["task-research"]["best"]["asset_id"],
                         "meta-muse")
        self.assertEqual(by_task["task-review"]["best"]["asset_id"],
                         "verifier-1")
        # Standby asset is never ranked, weak tool hard-fails.
        self.assertEqual(
            {r["task_id"] for r in research["researched"]},
            {"task-research", "task-review"})

    def test_research_abstains_when_no_asset_can_do_task(self):
        research = self.loop.research(self.brief)
        self.assertEqual(
            [r["task_id"] for r in research["abstained"]],
            ["task-unmet"])
        self.assertEqual(research["abstained"][0]["decision"], "ABSTAIN")
        self.assertIsNone(research["abstained"][0]["best"])

    def test_research_never_invents_requirements(self):
        research = self.loop.research(self.brief)
        self.assertEqual(
            [u["task_id"] for u in research["unresearched"]],
            ["task-noreq"])
        self.assertIn("never inferred",
                      research["unresearched"][0]["reason"])

    def test_research_hard_fail_excludes_below_minimum_asset(self):
        research = self.loop.research(self.brief)
        ranked = research["researched"][0]
        self.assertNotIn(
            "weak-tool",
            [e["asset_id"] for e in ranked["ranking"]])
        excluded = {e["asset_id"]: e["reason"]
                    for e in ranked["excluded"]}
        self.assertIn("weak-tool", excluded)
        self.assertIn("hard fail", excluded["weak-tool"])

    def test_research_carries_advisory_xovei_cross_check(self):
        research = self.loop.research(self.brief)
        best = research["researched"][0]["best"]
        advisory = best["xovei_advisory"]
        self.assertTrue(advisory.get("available"))
        self.assertIn("assumptions", advisory)
        self.assertIn("advisory only", " ".join(advisory["assumptions"]))

    # -- propose -----------------------------------------------------
    def test_propose_stores_asset_proposal_and_stages_gate(self):
        result = self.loop.propose(self.brief)
        self.assertEqual(result["events_seen"], 2)
        self.assertEqual(len(result["asset_proposals"]), 2)
        self.assertEqual(len(result["bootstrap_proposals"]), 2)
        # Asset proposals carry the bootstrap-derived event id.
        for stored in result["asset_proposals"]:
            self.assertTrue(stored["event_id"].startswith("bootstrap:"))
            self.assertEqual(stored["status"], "proposed")
        # ABSTAIN task produces no proposal, reported as unmatched.
        self.assertEqual(
            [u["task_id"] for u in result["unmatched"]],
            ["task-unmet"])
        # Bootstrap proposals are executable and gated (no approval yet).
        for proposal in result["bootstrap_proposals"]:
            self.assertTrue(proposal["executable"])
            self.assertEqual(proposal["executor"], "activate_asset")
            self.assertEqual(
                proposal["executor_args"]["registry_db"],
                str(self.registry_db))

    def test_propose_is_idempotent_for_live_proposals(self):
        first = self.loop.propose(self.brief)
        second = self.loop.propose(self.brief)
        self.assertEqual(
            [p["id"] for p in first["asset_proposals"]],
            [p["id"] for p in second["asset_proposals"]])
        self.assertEqual(
            [p["id"] for p in first["bootstrap_proposals"]],
            [p["id"] for p in second["bootstrap_proposals"]])
        self.assertEqual(
            len(self.loop.registry.list_proposals()), 2)

    # -- approve / execute (the human gate) --------------------------
    def _staged(self):
        result = self.loop.propose(self.brief)
        return result["bootstrap_proposals"][0]

    def test_execute_without_approval_is_refused(self):
        proposal = self._staged()
        with self.assertRaises(ApprovalRequiredError):
            self.loop.execute(proposal["id"], brief=self.brief)
        self.assertEqual(self.loop.registry.list_activations(), [])
        self.assertFalse(
            (self.tmpdir / "bootstrap_runs.jsonl").exists())

    def test_approve_needs_actor_and_rationale(self):
        proposal = self._staged()
        with self.assertRaises(BootstrapError):
            self.loop.approve(proposal["id"], actor="", rationale="ok")
        with self.assertRaises(BootstrapError):
            self.loop.approve(proposal["id"], actor="Roger",
                              rationale="  ")

    def test_approve_then_execute_activates_and_records(self):
        proposal = self._staged()
        self.loop.approve(proposal["id"], actor="Roger",
                          rationale="research task first")
        outcome = self.loop.execute(proposal["id"], brief=self.brief)
        self.assertEqual(outcome["status"], "ok")
        self.assertEqual(outcome["result"]["status"], "activated")
        self.assertEqual(outcome["result"]["actor"], "Roger")
        activations = self.loop.registry.list_activations()
        self.assertEqual(len(activations), 1)
        self.assertEqual(activations[0]["actor"], "Roger")
        self.assertEqual(activations[0]["asset_id"], "meta-muse")
        # Outcome in bootstrap_runs.jsonl beside the store.
        runs_path = self.tmpdir / "bootstrap_runs.jsonl"
        self.assertTrue(runs_path.exists())
        runs = [json.loads(line) for line in
                runs_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["proposal_id"], proposal["id"])
        self.assertEqual(runs[0]["approval"]["actor"], "Roger")

    def test_approval_of_one_proposal_does_not_approve_another(self):
        result = self.loop.propose(self.brief)
        first, second = result["bootstrap_proposals"]
        self.loop.approve(first["id"], actor="Roger", rationale="go")
        with self.assertRaises(ApprovalRequiredError):
            self.loop.execute(second["id"], brief=self.brief)

    def test_re_execution_is_refused(self):
        proposal = self._staged()
        self.loop.approve(proposal["id"], actor="Roger", rationale="go")
        self.loop.execute(proposal["id"], brief=self.brief)
        with self.assertRaises(BootstrapError):
            self.loop.execute(proposal["id"], brief=self.brief)
        self.assertEqual(len(self.loop.registry.list_activations()), 1)

    def test_execute_refuses_circuit_open_asset_and_records_failure(self):
        proposal = self._staged()
        asset_id = proposal["evidence"]["asset_id"]
        reg = self.loop.registry
        for _ in range(5):
            reg.record_heartbeat(asset_id, ok=False)
        self.assertEqual(
            reg.get_asset(asset_id)["circuit_state"], "open")
        self.loop.approve(proposal["id"], actor="Roger", rationale="go")
        with self.assertRaises(BootstrapError):
            self.loop.execute(proposal["id"], brief=self.brief)
        self.assertEqual(reg.list_activations(), [])
        runs = [json.loads(line) for line in
                (self.tmpdir / "bootstrap_runs.jsonl")
                .read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["status"], "failed")
        self.assertIn("unhealthy", runs[0]["error"])

    # -- seams -------------------------------------------------------
    def test_ledger_gains_no_bootstrap_event(self):
        before = one_store.verify_chain(str(self.store))
        proposal = self._staged()
        self.loop.approve(proposal["id"], actor="Roger", rationale="go")
        self.loop.execute(proposal["id"], brief=self.brief)
        after = one_store.verify_chain(str(self.store))
        self.assertEqual(before["events"], after["events"])
        self.assertEqual(before["head"], after["head"])
        self.assertTrue(after["valid"])

    def test_status_reports_loop_and_registry_counts(self):
        proposal = self._staged()
        self.loop.approve(proposal["id"], actor="Roger", rationale="go")
        self.loop.execute(proposal["id"], brief=self.brief)
        status = self.loop.status()
        self.assertEqual(status["counts"]["executed"], 1)
        self.assertEqual(status["registry"]["activations"], 1)
        self.assertEqual(status["registry"]["proposals"], 2)
        self.assertEqual(status["registry"]["assets"], 4)


if __name__ == "__main__":
    unittest.main()
