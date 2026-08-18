#!/usr/bin/env python3
import argparse
import datetime as dt
import hashlib
import json
import os
import sqlite3
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INBOX = ROOT / "inbox"
ARTIFACTS = ROOT / "artifacts"
REGISTRY = ROOT / "registry"
DB = REGISTRY / "agios.sqlite3"
OLLAMA = os.environ.get("OLLAMA_HOST", "http://172.30.0.1:11434").rstrip("/")
MODEL = os.environ.get("AGIOS_MODEL", "qwen2.5:7b")

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def init_db() -> None:
    REGISTRY.mkdir(exist_ok=True)
    with sqlite3.connect(DB) as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY,
            created_at TEXT NOT NULL,
            source_path TEXT NOT NULL,
            source_sha256 TEXT NOT NULL,
            model TEXT NOT NULL,
            status TEXT NOT NULL,
            artifact_path TEXT,
            error TEXT
        )
        """)

def ask_model(text: str) -> dict:
    prompt = (
        "Analyze this source text. Return valid JSON only with keys: "
        "title, summary, topics, action_items, risks_or_unknowns. "
        "Do not invent facts. Use empty lists if information is absent.\n\n"
        + text[:24000]
    )
    body = json.dumps({
        "model": MODEL,
        "prompt": prompt,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0}
    }).encode()
    request = urllib.request.Request(
        f"{OLLAMA}/api/generate",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.loads(json.load(response)["response"])

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path, help="A .txt or .md file to process")
    args = parser.parse_args()

    source = args.file.expanduser().resolve()
    if not source.is_file() or source.suffix.lower() not in {".txt", ".md"}:
        print("ERROR: supply an existing .txt or .md file", file=sys.stderr)
        return 2

    init_db()
    INBOX.mkdir(exist_ok=True)
    ARTIFACTS.mkdir(exist_ok=True)

    timestamp = dt.datetime.now(dt.timezone.utc).isoformat()
    digest = sha256(source)

    try:
        result = ask_model(source.read_text(encoding="utf-8", errors="replace"))
        artifact = ARTIFACTS / f"{source.stem}-{digest[:12]}.json"
        artifact.write_text(json.dumps({
            "created_at": timestamp,
            "source_path": str(source),
            "source_sha256": digest,
            "model": MODEL,
            "result": result
        }, indent=2), encoding="utf-8")

        with sqlite3.connect(DB) as conn:
            conn.execute(
                "INSERT INTO jobs (created_at, source_path, source_sha256, model, status, artifact_path) VALUES (?, ?, ?, ?, ?, ?)",
                (timestamp, str(source), digest, MODEL, "completed", str(artifact))
            )

        print(f"COMPLETED: {artifact}")
        return 0
    except Exception as exc:
        with sqlite3.connect(DB) as conn:
            conn.execute(
                "INSERT INTO jobs (created_at, source_path, source_sha256, model, status, error) VALUES (?, ?, ?, ?, ?, ?)",
                (timestamp, str(source), digest, MODEL, "failed", repr(exc))
            )
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
