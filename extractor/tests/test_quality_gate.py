#!/usr/bin/env python3
"""Tests for the producer-boundary quality gate + quarantine (F5 follow-on).

Covers:
  * the gate passes a well-formed atom and rejects malformed ones
    (missing field, missing/bad source pointer, confidence missing or
    out of range);
  * every atom the extractor emits carries ``extractor_version`` and a
    ``confidence`` in [0, 1];
  * a gate failure quarantines the record (never stored as an atom,
    never silently dropped) and a later fixed run can still emit it;
  * the quarantine store round-trips records and lists them by version;
  * ``run_extraction`` reports the quarantine count and writes the
    quarantine DB.

Stdlib only. Run from ~/workspace/github-apex-core:
    python3 -m unittest discover -s extractor/tests -v
"""

import json
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from extractor import extractor as ext  # noqa: E402
from extractor.extractor import (  # noqa: E402
    extract_file,
    run_extraction,
)
from extractor.quality_gate import (  # noqa: E402
    EXTRACTOR_VERSION,
    compute_confidence,
    gate_atom,
    validate_atom_record,
)
from extractor.quarantine import (  # noqa: E402
    list_quarantined,
    quarantine_atom,
    quarantine_count,
)


def valid_atom(**overrides):
    """A minimal gate-valid atom dict."""
    atom = {
        "id": "atom_0123456789abcdef",
        "content": "The router scores each atom and picks a bucket.",
        "content_hash": "a" * 64,
        "atom_type": "DEFINITION",
        "source_path": "/notes/router.md",
        "source_sha256": "b" * 64,
        "source_offset": 0,
        "run_id": "test_run",
        "extracted_at": "2026-12-02T00:00:00Z",
        "quality": {"defensive": False, "reason": None},
        "extractor_version": EXTRACTOR_VERSION,
        "confidence": 1.0,
    }
    atom.update(overrides)
    return atom


class GateTest(unittest.TestCase):
    def test_valid_atom_passes(self):
        ok, errors = gate_atom(valid_atom())
        self.assertTrue(ok, errors)
        self.assertEqual(errors, [])

    def test_missing_field_fails(self):
        for field in ("id", "content", "content_hash", "atom_type",
                      "source_path", "source_sha256", "run_id",
                      "extracted_at", "extractor_version", "confidence"):
            bad = valid_atom()
            del bad[field]
            ok, errors = gate_atom(bad)
            self.assertFalse(ok, field)
            self.assertTrue(any(field in e for e in errors), errors)

    def test_missing_source_pointer_fails(self):
        # Empty source path: no pointer back to the source.
        ok, errors = gate_atom(valid_atom(source_path=""))
        self.assertFalse(ok)
        self.assertTrue(any("source_path" in e for e in errors))
        # Bad source hash: not 64 hex.
        ok, errors = gate_atom(valid_atom(source_sha256="xyz"))
        self.assertFalse(ok)
        self.assertTrue(any("source_sha256" in e for e in errors))

    def test_confidence_must_be_present_and_in_range(self):
        for bad_conf in (None, "high", True, -0.1, 1.5):
            ok, errors = gate_atom(valid_atom(confidence=bad_conf))
            self.assertFalse(ok, bad_conf)
            self.assertTrue(any("confidence" in e for e in errors), errors)
        for good_conf in (0.0, 0.5, 1.0):
            ok, errors = gate_atom(valid_atom(confidence=good_conf))
            self.assertTrue(ok, (good_conf, errors))

    def test_non_dict_fails(self):
        errors = validate_atom_record("not a dict")
        self.assertTrue(errors)

    def test_compute_confidence(self):
        self.assertEqual(compute_confidence({}, False), 1.0)
        self.assertEqual(compute_confidence({"format": "text"}, False), 1.0)
        # Defensive content does not lower extraction confidence: the
        # garbage was read faithfully, and quality carries the flag.
        self.assertEqual(compute_confidence({}, True), 1.0)
        # Each failed PDF stream costs 0.05, floor 0.5.
        detail = {"pdf": {"streams_failed": 2}}
        self.assertEqual(compute_confidence(detail, False), 0.9)
        detail = {"pdf": {"streams_failed": 30}}
        self.assertEqual(compute_confidence(detail, False), 0.5)


class ExtractorEmitsVersionAndConfidenceTest(unittest.TestCase):
    def test_every_emitted_atom_has_version_and_confidence(self):
        with tempfile.TemporaryDirectory(prefix="gate-test-") as tmp:
            src = Path(tmp) / "notes.md"
            src.write_text(
                "The router scores each atom and picks a bucket.\n\n"
                "Tri-Ladderal binds three ladders to one atom.\n",
                encoding="utf-8")
            atoms, status, detail = extract_file(src, "run1", set())
            self.assertEqual(status, "ok")
            # Both short paragraphs fit in one 1800-char chunk: 1 atom.
            self.assertEqual(len(atoms), 1)
            for atom in atoms:
                self.assertEqual(atom["extractor_version"], EXTRACTOR_VERSION)
                self.assertIn("confidence", atom)
                self.assertIsInstance(atom["confidence"], float)
                self.assertTrue(0.0 <= atom["confidence"] <= 1.0)
                ok, errors = gate_atom(atom)
                self.assertTrue(ok, errors)


class QuarantineStoreTest(unittest.TestCase):
    def test_quarantine_roundtrip_and_list_by_version(self):
        with tempfile.TemporaryDirectory(prefix="quar-test-") as tmp:
            db = Path(tmp) / "quarantine.db"
            self.assertEqual(quarantine_count(db), 0)
            self.assertEqual(list_quarantined(db), [])
            bad = valid_atom(confidence=1.5)
            _, errors = gate_atom(bad)
            row_id = quarantine_atom(db, bad, errors, run_id="run9")
            self.assertIsInstance(row_id, int)
            good_version = quarantine_atom(
                db, valid_atom(), [], run_id="run9",
                extractor_version="extractor/9.9")
            self.assertEqual(quarantine_count(db), 2)
            rows = list_quarantined(db)
            self.assertEqual(len(rows), 2)
            # Newest first.
            self.assertEqual(rows[0]["id"], good_version)
            self.assertEqual(rows[1]["id"], row_id)
            self.assertEqual(rows[1]["reasons"], errors)
            self.assertEqual(rows[1]["raw_atom"]["id"], bad["id"])
            self.assertEqual(rows[1]["run_id"], "run9")
            # Filter by version returns exactly that version's rows.
            by_version = list_quarantined(
                db, extractor_version="extractor/9.9")
            self.assertEqual(len(by_version), 1)
            self.assertEqual(by_version[0]["id"], good_version)
            self.assertEqual(
                quarantine_count(db, extractor_version=EXTRACTOR_VERSION), 1)
            self.assertEqual(quarantine_count(db, run_id="nope"), 0)


class GateWiringTest(unittest.TestCase):
    def test_gate_failure_quarantines_and_later_run_emits(self):
        """A gate-failed atom is never stored, its id stays out of the
        checkpoint's seen set, and a fixed rerun emits it."""
        with tempfile.TemporaryDirectory(prefix="gate-wire-") as tmp:
            src = Path(tmp) / "notes.md"
            src.write_text(
                "The router scores each atom and picks a bucket.\n",
                encoding="utf-8")
            out = Path(tmp) / "atoms.jsonl"
            ckpt = Path(tmp) / "checkpoint.json"
            quar = Path(tmp) / "quarantine.db"

            # Force the gate to fail for this run only.
            real_gate = ext.gate_atom
            ext.gate_atom = lambda atom: (False, ["forced gate failure"])
            try:
                report = run_extraction([str(src)], out, ckpt,
                                        run_id="run-fail",
                                        quarantine_path=quar)
            finally:
                ext.gate_atom = real_gate
            self.assertEqual(report["new_atoms"], 0)
            self.assertEqual(report["quarantined"], 1)
            self.assertFalse(out.exists())
            self.assertEqual(quarantine_count(quar), 1)
            rows = list_quarantined(quar)
            self.assertEqual(rows[0]["reasons"], ["forced gate failure"])
            self.assertEqual(rows[0]["run_id"], "run-fail")

            # Fixed rerun: the same atom is emitted (its id was never
            # added to seen_ids by the failed run).
            report = run_extraction([str(src)], out, ckpt,
                                    run_id="run-fixed",
                                    quarantine_path=quar)
            self.assertEqual(report["new_atoms"], 1)
            self.assertEqual(report["quarantined"], 0)
            self.assertEqual(quarantine_count(quar), 1)  # old row stays
            atoms = [json.loads(line) for line in
                     out.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(atoms), 1)
            self.assertEqual(atoms[0]["extractor_version"], EXTRACTOR_VERSION)

    def test_clean_run_reports_zero_quarantined(self):
        with tempfile.TemporaryDirectory(prefix="gate-clean-") as tmp:
            src = Path(tmp) / "notes.md"
            src.write_text(
                "The router scores each atom and picks a bucket.\n",
                encoding="utf-8")
            report = run_extraction([str(src)], Path(tmp) / "atoms.jsonl",
                                    Path(tmp) / "checkpoint.json",
                                    run_id="run-clean")
            self.assertEqual(report["new_atoms"], 1)
            self.assertEqual(report["quarantined"], 0)
            # No gate failures -> no quarantine DB is created at all.
            self.assertFalse((Path(tmp) / "quarantine.db").exists())


if __name__ == "__main__":
    unittest.main()
