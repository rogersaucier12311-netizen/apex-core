#!/usr/bin/env python3
"""AGIOS V1 — file-level content-hash dedup (Batch 3 / Batch 7 gate).

Walks a directory tree, SHA-256s every regular file, and reports the
duplicate groups (same content hash, different paths), the unique-file
count, and the unique bytes. Read-only by construction: this module
contains no delete, move, or rename capability at all — it only
reports. A human (or a batch driver acting on an approved plan)
decides what, if anything, to skip or remove.

Stdlib only (``hashlib`` / ``os`` / ``pathlib`` / ``argparse`` /
``json``).

Design note — how this gates Batches 3 and 7
---------------------------------------------
The Batch 2 PDF set proved the corpus is heavily duplicated at the
file level, not just at the atom level: of 8,372 atoms emitted, 4,085
(49%) were exact duplicates skipped at ingest, and slice 02 was 86%
duplicates (CORPUS_REVIEW_CONTINUATION_2026-12-08.md §F). The
ingest-time skip already catches atom-level duplicates, but it only
catches them *after* extraction has run on every file — Batch 2 paid
~256 s of extraction to discover half its files were redundant. A
file-level content-hash pass *before* extraction skips whole duplicate
files, so neither extraction nor near-dup work is ever spent on them.

Gate procedure for Batch 3 (text layer in ``work/``, ~295 MB, 3,689
files: 1,590 ``.md`` + 2,099 ``.txt``; CORPUS_AUDIT_CONTINUATION_
2026-12-07.md §C.5) and Batch 7 (the rest of ``work/``, bulk by type,
~19 GB of the remainder's bytes):

1. Run ``dedup.py <batch-root> --json dedup-<batch>.json`` (read-only).
2. The batch driver extracts ONLY the representative of each hash —
   the first path in sorted order, recorded as ``keep`` in each group
   (and every singleton file). The other paths in a group are recorded
   as ``duplicates`` and are NOT extracted.
3. Extraction output is attributed to the representative path; the
   duplicate paths are logged as covered-by-hash so the corpus record
   stays complete without re-extracting the same bytes.

What this tool does NOT do (boundaries):

* Exact-content identity only. Two files with the same SHA-256 are
  the same bytes; two files that differ by one word are NOT grouped
  here. Near-duplicates still go through ``near_dup.py`` at ingest
  (layer (b) normalised hash, layer (c) shingles + SimHash) — this
  tool is the cheap pre-filter, not a replacement for it.
* Size is never a dedup key. The RSOS legacy DBs (Batch 5) proved
  same-size copies can be non-identical, so grouping is by content
  hash alone; ``size`` is reported only so the saved-bytes figure is
  meaningful.
* Zero-byte files all share the empty-input hash and group together.
  That is correct (identical content), not a bug — but a batch driver
  should still decide explicitly whether empty files are extracted
  at all.
* Symlinks are skipped, never followed (a symlink loop or a link out
  of the corpus must not pull outside files into the scan); skipped
  symlinks are counted in the report. Non-regular files (FIFOs,
  sockets, devices) are skipped the same way. Unreadable files do not
  abort the scan — they are recorded under ``errors`` and the scan
  continues.
* The report is deterministic: groups are sorted by size descending
  then hash, paths within a group are sorted, so two runs over the
  same tree produce identical JSON.

This is the tool + the gate design, NOT the dedup run: it has not
been run over the full ~19.31 GiB remainder (14,394 files; Dec 7
audit §C.5 — disk footprint, not unique content). The Batch 3 / 7
runs are still open work for the batch drivers.
"""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

__all__ = [
    "CHUNK_SIZE",
    "hash_file",
    "scan_tree",
    "group_duplicates",
    "dedup_report",
    "write_report",
    "main",
]

# 1 MiB streaming chunks: large files (multi-GB DB copies in Batch 5/7)
# are hashed without ever loading them into memory.
CHUNK_SIZE = 1 << 20


def hash_file(path, chunk_size=CHUNK_SIZE):
    """SHA-256 hex + size in bytes of one file, streamed in chunks.

    Raises ``OSError`` on an unreadable file; the caller
    (:func:`scan_tree`) records that instead of aborting.
    """
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _matches_suffixes(path, suffixes):
    if not suffixes:
        return True
    name = path.name.lower()
    return any(name.endswith(suf) for suf in suffixes)


def scan_tree(root, suffixes=None, chunk_size=CHUNK_SIZE):
    """Walk ``root`` and hash every regular file.

    Returns ``{"files": [...], "errors": [...], "symlinks_skipped": n,
    "non_regular_skipped": n}`` where each file entry is
    ``{"path": str, "sha256": str, "size": int}``. Paths are absolute
    (``root`` is resolved first), sorted for determinism. ``suffixes``
    (e.g. ``[".md", ".txt"]``) restricts the scan to matching file
    names — the Batch 3 ``.md``-before-``.txt`` ordering is a driver
    concern, but a scoped scan keeps the report for one slice clean.

    Read-only: only ``open(..., "rb")`` is ever used. Symlinks are
    never followed; unreadable files are recorded, not fatal.
    """
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError("not a directory: %s" % root)
    suffixes = tuple(s.lower() for s in suffixes) if suffixes else None

    files = []
    errors = []
    symlinks_skipped = 0
    non_regular_skipped = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # Do not descend into symlinked directories either; count them
        # as skipped symlinks alongside symlinked files.
        kept_dirs = []
        for d in dirnames:
            if os.path.islink(os.path.join(dirpath, d)):
                symlinks_skipped += 1
            else:
                kept_dirs.append(d)
        dirnames[:] = kept_dirs
        for name in filenames:
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                symlinks_skipped += 1
                continue
            if not os.path.isfile(full):
                non_regular_skipped += 1
                continue
            if not _matches_suffixes(Path(full), suffixes):
                continue
            try:
                sha, size = hash_file(full, chunk_size=chunk_size)
            except OSError as exc:
                errors.append({"path": full, "error": str(exc)})
                continue
            files.append({"path": full, "sha256": sha, "size": size})
    files.sort(key=lambda f: f["path"])
    return {
        "files": files,
        "errors": errors,
        "symlinks_skipped": symlinks_skipped,
        "non_regular_skipped": non_regular_skipped,
    }


def group_duplicates(files):
    """Group file entries by content hash.

    Returns a list of groups, each ``{"sha256": str, "size": int,
    "paths": [...], "keep": str, "duplicates": [...]}``, for hashes
    seen more than once. ``keep`` is the first path in sorted order
    (the representative a batch driver extracts); ``duplicates`` are
    the remaining paths (extracted never, logged as covered-by-hash).
    Groups are sorted by size descending, then hash — deterministic.
    """
    by_hash = {}
    for entry in files:
        by_hash.setdefault(entry["sha256"], []).append(entry)
    groups = []
    for sha, members in by_hash.items():
        if len(members) < 2:
            continue
        paths = sorted(m["path"] for m in members)
        groups.append({
            "sha256": sha,
            "size": members[0]["size"],
            "paths": paths,
            "keep": paths[0],
            "duplicates": paths[1:],
        })
    groups.sort(key=lambda g: (-g["size"], g["sha256"]))
    return groups


def dedup_report(root, suffixes=None, chunk_size=CHUNK_SIZE):
    """Full dedup report for a tree (see module docstring).

    ``unique_files`` counts one representative per distinct hash;
    ``unique_bytes`` is the sum of one copy per hash. ``duplicate_files``
    is the number of extra copies beyond the representative, and
    ``duplicate_bytes`` the bytes those extra copies occupy — the
    extraction work the gate saves. ``unique_paths`` lists exactly the
    files a batch driver should extract (representatives + singletons),
    sorted.
    """
    scanned = scan_tree(root, suffixes=suffixes, chunk_size=chunk_size)
    files = scanned["files"]
    groups = group_duplicates(files)
    distinct_hashes = {f["sha256"] for f in files}
    unique_bytes = sum(
        next(f["size"] for f in files if f["sha256"] == sha)
        for sha in distinct_hashes)
    duplicate_files = sum(len(g["duplicates"]) for g in groups)
    duplicate_bytes = sum(
        g["size"] * len(g["duplicates"]) for g in groups)
    keep_paths = {g["keep"] for g in groups}
    seen_hashes = {g["sha256"] for g in groups}
    unique_paths = sorted(
        [f["path"] for f in files
         if f["sha256"] not in seen_hashes or f["path"] in keep_paths])
    return {
        "root": str(Path(root).resolve()),
        "suffixes": list(suffixes) if suffixes else None,
        "total_files": len(files),
        "total_bytes": sum(f["size"] for f in files),
        "unique_files": len(distinct_hashes),
        "unique_bytes": unique_bytes,
        "duplicate_groups": len(groups),
        "duplicate_files": duplicate_files,
        "duplicate_bytes": duplicate_bytes,
        "groups": groups,
        "unique_paths": unique_paths,
        "errors": scanned["errors"],
        "symlinks_skipped": scanned["symlinks_skipped"],
        "non_regular_skipped": scanned["non_regular_skipped"],
    }


def write_report(report, path):
    """Write a report dict as indented JSON. The only write this
    module ever performs, and only to the path the caller names."""
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return path


def main(argv=None):
    """CLI: ``dedup.py <root> [--suffixes .md,.txt] [--json out.json]``.

    Prints a human-readable summary to stdout; with ``--json`` also
    writes the full machine-readable report. Exit 0 on a completed
    scan (even with per-file errors — those are listed in the report);
    exit 2 on a bad invocation.
    """
    parser = argparse.ArgumentParser(
        description="File-level content-hash dedup report (read-only).")
    parser.add_argument("root", help="directory tree to scan")
    parser.add_argument(
        "--suffixes",
        help="comma-separated file suffixes to include, e.g. .md,.txt")
    parser.add_argument(
        "--json", dest="json_path",
        help="also write the full report as JSON to this path")
    args = parser.parse_args(argv)
    suffixes = ([s.strip() for s in args.suffixes.split(",") if s.strip()]
                if args.suffixes else None)
    try:
        report = dedup_report(args.root, suffixes=suffixes)
    except ValueError as exc:
        print("dedup: %s" % exc, file=sys.stderr)
        return 2
    if args.json_path:
        write_report(report, args.json_path)
        print("report: %s" % args.json_path)
    print("root: %s" % report["root"])
    print("total_files: %d  total_bytes: %d"
          % (report["total_files"], report["total_bytes"]))
    print("unique_files: %d  unique_bytes: %d"
          % (report["unique_files"], report["unique_bytes"]))
    print("duplicate_groups: %d  duplicate_files: %d  duplicate_bytes: %d"
          % (report["duplicate_groups"], report["duplicate_files"],
             report["duplicate_bytes"]))
    if report["errors"]:
        print("errors: %d (see report)" % len(report["errors"]))
    if report["symlinks_skipped"]:
        print("symlinks_skipped: %d" % report["symlinks_skipped"])
    if report["non_regular_skipped"]:
        print("non_regular_skipped: %d" % report["non_regular_skipped"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
