"""Tests: T1 sandbox contract (review/sandbox.py).

Covers the Q7 T1 contract: fresh scratch dir with inputs only,
scrubbed environment, timeout, output cap, JSONL run log.
"""

import hashlib
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from review.sandbox import T1Sandbox, SandboxError  # noqa: E402

PY = sys.executable


class TestSandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sb = T1Sandbox(os.path.join(self.tmp.name, "sandboxes"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_passing_run_records_log_and_output(self):
        record = self.sb.run("review_verify", [PY, "-c", "print('ok')"],
                             agent_id="rev-a", case_id="hwc-1")
        self.assertEqual(record["result"], "pass")
        self.assertEqual(record["exit_code"], 0)
        self.assertFalse(record["timeout"])
        self.assertFalse(record["output_cap_exceeded"])
        self.assertEqual(record["sandbox_tier"], "T1")
        with open(record["output_path"], "rb") as fh:
            self.assertEqual(fh.read(), b"ok\n")
        self.assertEqual(record["output_sha256"],
                         hashlib.sha256(b"ok\n").hexdigest())
        log = self.sb.read_log()
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0]["run_id"], record["run_id"])
        self.assertEqual(log[0]["kind"], "review_verify")

    def test_failing_run_is_fail_not_pass(self):
        record = self.sb.run("review_verify",
                             [PY, "-c", "import sys; sys.exit(3)"])
        self.assertEqual(record["result"], "fail")
        self.assertEqual(record["exit_code"], 3)

    def test_timeout_kills_and_records(self):
        record = self.sb.run("review_verify",
                             [PY, "-c", "import time; time.sleep(30)"],
                             timeout_s=1)
        self.assertEqual(record["result"], "failed/timeout")
        self.assertTrue(record["timeout"])

    def test_output_cap_kills_and_records(self):
        record = self.sb.run(
            "review_verify",
            [PY, "-c", "import sys; sys.stdout.write('x' * 300000)"],
            output_cap=65536)
        self.assertEqual(record["result"], "failed/output_cap")
        self.assertTrue(record["output_cap_exceeded"])
        self.assertLessEqual(record["output_bytes"], 65536)

    def test_scratch_contains_only_inputs(self):
        src = os.path.join(self.tmp.name, "input.txt")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write("proposal payload\n")
        record = self.sb.run(
            "review_verify",
            [PY, "-c",
             "import os, sys; print(sorted(os.listdir('../in')));"
             " print(open('../in/input.txt').read().strip())"],
            inputs={"input.txt": src})
        self.assertEqual(record["result"], "pass")
        with open(record["output_path"], "rb") as fh:
            out = fh.read().decode()
        self.assertIn("['input.txt']", out)
        self.assertIn("proposal payload", out)
        self.assertEqual(record["input_hashes"]["input.txt"],
                         hashlib.sha256(b"proposal payload\n").hexdigest())
        # The scratch dir holds only in/work/out/tmp.
        scratch = record["scratch_dir"]
        self.assertEqual(sorted(os.listdir(scratch)),
                         ["in", "out", "tmp", "work"])

    def test_scrubbed_env_hides_credentials(self):
        os.environ["REVIEW_TEST_SECRET"] = "must-not-leak"
        os.environ["REVIEW_TEST_TOKEN"] = "must-not-leak-either"
        try:
            record = self.sb.run(
                "review_verify",
                [PY, "-c",
                 "import os; print('REVIEW_TEST_SECRET' in os.environ);"
                 " print('REVIEW_TEST_TOKEN' in os.environ);"
                 " print('HOME' in os.environ)"])
        finally:
            del os.environ["REVIEW_TEST_SECRET"]
            del os.environ["REVIEW_TEST_TOKEN"]
        self.assertEqual(record["result"], "pass")
        with open(record["output_path"], "rb") as fh:
            self.assertEqual(fh.read(), b"False\nFalse\nFalse\n")

    def test_working_directory_is_scratch(self):
        record = self.sb.run(
            "review_verify",
            [PY, "-c", "import os; print(os.getcwd())"])
        with open(record["output_path"], "rb") as fh:
            cwd = fh.read().decode().strip()
        self.assertTrue(cwd.endswith(os.path.join("scratch", "work")), cwd)
        self.assertTrue(cwd.startswith(record["scratch_dir"]))

    def test_missing_input_refused(self):
        with self.assertRaises(SandboxError):
            self.sb.run("review_verify", [PY, "-c", "print(1)"],
                        inputs={"nope.txt": "/does/not/exist.txt"})

    def test_bad_command_refused(self):
        with self.assertRaises(SandboxError):
            self.sb.run("review_verify", [])
        with self.assertRaises(SandboxError):
            self.sb.run("review_verify", "not-a-list")

    def test_unstartable_command_recorded_not_raised(self):
        record = self.sb.run("review_verify",
                             ["/definitely/not/a/real/binary"])
        self.assertEqual(record["result"], "failed/error")
        self.assertIsNotNone(record["error"])
        self.assertEqual(len(self.sb.read_log()), 1)

    def test_run_log_appends_and_is_jsonl(self):
        self.sb.run("producer_test", [PY, "-c", "print(1)"])
        self.sb.run("review_verify", [PY, "-c", "print(2)"])
        lines = open(self.sb.log_path, "r",
                     encoding="utf-8").read().strip().split("\n")
        self.assertEqual(len(lines), 2)
        kinds = [json.loads(line)["kind"] for line in lines]
        self.assertEqual(kinds, ["producer_test", "review_verify"])

    def test_fresh_mirror_db_input_is_copied_in(self):
        db = os.path.join(self.tmp.name, "mirror.db")
        with open(db, "wb") as fh:
            fh.write(b"SQLite format 3\x00fake-mirror")
        record = self.sb.run(
            "continuity_dryrun",
            [PY, "-c", "print(open('../in/mirror.db','rb').read()[:15])"],
            inputs={"mirror.db": db})
        self.assertEqual(record["result"], "pass")
        with open(record["output_path"], "rb") as fh:
            self.assertIn(b"SQLite format 3", fh.read())


if __name__ == "__main__":
    unittest.main()
