#!/usr/bin/env python3
"""The manifest must match the tree it claims to describe.

Before this test, SHA256SUMS.json drifted silently: README.md was
recorded as df2ff456… while the committed file hashed 91a4985b…, and a
__pycache__/*.pyc was listed as a deliverable. No code ever read the
manifest (audit finding 3.4).

If this fails because you changed a file on purpose, regenerate::

    cd handoff-core && python3 tools/verify_manifest.py --write
"""

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "tools"))

import verify_manifest  # noqa: E402


class ManifestTests(unittest.TestCase):
    def test_manifest_matches_tree(self):
        problems = verify_manifest.main(["--quiet"])
        self.assertEqual(problems, 0,
                         "SHA256SUMS.json is out of date; regenerate with "
                         "python3 tools/verify_manifest.py --write")

    def test_manifest_has_no_bytecode(self):
        data = json.loads((ROOT / "SHA256SUMS.json").read_text())
        offenders = [k for k in data if k.endswith((".pyc", ".pyo"))
                     or "__pycache__" in k]
        self.assertEqual(offenders, [],
                         "byte-compiled files are not deliverables")

    def test_every_agios_module_is_listed(self):
        data = json.loads((ROOT / "SHA256SUMS.json").read_text())
        modules = {p.name for p in (ROOT / "agios").glob("*.py")}
        missing = sorted(m for m in modules
                         if "agios/%s" % m not in data)
        self.assertEqual(missing, [], "modules missing from manifest")

    def test_verifier_detects_a_tampered_file(self):
        """The check must fail when a hash is wrong, not just pass."""
        data = json.loads((ROOT / "SHA256SUMS.json").read_text())
        data["agios/xovei.py"] = "0" * 64
        problems = verify_manifest.check(data)
        self.assertTrue(any("agios/xovei.py" in p for p in problems))

    def test_verifier_detects_an_extra_file(self):
        data = json.loads((ROOT / "SHA256SUMS.json").read_text())
        data.pop("agios/xovei.py")
        problems = verify_manifest.check(data)
        self.assertTrue(any("UNLISTED" in p and "xovei.py" in p
                            for p in problems))


if __name__ == "__main__":
    unittest.main()
