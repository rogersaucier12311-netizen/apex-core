#!/usr/bin/env python3
"""Tests for file-level content-hash dedup (Batch 3 / Batch 7 gate).

Covers:
  * hash_file: known SHA-256 values, empty file, chunked reads on a
    file larger than the chunk size;
  * scan_tree: recursive walk, sorted output, suffix filter, symlink
    and non-regular-file skipping, unreadable files recorded not fatal;
  * group_duplicates: groups, keep/duplicates split, deterministic
    ordering, same-size-different-content never grouped;
  * dedup_report: counts and byte figures, unique_paths is exactly
    the extract set (representatives + singletons);
  * CLI: summary output, --json round-trip, exit codes, and — the
    safety property — running it changes nothing on disk;
  * determinism: two scans of the same tree produce identical JSON.

Stdlib only. Run from ~/workspace/github-apex-core/dual-db:
    python3 -m unittest discover -s tests -v
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import dedup
from dedup import (
    CHUNK_SIZE,
    dedup_report,
    group_duplicates,
    hash_file,
    main,
    scan_tree,
    write_report,
)

HELLO = b"hello world\n"
HELLO_SHA = hashlib.sha256(HELLO).hexdigest()
EMPTY_SHA = hashlib.sha256(b"").hexdigest()


def _tree(files):
    """Create a temp dir holding {relative path: bytes}; returns the
    TemporaryDirectory (caller keeps it alive)."""
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return tmp


class TestHashFile(unittest.TestCase):
    def test_known_content(self):
        with tempfile.NamedTemporaryFile(delete=False) as fh:
            fh.write(HELLO)
            name = fh.name
        try:
            sha, size = hash_file(name)
            self.assertEqual(sha, HELLO_SHA)
            self.assertEqual(size, len(HELLO))
        finally:
            os.unlink(name)

    def test_empty_file(self):
        with tempfile.NamedTemporaryFile(delete=False) as fh:
            name = fh.name
        try:
            sha, size = hash_file(name)
            self.assertEqual(sha, EMPTY_SHA)
            self.assertEqual(size, 0)
        finally:
            os.unlink(name)

    def test_chunked_read_matches_whole(self):
        # 3 MiB of patterned bytes hashed with a 64 KiB chunk size.
        data = (b"agios-dedup-chunk-test-0123456789" * 100000)[:3 << 20]
        with tempfile.NamedTemporaryFile(delete=False) as fh:
            fh.write(data)
            name = fh.name
        try:
            sha, size = hash_file(name, chunk_size=64 << 10)
            self.assertEqual(sha, hashlib.sha256(data).hexdigest())
            self.assertEqual(size, len(data))
        finally:
            os.unlink(name)

    def test_missing_file_raises(self):
        with self.assertRaises(OSError):
            hash_file("/nonexistent/dedup-test/nope.bin")


class TestScanTree(unittest.TestCase):
    def test_recursive_walk_sorted(self):
        tmp = _tree({
            "b.txt": HELLO,
            "sub/a.txt": b"other",
            "sub/deep/c.txt": HELLO,
        })
        try:
            scanned = scan_tree(tmp.name)
            paths = [f["path"] for f in scanned["files"]]
            self.assertEqual(paths, sorted(paths))
            self.assertEqual(len(paths), 3)
            self.assertEqual(scanned["errors"], [])
            self.assertEqual(scanned["symlinks_skipped"], 0)
        finally:
            tmp.cleanup()

    def test_not_a_directory(self):
        with self.assertRaises(ValueError):
            scan_tree("/nonexistent/dedup-test-root")

    def test_suffix_filter(self):
        tmp = _tree({"a.md": HELLO, "b.txt": HELLO, "c.py": HELLO})
        try:
            scanned = scan_tree(tmp.name, suffixes=[".md", ".txt"])
            names = sorted(Path(f["path"]).name for f in scanned["files"])
            self.assertEqual(names, ["a.md", "b.txt"])
        finally:
            tmp.cleanup()

    def test_suffix_filter_case_insensitive(self):
        tmp = _tree({"a.MD": HELLO, "b.Txt": HELLO})
        try:
            scanned = scan_tree(tmp.name, suffixes=[".md", ".txt"])
            self.assertEqual(len(scanned["files"]), 2)
        finally:
            tmp.cleanup()

    def test_symlink_skipped_not_followed(self):
        tmp = _tree({"real.txt": HELLO})
        try:
            root = Path(tmp.name)
            os.symlink(root / "real.txt", root / "link.txt")
            os.symlink(root, root / "loopdir")
            scanned = scan_tree(tmp.name)
            self.assertEqual(len(scanned["files"]), 1)
            self.assertEqual(scanned["symlinks_skipped"], 2)
            # No infinite loop, and the link target was hashed once.
            self.assertEqual(scanned["files"][0]["sha256"], HELLO_SHA)
        finally:
            tmp.cleanup()

    def test_fifo_skipped(self):
        tmp = _tree({"real.txt": HELLO})
        try:
            os.mkfifo(os.path.join(tmp.name, "pipe"))
            scanned = scan_tree(tmp.name)
            self.assertEqual(len(scanned["files"]), 1)
            self.assertEqual(scanned["non_regular_skipped"], 1)
        finally:
            tmp.cleanup()

    def test_empty_directory(self):
        with tempfile.TemporaryDirectory() as d:
            scanned = scan_tree(d)
            self.assertEqual(scanned["files"], [])
            self.assertEqual(scanned["errors"], [])

    def test_unreadable_file_recorded_not_fatal(self):
        # chmod 0: recorded under errors when running non-root; as root
        # the file stays readable, so accept either outcome — but the
        # scan must complete and the readable file must be present.
        tmp = _tree({"good.txt": HELLO, "bad.txt": b"secret"})
        try:
            bad = os.path.join(tmp.name, "bad.txt")
            os.chmod(bad, 0)
            try:
                scanned = scan_tree(tmp.name)
            finally:
                os.chmod(bad, 0o600)
            good = [f for f in scanned["files"]
                    if f["path"].endswith("good.txt")]
            self.assertEqual(len(good), 1)
            self.assertEqual(
                len(scanned["files"]) + len(scanned["errors"]), 2)
        finally:
            tmp.cleanup()


class TestGroupDuplicates(unittest.TestCase):
    def test_one_group_of_three(self):
        files = [
            {"path": "/x/a.txt", "sha256": HELLO_SHA, "size": len(HELLO)},
            {"path": "/x/b.txt", "sha256": HELLO_SHA, "size": len(HELLO)},
            {"path": "/x/c.txt", "sha256": HELLO_SHA, "size": len(HELLO)},
        ]
        groups = group_duplicates(files)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["sha256"], HELLO_SHA)
        self.assertEqual(groups[0]["paths"],
                         ["/x/a.txt", "/x/b.txt", "/x/c.txt"])
        self.assertEqual(groups[0]["keep"], "/x/a.txt")
        self.assertEqual(groups[0]["duplicates"],
                         ["/x/b.txt", "/x/c.txt"])

    def test_no_groups_when_all_unique(self):
        files = [
            {"path": "/x/a.txt", "sha256": "a" * 64, "size": 3},
            {"path": "/x/b.txt", "sha256": "b" * 64, "size": 3},
        ]
        self.assertEqual(group_duplicates(files), [])

    def test_same_size_different_content_never_grouped(self):
        # The Batch 5 lesson: same-size copies can be non-identical.
        files = [
            {"path": "/x/a.bin", "sha256": "a" * 64, "size": 1024},
            {"path": "/x/b.bin", "sha256": "b" * 64, "size": 1024},
        ]
        self.assertEqual(group_duplicates(files), [])

    def test_empty_files_group_together(self):
        files = [
            {"path": "/x/a.txt", "sha256": EMPTY_SHA, "size": 0},
            {"path": "/x/b.txt", "sha256": EMPTY_SHA, "size": 0},
        ]
        groups = group_duplicates(files)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["size"], 0)

    def test_groups_sorted_by_size_desc_then_hash(self):
        big = hashlib.sha256(b"big").hexdigest()
        small = hashlib.sha256(b"sm").hexdigest()
        files = [
            {"path": "/x/s1", "sha256": small, "size": 2},
            {"path": "/x/s2", "sha256": small, "size": 2},
            {"path": "/x/b1", "sha256": big, "size": 100},
            {"path": "/x/b2", "sha256": big, "size": 100},
        ]
        groups = group_duplicates(files)
        self.assertEqual([g["size"] for g in groups], [100, 2])


class TestDedupReport(unittest.TestCase):
    def test_counts_and_bytes(self):
        tmp = _tree({
            "a.txt": HELLO,          # 12 B, dup x3
            "b.txt": HELLO,
            "c.txt": HELLO,
            "d.txt": b"unique content here",  # 19 B, singleton
            "e.bin": b"",             # 0 B, singleton
        })
        try:
            report = dedup_report(tmp.name)
            self.assertEqual(report["total_files"], 5)
            self.assertEqual(report["total_bytes"],
                             3 * len(HELLO) + 19 + 0)
            self.assertEqual(report["unique_files"], 3)
            self.assertEqual(report["unique_bytes"], len(HELLO) + 19 + 0)
            self.assertEqual(report["duplicate_groups"], 1)
            self.assertEqual(report["duplicate_files"], 2)
            self.assertEqual(report["duplicate_bytes"], 2 * len(HELLO))
        finally:
            tmp.cleanup()

    def test_unique_paths_is_exactly_the_extract_set(self):
        tmp = _tree({
            "a.txt": HELLO,
            "sub/b.txt": HELLO,
            "solo.txt": b"solo",
        })
        try:
            report = dedup_report(tmp.name)
            root = Path(tmp.name)
            self.assertEqual(
                report["unique_paths"],
                [str(root / "a.txt"), str(root / "solo.txt")])
            # Every duplicate path is excluded from the extract set.
            self.assertNotIn(str(root / "sub" / "b.txt"),
                             report["unique_paths"])
        finally:
            tmp.cleanup()

    def test_all_unique_tree(self):
        tmp = _tree({"a.txt": b"one", "b.txt": b"two"})
        try:
            report = dedup_report(tmp.name)
            self.assertEqual(report["duplicate_groups"], 0)
            self.assertEqual(report["duplicate_files"], 0)
            self.assertEqual(report["duplicate_bytes"], 0)
            self.assertEqual(report["unique_files"], 2)
            self.assertEqual(report["unique_bytes"], 6)
        finally:
            tmp.cleanup()

    def test_empty_tree_report(self):
        with tempfile.TemporaryDirectory() as d:
            report = dedup_report(d)
            self.assertEqual(report["total_files"], 0)
            self.assertEqual(report["unique_files"], 0)
            self.assertEqual(report["unique_bytes"], 0)
            self.assertEqual(report["groups"], [])
            self.assertEqual(report["unique_paths"], [])

    def test_deterministic_json(self):
        tmp = _tree({"a.txt": HELLO, "b.txt": HELLO, "c.txt": b"diff"})
        try:
            r1 = json.dumps(dedup_report(tmp.name), sort_keys=True)
            r2 = json.dumps(dedup_report(tmp.name), sort_keys=True)
            self.assertEqual(r1, r2)
        finally:
            tmp.cleanup()

    def test_suffix_scoped_report(self):
        tmp = _tree({"a.md": HELLO, "b.md": HELLO, "c.txt": HELLO})
        try:
            report = dedup_report(tmp.name, suffixes=[".md"])
            self.assertEqual(report["total_files"], 2)
            self.assertEqual(report["duplicate_groups"], 1)
        finally:
            tmp.cleanup()


class TestWriteReportAndCli(unittest.TestCase):
    def test_write_report_round_trip(self):
        tmp = _tree({"a.txt": HELLO, "b.txt": HELLO})
        try:
            report = dedup_report(tmp.name)
            out = os.path.join(tmp.name, "out.json")
            write_report(report, out)
            with open(out, encoding="utf-8") as fh:
                loaded = json.load(fh)
            self.assertEqual(loaded, report)
        finally:
            tmp.cleanup()

    def test_cli_summary_and_json(self):
        tmp = _tree({"a.txt": HELLO, "b.txt": HELLO, "c.txt": b"solo"})
        try:
            out = os.path.join(tmp.name, "report.json")
            rc = main([tmp.name, "--json", out])
            self.assertEqual(rc, 0)
            with open(out, encoding="utf-8") as fh:
                loaded = json.load(fh)
            self.assertEqual(loaded["total_files"], 3)
            self.assertEqual(loaded["duplicate_files"], 1)
        finally:
            tmp.cleanup()

    def test_cli_bad_root_exits_2(self):
        self.assertEqual(main(["/nonexistent/dedup-test-root"]), 2)

    def test_cli_subprocess_stdout(self):
        tmp = _tree({"a.txt": HELLO, "b.txt": HELLO})
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "dedup", tmp.name],
                cwd=str(Path(__file__).resolve().parent.parent),
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0)
            self.assertIn("total_files: 2", proc.stdout)
            self.assertIn("unique_files: 1", proc.stdout)
            self.assertIn("duplicate_files: 1", proc.stdout)
        finally:
            tmp.cleanup()

    def test_run_changes_nothing_on_disk(self):
        # The safety property: a read-only scan must not modify, move,
        # or delete any corpus file. Snapshot (path, sha, size, mtime)
        # before and after, including the report target being elsewhere.
        tmp = _tree({
            "a.txt": HELLO,
            "sub/b.txt": HELLO,
            "c.txt": b"keep me",
        })
        try:
            root = Path(tmp.name)
            before = {}
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    before[str(p)] = (
                        hashlib.sha256(p.read_bytes()).hexdigest(),
                        p.stat().st_size, p.stat().st_mtime_ns)
            with tempfile.TemporaryDirectory() as outdir:
                out = os.path.join(outdir, "report.json")
                rc = main([tmp.name, "--json", out])
            self.assertEqual(rc, 0)
            after = {}
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    after[str(p)] = (
                        hashlib.sha256(p.read_bytes()).hexdigest(),
                        p.stat().st_size, p.stat().st_mtime_ns)
            self.assertEqual(before, after)
        finally:
            tmp.cleanup()

    def test_no_delete_capability_in_module(self):
        # Guardrail: dedup.py must contain no deletion API at all.
        source = Path(dedup.__file__).read_text(encoding="utf-8")
        for banned in ("os.unlink", "os.remove", "os.rmdir",
                       "shutil.rmtree", "Path.unlink", "send2trash"):
            self.assertNotIn(banned, source)


if __name__ == "__main__":
    unittest.main()
