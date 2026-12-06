#!/usr/bin/env python3
"""Verify handoff-core/SHA256SUMS.json against the working tree.

The manifest existed and drifted: README.md was recorded as df2ff456…,
the committed file hashed 91a4985b…, and a __pycache__/*.pyc was listed
as a deliverable. Nothing ever checked it, so the drift was invisible
(audit finding 3.4, AUDIT_REPORT_2026-12-06.md).

Usage::

    python3 tools/verify_manifest.py            # check
    python3 tools/verify_manifest.py --write     # regenerate

Exit codes: 0 clean, 1 drift, 2 manifest or file missing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "SHA256SUMS.json"

# Byte-compiled files are not deliverables and change on every run.
EXCLUDE_SUFFIXES = {".pyc", ".pyo"}
EXCLUDE_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".venv"}
# The manifest cannot hash itself.
EXCLUDE_NAMES = {"SHA256SUMS.json"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def iter_files():
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        if path.name in EXCLUDE_NAMES:
            continue
        if path.suffix in EXCLUDE_SUFFIXES:
            continue
        if EXCLUDE_DIRS.intersection(path.relative_to(ROOT).parts):
            continue
        yield path


def build() -> dict:
    return {str(p.relative_to(ROOT)): sha256_file(p) for p in iter_files()}


def check(expected: dict) -> list:
    problems = []
    actual = build()
    for name, want in sorted(expected.items()):
        if name not in actual:
            problems.append("MISSING  %s (listed in manifest, not on disk)"
                            % name)
        elif actual[name] != want:
            problems.append("CHANGED  %s\n         manifest %s\n"
                            "         actual   %s"
                            % (name, want, actual[name]))
    for name in sorted(set(actual) - set(expected)):
        problems.append("UNLISTED %s (on disk, not in manifest)" % name)
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true",
                        help="regenerate the manifest instead of checking")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    if args.write:
        data = build()
        MANIFEST.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n",
                            encoding="utf-8")
        if not args.quiet:
            print("wrote %s (%d files)" % (MANIFEST.name, len(data)))
        return 0

    if not MANIFEST.is_file():
        print("manifest not found: %s" % MANIFEST, file=sys.stderr)
        return 2
    expected = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if not isinstance(expected, dict):
        print("manifest must be a flat {path: sha256} object", file=sys.stderr)
        return 2

    problems = check(expected)
    if problems:
        print("manifest DRIFT (%d):" % len(problems), file=sys.stderr)
        for line in problems:
            print("  " + line, file=sys.stderr)
        print("\nIf the change is intended, run: "
              "python3 tools/verify_manifest.py --write", file=sys.stderr)
        return 1
    if not args.quiet:
        print("manifest OK (%d files)" % len(expected))
    return 0


if __name__ == "__main__":
    sys.exit(main())
