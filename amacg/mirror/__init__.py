"""Local SQLite mirror of the live Supabase ``agios`` schema.

Loads ``schema.sql`` (same table/column names and PKs/FKs as the live
project; jsonb -> TEXT holding canonical JSON, uuid ARRAY -> TEXT holding
a JSON array). No network, no live-project access.
"""

import sqlite3
from pathlib import Path

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def load_schema(conn):
    """Create the 6 mirror tables on *conn* (idempotent)."""
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.commit()
    return conn


def open_mirror(path):
    """Open (creating parent dirs) a SQLite mirror file with FKs on."""
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    load_schema(conn)
    return conn
