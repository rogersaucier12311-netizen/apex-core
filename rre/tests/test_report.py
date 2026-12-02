#!/usr/bin/env python3
"""Tests for the rre Markdown report writer.

Stdlib only. Run from the rre/ directory::

    python3 -m unittest discover -s tests -v
"""

import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))

from rre.checklist import Checklist  # noqa: E402
from rre.plan import generate_plan  # noqa: E402
from rre.report import build_report, write_report  # noqa: E402


def _checklist(**plan_kwargs):
    return Checklist(generate_plan("Graph of Thoughts", **plan_kwargs))


class TestReportContent(unittest.TestCase):
    def test_report_has_all_sections(self):
        chk = _checklist(vectors="V1-V2")
        chk.add_finding(1, "V1", "Methodology fixed.", confidence="high")
        chk.complete_phase(1)
        chk.add_question("What is V2?")
        text = build_report(chk)
        for section in (
            "# RRE v2.0 Research Report: Graph of Thoughts",
            "## Findings by phase",
            "### Phase 1 — Research methodology (complete)",
            "## Vector coverage",
            "## File coverage",
            "## Sources consulted",
            "## Open questions",
            "## Confidence notes",
            "## Corpus caveats",
            "## External prior art consulted",
            "## Corpus vs external — disagreements",
        ):
            self.assertIn(section, text, msg=section)

    def test_report_shows_finding_and_confidence(self):
        chk = _checklist(vectors="V1-V2")
        chk.add_finding(1, "V1", "Methodology fixed.", confidence="medium", source="RRE note")
        text = build_report(chk)
        self.assertIn("Methodology fixed.", text)
        self.assertIn("[confidence: medium]", text)
        self.assertIn("(source: RRE note)", text)

    def test_report_lists_gaps_not_hides_them(self):
        chk = _checklist(vectors="V1-V3")
        chk.add_finding(1, "V1", "only this one")
        text = build_report(chk)
        self.assertIn("**Vectors with no findings (gap):** V2, V3", text)
        self.assertIn("| V1 | 1 | unassessed |", text)
        self.assertIn("| V2 | 0 | unassessed |", text)
        self.assertIn("No findings recorded in this phase.", text)

    def test_report_no_gaps_message_when_covered(self):
        chk = _checklist(vectors="V1")
        chk.add_finding(1, "V1", "covered")
        text = build_report(chk)
        self.assertIn("**No vector gaps:**", text)

    def test_report_never_claims_unrecorded_coverage(self):
        # A phase completed on 1 finding must still show its other vectors at 0.
        chk = _checklist(vectors="V1-V5")
        chk.add_finding(1, "V1", "one finding")
        chk.complete_phase(1)
        text = build_report(chk)
        self.assertIn("1/8 phases complete", text)
        self.assertIn("1/5 vectors with findings", text)
        self.assertIn("**Vectors with no findings (gap):** V2, V3, V4, V5", text)

    def test_open_questions_appear(self):
        chk = _checklist()
        chk.add_question("Is the 46-vs-36 count resolved?", phase=5)
        text = build_report(chk)
        self.assertIn("Is the 46-vs-36 count resolved? (phase 5)", text)

    def test_corpus_caveats_present(self):
        chk = _checklist()
        text = build_report(chk)
        self.assertIn("No complete numbered vector inventory found", text)
        self.assertIn("v2.7.0", text)
        self.assertIn("WP-1..WP-8", text)

    def test_write_report_creates_file(self):
        chk = _checklist(vectors="V1")
        chk.add_finding(1, "V1", "x")
        with tempfile.TemporaryDirectory() as td:
            path = str(Path(td) / "report.md")
            returned = write_report(chk, path)
            self.assertEqual(Path(path).read_text(encoding="utf-8"), returned)
            self.assertTrue(returned.startswith("# RRE v2.0 Research Report"))


if __name__ == "__main__":
    unittest.main()
