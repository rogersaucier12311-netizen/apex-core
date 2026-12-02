"""Structured JSON logs (research report G8).

One JSON object per line, with the required fields — ``timestamp``,
``component``, ``level``, ``event``, ``fields`` — and nothing else at
the top level. No free-text-only logs: a human reading the file sees
the same fields the digest aggregates, so the digest can never
disagree with the log.

The logger writes to a rotating file (default ``logs/agios.jsonl``,
1 MB per file, 5 files kept — small on purpose: this is a laptop and
a phone, and a log that grows without bound is a disk-full outage).
The same rows can be mirrored into the resilience SQLite store
(``resilience.store.log_event``) for querying; the file is the
primary record, the table is the queryable copy.

Levels: ``debug`` / ``info`` / ``warning`` / ``error``. ``error``
means a human should look; ``warning`` means the system handled it
(a retry, a refused call) and the digest counts it.
"""

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

REQUIRED_FIELDS = ("timestamp", "component", "level", "event", "fields")
LEVELS = ("debug", "info", "warning", "error")

DEFAULT_MAX_BYTES = 1_000_000
DEFAULT_BACKUP_COUNT = 5


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def make_event(component, level, event, fields=None):
    """Build one log record. Raises ValueError on a bad level."""
    if level not in LEVELS:
        raise ValueError("level must be one of %s, got %r"
                         % (LEVELS, level))
    return {
        "timestamp": _now_iso(),
        "component": str(component),
        "level": level,
        "event": str(event),
        "fields": dict(fields or {}),
    }


def validate_event(record):
    """True if ``record`` is a dict with all required fields and a
    ``fields`` mapping. The digest counts anything else as malformed
    instead of crashing."""
    if not isinstance(record, dict):
        return False
    if any(k not in record for k in REQUIRED_FIELDS):
        return False
    if record["level"] not in LEVELS:
        return False
    return isinstance(record["fields"], dict)


class JsonLogger:
    """Append-only JSON-lines logger with size rotation.

    ``emit(event_dict)`` is the callable the resilience runner takes:
    pass a ``JsonLogger`` instance (or its ``emit`` bound method)
    straight in. Thread-safe; every line is flushed.
    """

    def __init__(self, path, component,
                 max_bytes=DEFAULT_MAX_BYTES,
                 backup_count=DEFAULT_BACKUP_COUNT):
        self.path = Path(path)
        self.component = component
        self.max_bytes = max_bytes
        self.backup_count = backup_count
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _rotate_locked(self):
        try:
            if self.path.exists() and \
                    self.path.stat().st_size >= self.max_bytes:
                for i in range(self.backup_count - 1, 0, -1):
                    older = self.path.with_suffix(
                        ".%d.jsonl" % i)
                    newer = self.path.with_suffix(
                        ".%d.jsonl" % (i + 1))
                    if older.exists():
                        older.replace(newer)
                first = self.path.with_suffix(".1.jsonl")
                self.path.replace(first)
        except OSError:
            # Rotation is housekeeping; a failed rotation must never
            # lose the event being logged.
            pass

    def emit(self, event):
        """Write one already-built event dict (from
        ``make_event`` or the resilience runner)."""
        if not validate_event(event):
            raise ValueError(
                "refusing to log a malformed event (missing one of "
                "%s): %r" % (REQUIRED_FIELDS, event))
        line = json.dumps(event, sort_keys=True,
                          ensure_ascii=False) + "\n"
        with self._lock:
            self._rotate_locked()
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(line)
                fh.flush()

    def log(self, level, event, **fields):
        """Build (component fixed) and emit one event."""
        self.emit(make_event(self.component, level, event, fields))

    # Convenience wrappers, same signature as ``log``.
    def debug(self, event, **fields):
        self.log("debug", event, **fields)

    def info(self, event, **fields):
        self.log("info", event, **fields)

    def warning(self, event, **fields):
        self.log("warning", event, **fields)

    def error(self, event, **fields):
        self.log("error", event, **fields)


def parse_log(path):
    """Yield ``(line_no, record_or_None, raw_line)`` for a JSONL
    file. Malformed lines yield ``record=None`` — the caller counts
    them, never crashes on them."""
    with open(path, encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                yield line_no, None, line
                continue
            if not validate_event(record):
                yield line_no, None, line
                continue
            yield line_no, record, line
