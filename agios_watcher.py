#!/usr/bin/env python3
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INBOX = ROOT / "inbox"
DB = ROOT / "registry" / "agios.sqlite3"
WORKER = ROOT / "agios_worker.py"
POLL_SECONDS = float(os.environ.get("AGIOS_POLL_SECONDS", "3"))

def already_processed(path: Path) -> bool:
    if not DB.exists():
        return False
    with sqlite3.connect(DB) as conn:
        row = conn.execute(
            "SELECT 1 FROM jobs WHERE source_path = ? AND status = 'completed' LIMIT 1",
            (str(path.resolve()),),
        ).fetchone()
    return row is not None

def process(path: Path) -> None:
    print(f"PROCESSING: {path}", flush=True)
    result = subprocess.run(
        [sys.executable, str(WORKER), str(path)],
        cwd=ROOT,
        text=True,
    )
    print(f"EXIT={result.returncode}: {path}", flush=True)

def main() -> int:
    INBOX.mkdir(exist_ok=True)
    print(f"WATCHING: {INBOX}", flush=True)
    print(f"POLL_SECONDS={POLL_SECONDS}", flush=True)

    while True:
        candidates = sorted(
            p for p in INBOX.iterdir()
            if p.is_file() and p.suffix.lower() in {".md", ".txt"}
        )
        for path in candidates:
            if not already_processed(path):
                process(path)
        time.sleep(POLL_SECONDS)

if __name__ == "__main__":
    raise SystemExit(main())
