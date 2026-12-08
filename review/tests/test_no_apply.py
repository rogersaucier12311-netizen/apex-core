"""Tests: there is deliberately NO apply path in this package.

An ``approved`` hardware-change proposal is a reviewed proposal
awaiting a later, owner-approved application step that does not
exist in this batch. This test asserts that structurally, so the
no-apply decision cannot silently regress: no ``apply`` callable
exists in any review module, and no ``def apply...`` appears in any
source file under review/ outside tests/.

The word "apply" may still appear in prose (docstrings, design
note, error messages naming the unreachable status) — prose is
not a path. What is asserted is code: callables and definitions.
"""

import ast
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

import review  # noqa: E402
import review.approval  # noqa: E402
import review.checks  # noqa: E402
import review.clearance  # noqa: E402
import review.proposal  # noqa: E402
import review.sandbox  # noqa: E402
import review.triple_check  # noqa: E402
import review.workspace  # noqa: E402

MODULES = (review, review.approval, review.checks, review.clearance,
           review.proposal, review.sandbox, review.triple_check,
           review.workspace)

REVIEW_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _walk_names(module):
    """All public attribute names defined on a module (recursive
    into classes)."""
    names = set()
    for name in dir(module):
        names.add(name)
        obj = getattr(module, name, None)
        if isinstance(obj, type):
            names.update(dir(obj))
    return names


class TestNoApplyPath(unittest.TestCase):
    def test_no_apply_attribute_on_any_module(self):
        for module in MODULES:
            names = _walk_names(module)
            bad = [n for n in names if n == "apply"
                   or n.startswith("apply_") or n.endswith("_apply")]
            self.assertEqual(bad, [], module.__name__)

    def test_no_apply_function_defined_in_source(self):
        """No ``def apply...`` in any .py under review/ except tests/."""
        offenders = []
        for root, dirs, files in os.walk(REVIEW_DIR):
            if "tests" in root.split(os.sep):
                continue
            dirs[:] = [d for d in dirs if d != "tests"
                       and d != "__pycache__"]
            for filename in files:
                if not filename.endswith(".py"):
                    continue
                path = os.path.join(root, filename)
                with open(path, "r", encoding="utf-8") as fh:
                    tree = ast.parse(fh.read(), filename=path)
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef,
                                         ast.AsyncFunctionDef)):
                        if node.name == "apply" \
                                or node.name.startswith("apply_"):
                            offenders.append("%s:%s" % (path, node.name))
        self.assertEqual(offenders, [])

    def test_no_executor_named_apply(self):
        """The triple-check orchestrator exposes no executor that
        could be mistaken for an apply step."""
        flow_attrs = [n for n in dir(review.triple_check.TripleCheck)
                      if not n.startswith("_")]
        self.assertNotIn("apply", flow_attrs)
        self.assertNotIn("execute", flow_attrs)

    def test_approved_status_is_terminal(self):
        """Approved proposals have no outgoing transition — including
        no path toward the applied status."""
        from review.proposal import ALLOWED_TRANSITIONS
        self.assertEqual(ALLOWED_TRANSITIONS["approved"], set())
        self.assertEqual(
            ALLOWED_TRANSITIONS["applied-never-in-this-batch"], set())


if __name__ == "__main__":
    unittest.main()
