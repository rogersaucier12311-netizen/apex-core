"""Tests for observability/ (G8). Run from the apex-core repo root:

    python3 -m unittest observability.tests.test_observability -v
"""

import json
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from observability import jsonlog
from observability import digest as D

NOW_MS = int(time.time() * 1000)
HOUR = 3_600_000


def seed_store(path):
    """Minimal calibration-store-shaped DB with exact known numbers."""
    conn = sqlite3.connect(path)
    conn.executescript("""
CREATE TABLE decisions(decision TEXT, created_at_ms INTEGER);
CREATE TABLE outcomes(outcome TEXT, created_at_ms INTEGER);
CREATE TABLE monitoring(date TEXT, bucket TEXT, psi_max REAL);
CREATE TABLE heartbeats(job TEXT, expected_interval_s INTEGER,
  grace_s INTEGER, last_start_ms INTEGER, last_success_ms INTEGER,
  last_row_count INTEGER, last_error TEXT);
CREATE TABLE calibrations(calibration_id TEXT, kind TEXT,
  created_at_ms INTEGER, sample_size INTEGER,
  error_before REAL, error_after REAL);
CREATE TABLE review_proposals(status TEXT);
CREATE TABLE events(event_hash TEXT, seq INTEGER);
""")
    recent = NOW_MS - HOUR
    for decision in ("ROUTE_PROPOSAL", "ROUTE_PROPOSAL", "ABSTAIN"):
        conn.execute("INSERT INTO decisions VALUES(?, ?)",
                     (decision, recent))
    conn.execute("INSERT INTO decisions VALUES(?, ?)",
                 ("REVIEW", NOW_MS - 48 * HOUR))  # outside window
    for outcome in ("success", "success", "hard_error"):
        conn.execute("INSERT INTO outcomes VALUES(?, ?)",
                     (outcome, recent))
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    conn.execute("INSERT INTO monitoring VALUES(?, ?, ?)",
                 (today, "DOCS", 0.30))   # drift alert (>= 0.25)
    conn.execute("INSERT INTO monitoring VALUES(?, ?, ?)",
                 (today, "CODE", 0.05))   # not an alert
    conn.execute(
        "INSERT INTO heartbeats VALUES(?, ?, ?, ?, ?, ?, ?)",
        ("calibration-loop", 86400, 21600, recent,
         NOW_MS - 3 * 24 * HOUR, 42, None))  # overdue
    conn.execute(
        "INSERT INTO heartbeats VALUES(?, ?, ?, ?, ?, ?, ?)",
        ("backup", 86400, 3600, recent,
         NOW_MS - HOUR, 7, None))  # healthy
    conn.execute(
        "INSERT INTO calibrations VALUES(?, ?, ?, ?, ?, ?)",
        ("cal_1", "auto", recent, 30, 0.2000, 0.1500))
    conn.execute("INSERT INTO review_proposals VALUES('open')")
    conn.execute("INSERT INTO events VALUES('aaa111', 1)")
    conn.execute(
        "INSERT INTO events VALUES(?, 2)",
        ("deadbeefcafef00d" * 4,))
    conn.commit()
    conn.close()


class JsonLogTests(unittest.TestCase):
    def test_lines_parse_as_valid_json_with_required_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agios.jsonl"
            logger = jsonlog.JsonLogger(path, "resilience")
            logger.info("attempt_start", candidate="c1", attempt=1)
            logger.warning("attempt_timeout", candidate="c1",
                           attempt=1, error="timed out")
            logger.error("breaker_opened", candidate="c1",
                         consecutive_failures=5)
            lines = path.read_text(encoding="utf-8").strip().split("\n")
            self.assertEqual(len(lines), 3)
            for line in lines:
                record = json.loads(line)  # must parse
                for key in jsonlog.REQUIRED_FIELDS:
                    self.assertIn(key, record)
                self.assertEqual(record["component"], "resilience")
                self.assertIn(record["level"],
                              ("debug", "info", "warning", "error"))
                self.assertIsInstance(record["fields"], dict)
                self.assertIsInstance(record["timestamp"], str)

    def test_malformed_event_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            logger = jsonlog.JsonLogger(Path(tmp) / "a.jsonl", "x")
            with self.assertRaises(ValueError):
                logger.emit({"event": "nope"})
            with self.assertRaises(ValueError):
                logger.emit({"timestamp": "t", "component": "x",
                             "level": "fatal", "event": "e",
                             "fields": {}})

    def test_rotation_keeps_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.jsonl"
            logger = jsonlog.JsonLogger(path, "x", max_bytes=1000,
                                        backup_count=5)
            for i in range(20):
                logger.info("tick", n=i)
            self.assertTrue(path.exists())
            rotated = path.with_suffix(".1.jsonl")
            self.assertTrue(rotated.exists())
            total = 0
            files = [path] + [path.with_suffix(".%d.jsonl" % i)
                              for i in range(1, 6)]
            for f in files:
                if not f.exists():
                    continue
                for _ln, rec, _raw in jsonlog.parse_log(f):
                    if rec is not None:
                        total += 1
            self.assertEqual(total, 20)

    def test_parse_log_counts_malformed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.jsonl"
            path.write_text(
                '{"timestamp": "2026-12-02T00:00:00.000+00:00", '
                '"component": "x", "level": "info", "event": "ok", '
                '"fields": {}}\n'
                'not json at all\n'
                '{"level": "info"}\n',
                encoding="utf-8")
            rows = list(jsonlog.parse_log(path))
            self.assertEqual(len(rows), 3)
            self.assertIsNotNone(rows[0][1])
            self.assertIsNone(rows[1][1])
            self.assertIsNone(rows[2][1])


class DigestTests(unittest.TestCase):
    def test_empty_store_reports_no_data_without_crashing(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "missing.db")  # does not exist
            log = str(Path(tmp) / "missing.jsonl")
            d = D.collect(db_path=db, log_path=log,
                          resilience_db_path=str(Path(tmp) / "r.db"))
            for section in ("decisions", "outcomes", "drift",
                            "heartbeats", "calibrations", "ledger",
                            "logs", "resilience_events"):
                self.assertEqual(d[section]["status"], D.NO_DATA,
                                 section)
            text = D.render(d)
            self.assertIn("no data", text)
            self.assertEqual(D.main(["--db", db, "--log", log,
                                     "--resilience-db",
                                     str(Path(tmp) / "r.db")]), 0)

    def test_seeded_store_reports_seeded_numbers_exactly(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "continuity.db")
            seed_store(db)
            log_path = Path(tmp) / "agios.jsonl"
            logger = jsonlog.JsonLogger(log_path, "resilience")
            logger.info("attempt_start", candidate="c1")
            logger.info("attempt_succeeded", candidate="c1")
            logger.error("breaker_opened", candidate="c1")
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write("this line is not json\n")
            d = D.collect(db_path=db, log_path=str(log_path),
                          resilience_db_path=str(Path(tmp) / "r.db"))

            dec = dict(d["decisions"]["rows"])
            self.assertEqual(dec, {"ROUTE_PROPOSAL": 2, "ABSTAIN": 1})
            self.assertEqual(d["decisions"]["total_all_time"], 4)
            out = dict(d["outcomes"]["rows"])
            self.assertEqual(out, {"success": 2, "hard_error": 1})
            self.assertEqual(d["outcomes"]["total_all_time"], 3)
            self.assertEqual(len(d["drift"]["rows"]), 1)
            self.assertEqual(d["drift"]["rows"][0][1], "DOCS")
            self.assertAlmostEqual(d["drift"]["rows"][0][2], 0.30)
            overdue = [r[0] for r in d["heartbeats"]["overdue"]]
            self.assertEqual(overdue, ["calibration-loop"])
            self.assertEqual(d["heartbeats"]["ok"], ["backup"])
            self.assertEqual(len(d["calibrations"]["rows"]), 1)
            self.assertEqual(
                d["calibrations"]["rows"][0][1], "auto")
            self.assertEqual(d["calibrations"]["open_proposals"], 1)
            self.assertEqual(d["ledger"]["head_hash"],
                             "deadbeefcafef00d" * 4)
            self.assertEqual(d["ledger"]["events"], 2)
            self.assertEqual(d["logs"]["by_level"],
                             {"info": 2, "error": 1})
            self.assertEqual(d["logs"]["malformed"], 1)
            self.assertEqual(d["logs"]["by_event"]["attempt_start"], 1)
            text = D.render(d)
            self.assertIn("ROUTE_PROPOSAL: 2", text)
            self.assertIn("hard_error: 1", text)
            self.assertIn("OVERDUE calibration-loop", text)
            self.assertIn("deadbeefcafef00d", text)
            self.assertIn("malformed line(s)", text)

    def test_log_only_no_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "agios.jsonl"
            logger = jsonlog.JsonLogger(log_path, "x")
            logger.info("tick", n=1)
            d = D.collect(db_path=str(Path(tmp) / "missing.db"),
                          log_path=str(log_path),
                          resilience_db_path=str(Path(tmp) / "r.db"))
            self.assertEqual(d["decisions"]["status"], D.NO_DATA)
            self.assertEqual(d["logs"]["by_level"], {"info": 1})

    def test_date_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "continuity.db")
            seed_store(db)
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            d = D.collect(db_path=db,
                          log_path=str(Path(tmp) / "missing.jsonl"),
                          resilience_db_path=str(Path(tmp) / "r.db"),
                          date=today)
            self.assertEqual(dict(d["decisions"]["rows"]),
                             {"ROUTE_PROPOSAL": 2, "ABSTAIN": 1})


if __name__ == "__main__":
    unittest.main()
