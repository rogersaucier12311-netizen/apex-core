#!/usr/bin/env python3
"""Tests for the ChatGPT print-footer stripper (extractor/footer_strip.py).

Run from ~/workspace/github-apex-core:
    python3 -m unittest discover -s extractor/tests -v

Covers, against the verified forms in the 2026-12-05 ChatGPT run
(4,568 atoms, run_atoms.jsonl):

  * the glued footer block, mid-text / at the start / at the end
  * the footer in line form (newline between the two phrases)
  * lone footer phrases (one phrase without the other)
  * multiple footers in one atom
  * page markers glued after the footer and at the atom start
  * preservation of real fractions, spaceless fractions, and
    "Your"/"You" words (the Batch 0 non-stripping rules)
  * the glued "YouChatGPT" label pair
  * no-op on footer-free text (byte-identical, changed=False)
  * boilerplate-only text -> "" with empty_after=True
  * the gap-fill rule: removal never creates a new glued word
  * damage_flags() reporting (print errors, control chars) and
    that damage is reported, never repaired
  * a verbatim corpus example (atom_87ae3c7028b8c51f)
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from extractor.footer_strip import (  # noqa: E402
    damage_flags,
    strip_footer,
    strip_footer_text,
)

P1 = "Take your curiosity further"
P2 = "Scan to get the ChatGPT app"
BLOCK = P1 + P2  # the glued form, as it occurs in atom content


class TestGluedFooterBlock(unittest.TestCase):
    def test_mid_text_glued_both_sides_gap_filled(self):
        # "...recieve" + footer + "\n2 / 2Since..." -> the footer
        # goes, the marker goes, and the two content sides stay
        # separated (newline already separates them here).
        text = ("For RS_OS_RECIEVE_ONLY, the intended con\xef\xac\x81guration "
                "is: its checked but shows send and recieve" + BLOCK +
                "\n2 / 2Since the Lenovo already shows Moto G checked.")
        out = strip_footer(text)
        self.assertEqual(
            out["text"],
            "For RS_OS_RECIEVE_ONLY, the intended con\xef\xac\x81guration "
            "is: its checked but shows send and recieve\n"
            "Since the Lenovo already shows Moto G checked.")
        self.assertEqual(out["footer_blocks"], 1)
        self.assertEqual(out["page_markers"], 1)
        self.assertTrue(out["changed"])
        self.assertFalse(out["empty_after"])

    def test_footer_between_two_words_inserts_one_space(self):
        # No whitespace on either side of the block: the removal
        # must not glue "alpha" to "beta".
        out = strip_footer("alpha" + BLOCK + "beta")
        self.assertEqual(out["text"], "alpha beta")
        self.assertEqual(out["footer_blocks"], 1)

    def test_footer_at_end_removed_no_trailing_space(self):
        out = strip_footer("Some real content here." + BLOCK)
        self.assertEqual(out["text"], "Some real content here.")
        self.assertEqual(out["footer_blocks"], 1)

    def test_footer_at_start_removed(self):
        out = strip_footer(BLOCK + "\n2 / 2Real content follows.")
        self.assertEqual(out["text"], "Real content follows.")
        self.assertEqual(out["footer_blocks"], 1)
        self.assertEqual(out["page_markers"], 1)

    def test_footer_line_form_newline_between_phrases(self):
        # The raw scratch-text form: phrases on separate lines.
        # The removed footer line leaves a blank line behind
        # (collapsed to at most one); the marker glued to the
        # following text is removed with no blank line.
        out = strip_footer("Real content.\n" + P1 + "\n" + P2 +
                           "\n3 / 12More content.")
        self.assertEqual(out["text"], "Real content.\n\nMore content.")
        self.assertEqual(out["footer_blocks"], 1)
        self.assertEqual(out["page_markers"], 1)

    def test_multiple_footers_in_one_atom(self):
        text = ("First part." + BLOCK + "\n1 / 5Second part." + BLOCK +
                "\n2 / 5Third part.")
        out = strip_footer(text)
        self.assertEqual(out["text"],
                         "First part.\nSecond part.\nThird part.")
        self.assertEqual(out["footer_blocks"], 2)
        self.assertEqual(out["page_markers"], 2)

    def test_case_insensitive_phrases(self):
        # Verified data is always exact case; the stripper is
        # defensive about other exports.
        out = strip_footer("Content take your curiosity further"
                           "scan to get the chatgpt app tail.")
        self.assertEqual(out["text"], "Content  tail.")  # two spaces:
        # the removed block was surrounded by spaces, which remain.
        self.assertEqual(out["footer_blocks"], 1)


class TestLonePhrases(unittest.TestCase):
    def test_lone_first_phrase_only(self):
        # The removed span was surrounded by spaces; the
        # surrounding spaces remain (the stripper does not re-flow
        # interior spacing), so two spaces are left.
        out = strip_footer("Content " + P1 + " more content.")
        self.assertEqual(out["text"], "Content  more content.")
        self.assertEqual(out["footer_blocks"], 0)
        self.assertEqual(out["footer_phrases"], 1)

    def test_lone_second_phrase_only(self):
        out = strip_footer("Content " + P2 + " more content.")
        self.assertEqual(out["text"], "Content  more content.")
        self.assertEqual(out["footer_blocks"], 0)
        self.assertEqual(out["footer_phrases"], 1)

    def test_unequal_counts_block_then_lone(self):
        # Two P1, one P2: one block + one lone P1.
        out = strip_footer("a " + P1 + " b " + BLOCK + " c")
        self.assertEqual(out["text"], "a  b  c")
        self.assertEqual(out["footer_blocks"], 1)
        self.assertEqual(out["footer_phrases"], 1)


class TestPageMarkers(unittest.TestCase):
    def test_marker_at_atom_start_glued_to_text(self):
        out = strip_footer("1 / 1Move Audit Script")
        self.assertEqual(out["text"], "Move Audit Script")
        self.assertEqual(out["page_markers"], 1)

    def test_marker_standalone_line(self):
        out = strip_footer("Real content.\n2 / 31\nMore content.")
        self.assertEqual(out["text"], "Real content.\nMore content.")
        self.assertEqual(out["page_markers"], 1)

    def test_marker_at_end_of_text(self):
        out = strip_footer("Real content.\n4 / 9")
        self.assertEqual(out["text"], "Real content.")
        self.assertEqual(out["page_markers"], 1)

    def test_mid_line_fractions_preserved(self):
        # The Batch 0 rule: mid-line "N / M" hits are real fractions.
        text = ("The split is $59 / 20-30 day and 3 / 4 cups, "
                "rated 8.5 / 10 overall.")
        out = strip_footer(text)
        self.assertEqual(out["text"], text)
        self.assertEqual(out["page_markers"], 0)
        self.assertFalse(out["changed"])

    def test_marker_followed_by_space_and_word_preserved(self):
        # "3 / 4 cups" at a line start but followed by a space and
        # a word: probable real fraction, preserved.
        out = strip_footer("Intro\n3 / 4 cups of flour")
        self.assertEqual(out["text"], "Intro\n3 / 4 cups of flour")
        self.assertEqual(out["page_markers"], 0)

    def test_spaceless_fraction_preserved(self):
        out = strip_footer("The 85/12 revenue split stands.")
        self.assertEqual(out["text"], "The 85/12 revenue split stands.")
        self.assertEqual(out["page_markers"], 0)


class TestTurnBoundaryLabels(unittest.TestCase):
    def test_youchatgpt_pair_removed(self):
        out = strip_footer("...stoping" + BLOCK +
                           "\n2 / 31YouChatGPTI can continue.")
        self.assertEqual(out["text"], "...stoping\nI can continue.")
        self.assertEqual(out["footer_blocks"], 1)
        self.assertEqual(out["page_markers"], 1)
        self.assertEqual(out["label_pairs"], 1)

    def test_youchatgpt_between_words_gap_filled(self):
        out = strip_footer("alphaYouChatGPTbeta")
        self.assertEqual(out["text"], "alpha beta")
        self.assertEqual(out["label_pairs"], 1)

    def test_lone_your_preserved(self):
        # Lone glued "You" is NOT stripped: real words.
        text = "Your actual strategy and Your intended outcome."
        out = strip_footer(text)
        self.assertEqual(out["text"], text)
        self.assertEqual(out["label_pairs"], 0)
        self.assertFalse(out["changed"])


class TestNoOpAndEmpty(unittest.TestCase):
    def test_footer_free_text_unchanged_byte_identical(self):
        text = ("Plain atom text.\nSecond line, with $59 / 20-30 day "
                "and Your words intact.")
        out = strip_footer(text)
        self.assertEqual(out["text"], text)
        self.assertFalse(out["changed"])
        self.assertEqual(out["footer_blocks"], 0)
        self.assertEqual(out["footer_phrases"], 0)
        self.assertEqual(out["page_markers"], 0)
        self.assertEqual(out["label_pairs"], 0)
        self.assertEqual(out["chars_removed"], 0)
        self.assertEqual(out["damage"], [])

    def test_empty_input(self):
        out = strip_footer("")
        self.assertEqual(out["text"], "")
        self.assertFalse(out["changed"])
        self.assertTrue(out["empty_after"])

    def test_boilerplate_only_becomes_empty(self):
        out = strip_footer(BLOCK + "\n1 / 1")
        self.assertEqual(out["text"], "")
        self.assertTrue(out["empty_after"])
        self.assertTrue(out["changed"])
        self.assertEqual(out["footer_blocks"], 1)
        self.assertEqual(out["page_markers"], 1)

    def test_blank_runs_collapse(self):
        out = strip_footer("First.\n\n\n\n" + BLOCK + "\n\n\nSecond.")
        self.assertEqual(out["text"], "First.\n\nSecond.")


class TestCorpusExample(unittest.TestCase):
    def test_atom_87ae3c7028b8c51f_verbatim(self):
        # Verbatim content of atom_87ae3c7028b8c51f from
        # run_atoms.jsonl (2026-12-05 run). Note "ScriptImages" is
        # pre-existing extractor glue, NOT footer-adjacent: the
        # stripper must leave it alone (repairing glued words is a
        # separate cleanup item, not this module's job).
        text = ("1 / 1Move Audit ScriptImages are still loading. "
                "Close print and try again." + BLOCK)
        out = strip_footer(text)
        self.assertEqual(
            out["text"],
            "Move Audit ScriptImages are still loading. "
            "Close print and try again.")
        self.assertEqual(out["footer_blocks"], 1)
        self.assertEqual(out["page_markers"], 1)
        self.assertEqual(out["damage"],
                         ["print_error_images_loading"])

    def test_footer_then_title_text_kept(self):
        # Footer mid-atom followed by the next page's heading.
        out = strip_footer("End of page one." + BLOCK +
                           "APEX STRATEGIES\nData Reconciliation Pilot")
        self.assertEqual(out["text"], "End of page one. APEX STRATEGIES\n"
                                      "Data Reconciliation Pilot")
        self.assertEqual(out["footer_blocks"], 1)


class TestDamageFlags(unittest.TestCase):
    def test_images_loading_flagged_not_removed(self):
        text = "Images are still loading. Close print and try again."
        self.assertEqual(damage_flags(text),
                         ["print_error_images_loading"])
        out = strip_footer(text)
        self.assertEqual(out["text"], text)  # reported, not repaired
        self.assertEqual(out["damage"], ["print_error_images_loading"])

    def test_analysis_errored_flagged(self):
        self.assertEqual(damage_flags("Analysis errored"),
                         ["print_error_analysis_errored"])

    def test_control_chars_flagged(self):
        self.assertEqual(damage_flags("ok\x03junk\x07here"),
                         ["control_chars"])
        # Tab, newline and form feed are NOT damage.
        self.assertEqual(damage_flags("tab\there\nnewline\fformfeed"), [])

    def test_clean_text_no_flags(self):
        self.assertEqual(damage_flags("Ordinary atom text. $59 / 20."), [])


class TestWrapperAndReport(unittest.TestCase):
    def test_strip_footer_text_wrapper(self):
        self.assertEqual(strip_footer_text("a" + BLOCK + "b"), "a b")
        self.assertEqual(strip_footer_text("plain text"), "plain text")

    def test_report_counts_add_up(self):
        text = ("x\n" + BLOCK + "\n1 / 2\ny " + P1 + "\nz " + P2 +
                "\nwYouChatGPTv")
        out = strip_footer(text)
        self.assertEqual(out["footer_blocks"], 1)
        self.assertEqual(out["footer_phrases"], 2)
        self.assertEqual(out["page_markers"], 1)
        self.assertEqual(out["label_pairs"], 1)
        self.assertTrue(out["changed"])
        self.assertGreater(out["chars_removed"], 0)
        self.assertEqual(out["text"], "x\n\ny \nz \nw v")


if __name__ == "__main__":
    unittest.main()
