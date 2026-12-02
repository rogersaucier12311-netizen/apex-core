#!/usr/bin/env python3
"""Run the whole shed-bridge host test suite.

Usage (from shed-bridge/)::

    python3 tests/run_tests.py          # quiet summary
    python3 tests/run_tests.py -v       # verbose
    python3 -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent

if __name__ == "__main__":
    verbosity = 2 if "-v" in sys.argv else 1
    loader = unittest.TestLoader()
    suite = loader.discover(str(HERE), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=verbosity).run(suite)
    print("tests run: %d, failures: %d, errors: %d" % (
        result.testsRun, len(result.failures), len(result.errors)))
    sys.exit(0 if result.wasSuccessful() else 1)
