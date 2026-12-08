"""Tests for the T1 sandbox (WF2-05, Batch 2).

Stdlib only. Run from the repo root
(``~/workspace/github-apex-core``)::

    python3 -m unittest discover -s workspaces/tests -v

Every test uses a fresh temporary workspace directory. No test
sleeps longer than ~2 s (the timeout test uses a 1 s timeout).
"""

import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APEX_DIR = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, APEX_DIR)

from workspaces import sandbox  # noqa: E402

PY = sys.executable


def _ws(test_case):
    tmp = tempfile.TemporaryDirectory()
    test_case.addCleanup(tmp.cleanup)
    ws = os.path.join(tmp.name, "ws")
    os.makedirs(ws)
    return ws


class TestSandboxHappyPath(unittest.TestCase):
    def test_run_passes_and_log_line_written(self):
        ws = _ws(self)
        record = sandbox.run_sandbox(
            ws, [PY, "-c", "print('hello sandbox')"],
            run_kind="producer_test", agent_id="wf2-01",
            inputs={"hello.txt": "hello\n"})
        self.assertEqual(record["result"], "passed")
        self.assertEqual(record["exit_code"], 0)
        self.assertFalse(record["timed_out"])
        self.assertFalse(record["output_capped"])
        self.assertEqual(record["run_kind"], "producer_test")
        self.assertEqual(record["agent_id"], "wf2-01")
        # One JSONL line in the append-only run log.
        runs = sandbox.list_runs(ws)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0], record)
        self.assertEqual(sandbox.get_run(ws, record["run_id"]), record)
        # Captured output stored beside the log, hash-recorded.
        out_path = os.path.join(ws, "sandbox", record["output_path"])
        self.assertTrue(os.path.isfile(out_path))
        with open(out_path, "rb") as fh:
            self.assertEqual(fh.read(), b"hello sandbox\n")
        digest = hashlib.sha256(b"hello sandbox\n").hexdigest()
        self.assertEqual(record["output_sha256"], digest)
        # Input hashes recorded.
        self.assertEqual(record["input_hashes"], {
            "hello.txt": hashlib.sha256(b"hello\n").hexdigest()})

    def test_scratch_contains_only_inputs(self):
        ws = _ws(self)
        secret = os.path.join(ws, "not-an-input.txt")
        with open(secret, "w") as fh:
            fh.write("do not copy me")
        record = sandbox.run_sandbox(
            ws, [PY, "-c",
                 "import os; print(sorted(os.listdir('.')))"],
            inputs={"a.txt": "a"})
        scratch = os.path.join(ws, "sandbox", "runs", record["run_id"])
        self.assertFalse(os.path.exists(
            os.path.join(scratch, "not-an-input.txt")))
        self.assertFalse(os.path.exists(
            os.path.join(scratch, "inputs", "not-an-input.txt")))
        self.assertTrue(os.path.isfile(
            os.path.join(scratch, "inputs", "a.txt")))
        self.assertTrue(os.path.isdir(os.path.join(scratch, "out")))
        # The run's own listing shows only inputs/, mirror.db, out/.
        with open(os.path.join(ws, "sandbox",
                               record["output_path"]), "rb") as fh:
            listed = fh.read().decode()
        self.assertIn("inputs", listed)
        self.assertIn("mirror.db", listed)
        self.assertIn("out", listed)
        self.assertNotIn("not-an-input", listed)

    def test_fresh_mirror_db_is_real_sqlite(self):
        ws = _ws(self)
        record = sandbox.run_sandbox(
            ws, [PY, "-c", "import sqlite3; "
                 "c=sqlite3.connect('mirror.db'); "
                 "print(c.execute('select count(*) from sandbox_meta')"
                 ".fetchone()[0])"])
        self.assertEqual(record["result"], "passed")
        self.assertEqual(record["mirror"], "empty")
        scratch = os.path.join(ws, "sandbox", "runs", record["run_id"])
        conn = sqlite3.connect(os.path.join(scratch, "mirror.db"))
        try:
            self.assertEqual(
                conn.execute("SELECT value FROM sandbox_meta "
                             "WHERE key='created_by'").fetchone()[0],
                "workspaces.sandbox T1")
        finally:
            conn.close()

    def test_seeded_mirror_db_copied(self):
        ws = _ws(self)
        seed = os.path.join(ws, "seed.db")
        conn = sqlite3.connect(seed)
        conn.execute("CREATE TABLE t (x TEXT)")
        conn.execute("INSERT INTO t VALUES ('seeded')")
        conn.commit()
        conn.close()
        record = sandbox.run_sandbox(
            ws, [PY, "-c", "import sqlite3; "
                 "print(sqlite3.connect('mirror.db')"
                 ".execute('select x from t').fetchone()[0])"],
            seed_db=seed)
        self.assertEqual(record["result"], "passed")
        self.assertEqual(record["mirror"], "seeded")
        with open(os.path.join(ws, "sandbox",
                               record["output_path"]), "rb") as fh:
            self.assertEqual(fh.read(), b"seeded\n")

    def test_failing_command_records_failed(self):
        ws = _ws(self)
        record = sandbox.run_sandbox(
            ws, [PY, "-c", "import sys; sys.exit(3)"])
        self.assertEqual(record["result"], "failed")
        self.assertEqual(record["exit_code"], 3)
        self.assertFalse(record["timed_out"])

    def test_run_kinds_accepted(self):
        ws = _ws(self)
        for kind in ("producer_test", "review_verify",
                     "continuity_dryrun"):
            record = sandbox.run_sandbox(ws, [PY, "-c", "pass"],
                                         run_kind=kind)
            self.assertEqual(record["result"], "passed")
        self.assertEqual(len(sandbox.list_runs(ws)), 3)

    def test_unknown_run_kind_refused(self):
        ws = _ws(self)
        with self.assertRaises(ValueError):
            sandbox.run_sandbox(ws, [PY, "-c", "pass"], run_kind="nope")
        self.assertEqual(sandbox.list_runs(ws), [])


class TestSandboxIsolation(unittest.TestCase):
    def test_scrubbed_env_has_no_credentials(self):
        ws = _ws(self)
        os.environ["TEST_SANDBOX_SECRET_TOKEN"] = "leak-me"
        os.environ["TEST_SANDBOX_API_KEY"] = "leak-me-too"
        self.addCleanup(os.environ.pop, "TEST_SANDBOX_SECRET_TOKEN")
        self.addCleanup(os.environ.pop, "TEST_SANDBOX_API_KEY")
        record = sandbox.run_sandbox(
            ws, [PY, "-c",
                 "import os; print('TOKEN' in str(os.environ)); "
                 "print(os.environ.get('TEST_SANDBOX_SECRET_TOKEN')); "
                 "print(os.environ.get('TEST_SANDBOX_API_KEY')); "
                 "print(os.environ.get('PYTHONPATH'))"])
        with open(os.path.join(ws, "sandbox",
                               record["output_path"]), "rb") as fh:
            lines = fh.read().decode().splitlines()
        self.assertEqual(lines, ["False", "None", "None", "None"])
        # TEMP/TMP/HOME point inside the scratch dir.
        record2 = sandbox.run_sandbox(
            ws, [PY, "-c",
                 "import os; print(os.environ['TEMP']); "
                 "print(os.environ['HOME'])"])
        scratch = os.path.join(ws, "sandbox", "runs",
                               record2["run_id"])
        with open(os.path.join(ws, "sandbox",
                               record2["output_path"]), "rb") as fh:
            lines = fh.read().decode().splitlines()
        self.assertEqual(lines, [scratch, scratch])

    def test_network_refused(self):
        ws = _ws(self)
        with self.assertRaises(ValueError):
            sandbox.run_sandbox(ws, [PY, "-c", "pass"],
                                allow_network=True)
        self.assertEqual(sandbox.list_runs(ws), [])

    def test_timeout_kills_and_records(self):
        ws = _ws(self)
        record = sandbox.run_sandbox(
            ws, [PY, "-c", "import time; time.sleep(30)"],
            timeout=1)
        self.assertEqual(record["result"], "failed/timeout")
        self.assertTrue(record["timed_out"])
        self.assertIsNone(record["exit_code"])
        self.assertEqual(len(sandbox.list_runs(ws)), 1)

    def test_output_cap_kills_and_records(self):
        ws = _ws(self)
        record = sandbox.run_sandbox(
            ws, [PY, "-c", "import sys; sys.stdout.write('x' * 1200000)"])
        self.assertEqual(record["result"], "failed/output_cap")
        self.assertTrue(record["output_capped"])
        out_path = os.path.join(ws, "sandbox", record["output_path"])
        self.assertEqual(os.path.getsize(out_path),
                         sandbox.OUTPUT_CAP_BYTES)

    def test_missing_input_refused_as_setup_failure(self):
        ws = _ws(self)
        record = sandbox.run_sandbox(
            ws, [PY, "-c", "pass"],
            inputs=["/definitely/not/a/real/path.txt"])
        self.assertEqual(record["result"], "failed/setup")
        self.assertEqual(len(sandbox.list_runs(ws)), 1)


class TestSandboxScratchLifecycle(unittest.TestCase):
    def test_discard_scratch_removes_dir_only(self):
        ws = _ws(self)
        record = sandbox.run_sandbox(ws, [PY, "-c", "pass"])
        scratch = os.path.join(ws, "sandbox", "runs", record["run_id"])
        self.assertTrue(os.path.isdir(scratch))
        self.assertTrue(sandbox.discard_scratch(ws, record["run_id"]))
        self.assertFalse(os.path.exists(scratch))
        # The run record and captured output survive the discard.
        self.assertEqual(len(sandbox.list_runs(ws)), 1)
        self.assertTrue(os.path.isfile(
            os.path.join(ws, "sandbox", record["output_path"])))
        self.assertFalse(sandbox.discard_scratch(ws, record["run_id"]))

    def test_init_sandbox_idempotent(self):
        ws = _ws(self)
        first = sandbox.init_sandbox(ws)
        second = sandbox.init_sandbox(ws)
        self.assertEqual(first, second)
        self.assertEqual(len(sandbox.list_runs(ws)), 0)


if __name__ == "__main__":
    unittest.main()
