#!/usr/bin/env python3
import json
import hashlib
import os
import sqlite3
import sys
from pathlib import Path
from datetime import datetime, timezone

# The event-log writer lives beside this module; make sure the import
# works whether the detector runs as a script or is loaded by file
# path (as the tests do).
sys.path.insert(0, str(Path(__file__).resolve().parent))
from safe_run_log import append_event as append_log_event
from safe_run_log import new_record as new_log_record

# FIX (testability): allow the project root to be overridden for tests.
# Default is unchanged from the 2026-05-21 original.
ROOT = Path(os.environ.get("RSOS_PROJECT", "/root/rsos_apex_builder"))
CONFIG = json.loads((ROOT / "config/rsos_config.json").read_text())

DROPBOX = Path(CONFIG["paths"]["dropbox_target"])
ATOMIC_DB = Path(CONFIG["paths"]["atomic_db"])
CONTINUITY_DB = Path(CONFIG["paths"]["continuity_db"])

OUT_JSON = ROOT / "outputs/manifests/source_change_report.json"
OUT_MD = ROOT / "outputs/specs/SOURCE_CHANGE_REPORT.md"

# Must stay equal to extractor.EXTRACTABLE_EXTENSIONS in
# extractor/extractor.py. These two lists drifted once already: intake
# watched .pdf/.docx/.odt while the extractor's documented set did not
# include them, so nobody could tell which set was authoritative
# (audit finding 3.1). tests/test_extension_sets.py pins them together.
ALLOWED_EXTENSIONS = {
    ".txt", ".md", ".json", ".jsonl", ".csv", ".tsv",
    ".py", ".js", ".sh", ".yaml", ".yml", ".xml",
    ".html", ".htm", ".docx", ".odt", ".pdf"
}

# Extensions deliberately NOT decoded yet. Kept out of
# ALLOWED_EXTENSIONS so intake does not promise text it cannot get, but
# named here so a review can see the gap is known.
DEFERRED_EXTENSIONS = {".zst"}

def now():
    return datetime.now(timezone.utc).isoformat()

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def connect_continuity():
    db = sqlite3.connect(CONTINUITY_DB)
    db.row_factory = sqlite3.Row
    return db

def existing_sources():
    if not CONTINUITY_DB.exists():
        return {}

    try:
        db = connect_continuity()
        cur = db.cursor()
        cur.execute("SELECT path, sha256, size_bytes, status FROM source_files")
        rows = {r["path"]: dict(r) for r in cur.fetchall()}
        db.close()
        return rows
    except Exception:
        return {}

def current_sources():
    records = {}

    if not DROPBOX.exists():
        return records

    for path in DROPBOX.rglob("*"):
        if not path.is_file():
            continue

        ext = path.suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            continue

        try:
            size = path.stat().st_size
            file_hash = sha256_file(path)
        except Exception as e:
            records[str(path)] = {
                "path": str(path),
                "filename": path.name,
                "extension": ext,
                "size_bytes": 0,
                "sha256": "",
                "status": "hash_error",
                "error": str(e)
            }
            continue

        records[str(path)] = {
            "path": str(path),
            "filename": path.name,
            "extension": ext,
            "size_bytes": size,
            "sha256": file_hash,
            "status": "current",
            "error": ""
        }

    return records

def detect_changes(old, new):
    old_paths = set(old.keys())
    new_paths = set(new.keys())

    added = sorted(new_paths - old_paths)
    # FIX (C-709): a file is only "deleted" if it no longer exists on disk.
    # The old table also holds rows with status "skipped_extension"
    # (written by scan_intake.py for files outside ALLOWED_EXTENSIONS),
    # and current_sources() never lists those files — so the old
    # set-difference reported every skipped file as deleted (441 false
    # "deleted" on 2026-05-21), which forced FULL_STAGE_1_REQUIRED on
    # a phantom change. Files that still exist on disk are reported
    # separately as "skipped" (present, ineligible extension), never
    # as deleted.
    missing = sorted(old_paths - new_paths)
    deleted = sorted(p for p in missing if not Path(p).exists())
    skipped = sorted(p for p in missing if Path(p).exists())

    changed = []
    unchanged = []

    for path in sorted(old_paths & new_paths):
        if old[path].get("sha256") != new[path].get("sha256") or old[path].get("size_bytes") != new[path].get("size_bytes"):
            changed.append(path)
        else:
            unchanged.append(path)

    return {
        "added": [new[p] for p in added],
        "changed": [new[p] for p in changed],
        "deleted": [old[p] for p in deleted],
        "skipped": [old[p] for p in skipped],
        "unchanged_count": len(unchanged)
    }

def recommendation(report):
    total_changed = report["added_count"] + report["changed_count"] + report["deleted_count"]

    if total_changed == 0:
        return {
            "action": "FAST_REFRESH_ONLY",
            "command": "bash bin/fast_refresh_no_reextract.sh",
            "reason": "No source file changes detected. Skip scan/extract and refresh scored/routed/materialized outputs only."
        }

    return {
        "action": "FULL_STAGE_1_REQUIRED",
        "command": "bash bin/guarded_stage_1.sh",
        "reason": "Source files changed. Run guarded Stage 1 to rebuild atomic library safely."
    }

def write_outputs(payload):
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_MD.parent.mkdir(parents=True, exist_ok=True)

    OUT_JSON.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    lines = []
    lines.append("# Source Change Report")
    lines.append("")
    lines.append(f"Created: {payload['created_at']}")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append(f"- Dropbox target: `{payload['dropbox_target']}`")
    lines.append(f"- Current source count: {payload['current_source_count']}")
    lines.append(f"- Existing source count: {payload['existing_source_count']}")
    lines.append(f"- Added: {payload['added_count']}")
    lines.append(f"- Changed: {payload['changed_count']}")
    lines.append(f"- Deleted/missing from target: {payload['deleted_count']}")
    lines.append(f"- Skipped (present on disk, ineligible extension): {payload['skipped_count']}")
    lines.append(f"- Unchanged: {payload['unchanged_count']}")
    lines.append("")
    lines.append("## Recommendation")
    lines.append("")
    lines.append(f"- Action: `{payload['recommendation']['action']}`")
    lines.append(f"- Command: `{payload['recommendation']['command']}`")
    lines.append(f"- Reason: {payload['recommendation']['reason']}")
    lines.append("")
    lines.append("## Added Files")
    lines.append("")
    for item in payload["added"][:100]:
        lines.append(f"- `{item['path']}`")
    if not payload["added"]:
        lines.append("- None")
    lines.append("")
    lines.append("## Changed Files")
    lines.append("")
    for item in payload["changed"][:100]:
        lines.append(f"- `{item['path']}`")
    if not payload["changed"]:
        lines.append("- None")
    lines.append("")
    lines.append("## Deleted / Missing Files")
    lines.append("")
    for item in payload["deleted"][:100]:
        lines.append(f"- `{item['path']}`")
    if not payload["deleted"]:
        lines.append("- None")
    lines.append("")
    lines.append("## Skipped Files (present, ineligible extension — not deleted)")
    lines.append("")
    for item in payload["skipped"][:100]:
        lines.append(f"- `{item['path']}`")
    if not payload["skipped"]:
        lines.append("- None")
    lines.append("")

    OUT_MD.write_text("\n".join(lines), encoding="utf-8")

def main():
    old = existing_sources()
    new = current_sources()
    diff = detect_changes(old, new)

    payload = {
        "system": CONFIG["system"],
        "engine": "source_change_detector",
        "created_at": now(),
        "dropbox_target": str(DROPBOX),
        "existing_source_count": len(old),
        "current_source_count": len(new),
        "added_count": len(diff["added"]),
        "changed_count": len(diff["changed"]),
        "deleted_count": len(diff["deleted"]),
        "skipped_count": len(diff["skipped"]),
        "unchanged_count": diff["unchanged_count"],
        "added": diff["added"],
        "changed": diff["changed"],
        "deleted": diff["deleted"],
        "skipped": diff["skipped"]
    }

    payload["recommendation"] = recommendation(payload)
    write_outputs(payload)

    # Append one detector_report line to the safe-run event log
    # (outputs/manifests/safe_run_events.jsonl) so the calibrator's
    # safe_run_check source can read the detector's count series from
    # the same file as the guard refusals. Best-effort: a logging
    # failure must never fail the detector run.
    try:
        append_log_event(ROOT, new_log_record(
            "detector_report", "source_change_detector",
            reason="Detector report: %s"
                   % payload["recommendation"]["action"],
            added_count=payload["added_count"],
            changed_count=payload["changed_count"],
            deleted_count=payload["deleted_count"],
            skipped_count=payload["skipped_count"],
            unchanged_count=payload["unchanged_count"],
            recommendation=payload["recommendation"]["action"],
            dropbox_target=str(DROPBOX)))
    except Exception as exc:  # noqa: BLE001 - logging must not fail runs
        print("WARNING: could not append detector report to safe-run "
              "event log: %s" % exc, file=sys.stderr)

    print("SOURCE CHANGE DETECTOR COMPLETE")
    print(f"Added: {payload['added_count']}")
    print(f"Changed: {payload['changed_count']}")
    print(f"Deleted/missing: {payload['deleted_count']}")
    print(f"Skipped (present, ineligible extension): {payload['skipped_count']}")
    print(f"Recommendation: {payload['recommendation']['action']}")
    print(f"Command: {payload['recommendation']['command']}")
    print(f"Report: {OUT_MD}")
    print(f"Manifest: {OUT_JSON}")

if __name__ == "__main__":
    main()
