"""Tests for hardware/optimizer.py and hardware/research_hook.py."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))))

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from hardware import audit, optimizer  # noqa: E402
from hardware import research_hook  # noqa: E402
from hardware.tests.test_audit import fixture_measurements  # noqa: E402


def fixture_profile(**overrides):
    return audit.build_profile(fixture_measurements(**overrides))


class TestOptimizerSchema(unittest.TestCase):
    def test_proposal_schema_and_status(self):
        result = optimizer.optimize(
            fixture_profile(), "Run the bootstrap review loop daily.")
        self.assertGreaterEqual(len(result["proposals"]), 2)
        for proposal in result["proposals"]:
            self.assertEqual(list(proposal.keys()),
                             optimizer.PROPOSAL_KEYS)
            self.assertEqual(proposal["status"], "proposed")
            self.assertEqual(optimizer.validate_proposal(proposal), [])
            for key in ("proposal_id", "change", "rationale",
                        "expected_benefit", "risk", "rollback"):
                self.assertTrue(proposal[key].strip(), key)

    def test_every_proposal_has_rollback(self):
        result = optimizer.optimize(
            fixture_profile(), "Run the bootstrap review loop daily.")
        for proposal in result["proposals"]:
            self.assertIn("rollback", proposal)
            self.assertTrue(proposal["rollback"].strip())

    def test_ids_are_deterministic(self):
        first = optimizer.optimize(
            fixture_profile(), "Run the bootstrap review loop daily.")
        second = optimizer.optimize(
            fixture_profile(), "Run the bootstrap review loop daily.")
        self.assertEqual(
            [p["proposal_id"] for p in first["proposals"]],
            [p["proposal_id"] for p in second["proposals"]])
        self.assertEqual(len(set(p["proposal_id"]
                                 for p in first["proposals"])),
                         len(first["proposals"]))

    def test_ceiling_proposal_always_present(self):
        result = optimizer.optimize(fixture_profile(), "Anything.")
        changes = [p["change"] for p in result["proposals"]]
        self.assertTrue(any("workers_max=16" in c for c in changes))

    def test_no_research_when_no_question(self):
        result = optimizer.optimize(fixture_profile(), "Anything.")
        self.assertIsNone(result["research"])
        self.assertTrue(all(p["research"] is None
                            for p in result["proposals"]))
        self.assertIn("No research question", result["research_note"])

    def test_rejects_invalid_profile(self):
        profile = fixture_profile()
        profile["workers_max"] = "16"
        with self.assertRaises(ValueError):
            optimizer.optimize(profile, "Anything.")

    def test_rejects_empty_task(self):
        with self.assertRaises(ValueError):
            optimizer.optimize(fixture_profile(), "   ")


class TestOptimizerRules(unittest.TestCase):
    def test_disk_low_proposal(self):
        profile = fixture_profile(volumes=[
            {"path": "C:\\", "total_gb": 476.0, "free_gb": 4.0}])
        result = optimizer.optimize(profile, "Run workers.")
        self.assertTrue(any("Free disk space" in p["change"]
                            for p in result["proposals"]))

    def test_disk_ok_no_disk_proposal(self):
        result = optimizer.optimize(fixture_profile(), "Run workers.")
        self.assertFalse(any("Free disk space" in p["change"]
                             for p in result["proposals"]))

    def test_memory_low_proposal(self):
        profile = fixture_profile(memory_gb=4.0)
        result = optimizer.optimize(profile, "Run workers.")
        self.assertTrue(any("fewer workers" in p["change"]
                            for p in result["proposals"]))

    def test_cpu_low_proposal(self):
        profile = fixture_profile(cpu_cores=2)
        result = optimizer.optimize(profile, "Run workers.")
        self.assertTrue(any("Serialize worker ticks" in p["change"]
                            for p in result["proposals"]))

    def test_windows_schedule_proposal(self):
        result = optimizer.optimize(fixture_profile(), "Run workers.")
        self.assertTrue(any("Task Scheduler" in p["change"]
                            for p in result["proposals"]))

    def test_android_schedule_proposal(self):
        profile = fixture_profile(os="Linux-6.1.0-android")
        result = optimizer.optimize(profile, "Run workers.")
        self.assertTrue(any("Termux" in p["change"]
                            for p in result["proposals"]))

    def test_ollama_task_gets_deferral_proposal(self):
        result = optimizer.optimize(
            fixture_profile(), "Run an Ollama model worker for triage.")
        self.assertTrue(any("Defer any local-model" in p["change"]
                            for p in result["proposals"]))

    def test_non_model_task_gets_no_ollama_proposal(self):
        result = optimizer.optimize(
            fixture_profile(), "Run the bootstrap review loop.")
        self.assertFalse(any("local-model" in p["change"]
                             for p in result["proposals"]))

    def test_validate_proposal_rejects_non_proposed_status(self):
        result = optimizer.optimize(fixture_profile(), "Run workers.")
        proposal = dict(result["proposals"][0])
        proposal["status"] = "approved"
        errors = optimizer.validate_proposal(proposal)
        self.assertTrue(any("status must be 'proposed'" in e
                            for e in errors))


class TestOptimizerScriptForm(unittest.TestCase):
    """The runbook invokes the optimizer as a script
    (``python3 hardware/optimizer.py ...``) from the repo root, not
    just as ``python3 -m hardware.optimizer``. Both forms must work
    and produce the same proposals. Regression tests for CK-2E
    defect 1: the old sys.path guard (``if _HERE not in sys.path``)
    could never fire in script mode, so the script form died with
    ``ModuleNotFoundError: No module named 'hardware'``."""

    def _write_profile(self, tmp):
        profile = fixture_profile()
        path = os.path.join(tmp, "hardware_profile.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(profile, fh)
        return path

    def _run_optimizer(self, tmp, argv, out_name):
        out = os.path.join(tmp, out_name)
        cmd = [sys.executable] + argv + ["--out", out]
        proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True,
                              text=True, timeout=60)
        return proc, out

    def test_script_form_runs_from_repo_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile_path = self._write_profile(tmp)
            proc, out = self._run_optimizer(
                tmp, ["hardware/optimizer.py", "--profile", profile_path,
                      "--task", "Run the bootstrap review loop daily."],
                "proposals.json")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(os.path.isfile(out))
            with open(out, "r", encoding="utf-8") as fh:
                result = json.load(fh)
            self.assertGreaterEqual(len(result["proposals"]), 2)
            for proposal in result["proposals"]:
                self.assertEqual(proposal["status"], "proposed")
                self.assertEqual(
                    optimizer.validate_proposal(proposal), [])

    def test_script_form_matches_module_form(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile_path = self._write_profile(tmp)
            task = "Run the bootstrap review loop daily."
            proc_script, out_script = self._run_optimizer(
                tmp, ["hardware/optimizer.py", "--profile", profile_path,
                      "--task", task], "proposals-script.json")
            proc_module, out_module = self._run_optimizer(
                tmp, ["-m", "hardware.optimizer", "--profile",
                      profile_path, "--task", task],
                "proposals-module.json")
            self.assertEqual(proc_script.returncode, 0, proc_script.stderr)
            self.assertEqual(proc_module.returncode, 0, proc_module.stderr)
            with open(out_script, "r", encoding="utf-8") as fh:
                script_result = json.load(fh)
            with open(out_module, "r", encoding="utf-8") as fh:
                module_result = json.load(fh)
            self.assertEqual(script_result, module_result)
            self.assertEqual(
                [p["proposal_id"] for p in script_result["proposals"]],
                [p["proposal_id"] for p in module_result["proposals"]])


class TestResearchHook(unittest.TestCase):
    def test_staged_run_with_real_rre(self):
        # The real rre/ module is in this repo: the hook must stage a
        # plan + empty checklist, and record zero findings (nothing
        # researched yet, nothing faked).
        with tempfile.TemporaryDirectory() as tmp:
            record = research_hook.trigger_research(
                "How to reduce worker memory on a 16 GB host?",
                tmp)
            self.assertEqual(record["mode"], "staged")
            self.assertEqual(record["rre_version"], "2.0")
            self.assertEqual(record["findings_recorded"], 0)
            self.assertTrue(os.path.isfile(record["state_file"]))
            with open(record["state_file"], "r",
                     encoding="utf-8") as fh:
                state = json.load(fh)
            self.assertIn("plan", state)
            self.assertEqual(
                state["plan"]["topic"],
                "How to reduce worker memory on a 16 GB host?")
            self.assertEqual(state.get("findings", []), [])
            self.assertIn("no findings", record["note"].lower())

    def test_staged_request_when_rre_unavailable(self):
        # Point the hook at a directory with no rre/: it must record
        # a staged request (file + CLI command), not fake a result.
        with tempfile.TemporaryDirectory() as tmp:
            empty_root = os.path.join(tmp, "no-rre-here")
            os.makedirs(empty_root)
            record = research_hook.trigger_research(
                "How to reduce worker memory?", tmp,
                repo_root=empty_root)
            self.assertEqual(record["mode"], "staged_request")
            self.assertTrue(os.path.isfile(record["request_file"]))
            self.assertIn("python3 -m rre plan",
                          record["cli_command"])
            self.assertIn("How to reduce worker memory?",
                          record["cli_command"])
            with open(record["request_file"], "r",
                     encoding="utf-8") as fh:
                back = json.load(fh)
            self.assertEqual(back["mode"], "staged_request")

    def test_rejects_empty_question(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                research_hook.trigger_research("   ", tmp)

    def test_optimizer_attaches_research_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = optimizer.optimize(
                fixture_profile(), "Run workers.",
                research_question="How to schedule workers on Windows?",
                state_dir=tmp)
            self.assertIsNotNone(result["research"])
            self.assertEqual(result["research"]["mode"], "staged")
            for proposal in result["proposals"]:
                self.assertEqual(proposal["research"],
                                 result["research"])
                self.assertIn("mode", proposal["research"])


if __name__ == "__main__":
    unittest.main()
