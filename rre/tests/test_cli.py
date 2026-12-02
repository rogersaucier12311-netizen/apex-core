#!/usr/bin/env python3
"""CLI smoke tests for rre.

Runs the real CLI as a subprocess (``python3 -m rre``) in a temp dir,
so these tests prove the installed layout works end to end, not just
the imported functions. Stdlib only. Run from the rre/ directory::

    python3 -m unittest discover -s tests -v
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PARENT = HERE.parent.parent  # github-apex-core/


def run_cli(args, cwd):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PARENT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "rre"] + args,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )


class TestCliSmoke(unittest.TestCase):
    def test_full_run_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            cwd = Path(td)
            r = run_cli(["plan", "--topic", "Graph of Thoughts", "--vectors", "V1-V2",
                         "--files", "01-02"], cwd)
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            self.assertIn("plan written:", r.stdout)
            state = cwd / "rre-state-graph-of-thoughts.json"
            self.assertTrue(state.exists())

            r = run_cli(["check", "--state", str(state), "add-finding",
                         "--phase", "1", "--vector", "V1",
                         "--text", "Methodology fixed.", "--confidence", "high"], cwd)
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            self.assertIn("finding recorded", r.stdout)

            r = run_cli(["check", "--state", str(state), "complete", "--phase", "1"], cwd)
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            self.assertIn("phase 1 (Research methodology) complete", r.stdout)

            r = run_cli(["report", "--state", str(state)], cwd)
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            report = cwd / "rre-report-graph-of-thoughts.md"
            self.assertTrue(report.exists())
            self.assertIn("Methodology fixed.", report.read_text(encoding="utf-8"))

            r = run_cli(["status", "--state", str(state)], cwd)
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            self.assertIn("phases: 1/8 complete", r.stdout)

            data = json.loads(state.read_text(encoding="utf-8"))
            self.assertEqual(data["phases"]["1"]["status"], "complete")

    def test_empty_phase_completion_rejected_at_cli(self):
        with tempfile.TemporaryDirectory() as td:
            cwd = Path(td)
            run_cli(["plan", "--topic", "X"], cwd)
            state = cwd / "rre-state-x.json"
            r = run_cli(["check", "--state", str(state), "complete", "--phase", "3"], cwd)
            self.assertEqual(r.returncode, 1)
            self.assertIn("rejected:", r.stderr)
            self.assertIn("no findings recorded", r.stderr)

    def test_bad_vector_rejected_at_cli(self):
        with tempfile.TemporaryDirectory() as td:
            cwd = Path(td)
            run_cli(["plan", "--topic", "X"], cwd)
            state = cwd / "rre-state-x.json"
            r = run_cli(["check", "--state", str(state), "add-finding",
                         "--phase", "1", "--vector", "V99", "--text", "x"], cwd)
            self.assertEqual(r.returncode, 1)
            self.assertIn("Unknown vector", r.stderr)

    def test_missing_state_file(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_cli(["status", "--state", "nope.json"], Path(td))
            self.assertEqual(r.returncode, 1)
            self.assertIn("not found", r.stderr)

    def test_plan_requires_topic(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_cli(["plan"], Path(td))
            self.assertEqual(r.returncode, 2)  # argparse usage error

    def test_phase_six_gate_at_cli(self):
        with tempfile.TemporaryDirectory() as td:
            cwd = Path(td)
            run_cli(["plan", "--topic", "X"], cwd)
            state = cwd / "rre-state-x.json"
            run_cli(["check", "--state", str(state), "add-finding",
                     "--phase", "6", "--vector", "V1", "--text", "re-run"], cwd)
            r = run_cli(["check", "--state", str(state), "complete", "--phase", "6"], cwd)
            self.assertEqual(r.returncode, 1)
            self.assertIn("phase 1 must be complete", r.stderr)


if __name__ == "__main__":
    unittest.main()
