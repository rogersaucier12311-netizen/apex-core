#!/usr/bin/env python3
"""The extractor's format set and intake's allow-list must agree.

They drifted: `TEXT_EXTENSIONS` omitted pdf/docx/odt while
`extract_text()` branched to all three, and safe-run's
`ALLOWED_EXTENSIONS` included them. Two lists, one truth, no test
(audit finding 3.1). These tests fail if they separate again.

Also pins the `skipped` vs `failed` split: a format this build does not
decode is a known gap, not corruption (audit finding 3.2).
"""

import sys
import tempfile
import unittest
from pathlib import Path

EXTRACTOR_DIR = Path(__file__).resolve().parent.parent
ROOT = EXTRACTOR_DIR.parent
# Repo root, so `extractor` resolves to the PACKAGE. Binding the bare
# module (as an earlier draft did by adding extractor/ to sys.path)
# puts a module named `extractor` in sys.modules and breaks every other
# test file that imports `extractor.extractor`.
sys.path.insert(0, str(ROOT))

from extractor import extractor as extractor  # noqa: E402,F401

DETECTOR = (ROOT / "safe-run" / "engines" / "intake"
            / "source_change_detector.py")


class ExtensionSetTests(unittest.TestCase):
    def test_binary_formats_are_extractable(self):
        self.assertLessEqual(extractor.BINARY_EXTENSIONS,
                             extractor.EXTRACTABLE_EXTENSIONS)

    def test_every_dispatch_branch_is_declared(self):
        """extract_text() must not handle a suffix nobody declares."""
        declared = extractor.EXTRACTABLE_EXTENSIONS | set(
            extractor.DEFERRED_EXTENSIONS)
        for ext in (".pdf", ".docx", ".odt", ".txt", ".md", ".zst"):
            self.assertIn(ext, declared, ext)

    def test_intake_allow_list_matches_extractor(self):
        """Parse the allow-list rather than importing the module.

        source_change_detector.py does work at import time (opens a
        sqlite handle, reads ROOT paths), so import it for one constant
        would couple this test to the whole intake stack.
        """
        import ast

        tree = ast.parse(DETECTOR.read_text())
        intake = None
        for node in tree.body:
            if (isinstance(node, ast.Assign)
                    and any(getattr(t, "id", None) == "ALLOWED_EXTENSIONS"
                            for t in node.targets)
                    and isinstance(node.value, ast.Set)):
                intake = {e.value for e in node.value.elts}
        self.assertIsNotNone(intake, "ALLOWED_EXTENSIONS not found")
        self.assertEqual(
            intake, set(extractor.EXTRACTABLE_EXTENSIONS),
            "safe-run intake and extractor disagree; update both or "
            "neither")

    def test_deferred_formats_are_not_claimed_as_extractable(self):
        for ext in extractor.DEFERRED_EXTENSIONS:
            self.assertNotIn(ext, extractor.EXTRACTABLE_EXTENSIONS)


class DeferredFileTests(unittest.TestCase):
    def test_zst_is_skipped_not_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bible.pdf.zst"
            path.write_bytes(b"\x28\xb5\x2f\xfd" + b"\x00" * 32)
            atoms, status, detail = extractor.extract_file(
                path, "run_test", set())
        self.assertEqual(atoms, [])
        self.assertEqual(status, "skipped")
        self.assertTrue(detail["reason"].startswith("deferred_extension:"))
        self.assertTrue(detail["unsupported"])

    def test_totally_unknown_suffix_is_still_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "thing.weird"
            path.write_bytes(b"content")
            atoms, status, detail = extractor.extract_file(
                path, "run_test", set())
        self.assertEqual(status, "failed")
        self.assertIn("unsupported_extension", detail["reason"])

    def test_run_report_has_a_skipped_counter(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            (tmpdir / "note.txt").write_text("a normal text file " * 20)
            (tmpdir / "bible.zst").write_bytes(b"\x28\xb5\x2f\xfd" + b"\x00" * 8)
            report = extractor.run_extraction(
                [tmpdir], tmpdir / "atoms.jsonl",
                tmpdir / "state.json",
                quarantine_path=tmpdir / "q.jsonl")
        self.assertEqual(report["files_skipped"], 1)
        self.assertEqual(report["files_failed"], 0)
        self.assertEqual(report["files_ok"], 1)


if __name__ == "__main__":
    unittest.main()
