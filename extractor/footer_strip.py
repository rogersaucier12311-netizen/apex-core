#!/usr/bin/env python3
"""AGIOS V1 — ChatGPT print-footer stripper (footer-strip cleanup pass).

Removes the ChatGPT print/PDF-export boilerplate from stored atom
text: the print footer ("Take your curiosity further" / "Scan to
get the ChatGPT app"), page markers ("N / M"), and the glued
"YouChatGPT" turn-boundary label pair. Stdlib only (``re``).

Why this exists as a separate module from
``dual-db/near_dup.py::clean_for_index``: that cleaner feeds ONLY
the near-duplicate index. It may join the words around a removed
phrase ("...again.Take your curiosity furtherScan..." -> the
surrounding words stay glued in the indexing text), because
shingles do not care about one glued boundary. A cleanup pass on
stored atom content cannot do that: removing the footer must not
create NEW glued words. So this module inserts a single space
where a removal would otherwise join two non-whitespace
characters, and it reports exactly what it removed so the cleanup
run can be audited atom by atom.

Verified footer forms (ChatGPT run, 2026-12-05, 4,568 atoms in
``run_atoms.jsonl``; see the "Measured sample report" section
below and ``dual-db/near_dup.py`` Batch 0 notes):

* In raw scratch text the footer sits on standalone lines, but in
  atom content it is ALWAYS glued to the surrounding words, e.g.
  ``"...again.Take your curiosity furtherScan to get the ChatGPT
  app\\n1 / 31Move..."``. The two phrases are adjacent with no
  gap in 7,375 of 7,467 occurrences; they never occur on a
  standalone line in atom content. Both phrases are therefore
  removed as substrings, case-insensitively, wherever they occur.
  They are distinctive enough that they cannot occur in real
  content except as the actual footer.
* The two phrases usually occur as a pair (one footer block), but
  not always: 180 atoms have unequal phrase counts (e.g. 9 atoms
  carry "Take your curiosity further" with no "Scan to get the
  ChatGPT app"). So the pair is removed as one block first, then
  any lone phrase is removed on a second pass.
* The page marker always follows the footer on a NEW line
  (5,337 occurrences of footer + newline + marker; 0 same-line).
  Markers are removed only at a line start and only when followed
  by a non-space character, a newline, or the end of text — the
  same rule as Batch 0. Mid-line "N / M" hits are real fractions
  ("$5.00 / 0.03", "3 / 4 cups", "$59 / 20-30 day") and are
  preserved, as is the spaceless form ("85/12").
* The glued turn-boundary pair "YouChatGPT" (444 atoms) is
  removed as a literal. A lone glued "You" is deliberately NOT
  stripped: the hits are real words ("Your actual strategy").

Scope and boundary (STAGED TOOL ONLY):

* This module changes NO stored data. It takes a string and
  returns a cleaned string plus a report. Applying it to the
  4,568 stored ChatGPT atoms is a separate cleanup run that needs
  the owner's approval; nothing here writes to the run DB, the
  run directory, or Supabase.
* What it does NOT do (separate cleanup items, see the Dec 8
  corpus review §J): normalise ligatures (e.g. "conﬁguration"),
  rejoin words glued by the extractor BEFORE the footer
  ("ScriptImages", "stopingAnalysis"), repair print-error atoms
  ("Images are still loading. Close print and try again.",
  "Analysis errored"), or remove binary/control-character junk.
  :func:`damage_flags` REPORTS those so the cleanup run can
  flag them, but this module does not try to repair them.

Measured sample report (2026-12-08, WF-09):

  Method: deterministic sample of 500 atoms (every 9th line) from
  ``processing-run-2026-12-05-chatgpt/run_atoms.jsonl``, copied to
  ``/tmp/footer_strip_sample.jsonl`` first; the live run DB and run
  directory were never opened for writing (read-only scan of the
  .jsonl). Sample size 500 of 4,568 atoms.
  Results:
  - atoms in sample: 500
  - atoms carrying >= 1 footer phrase: 491 (98.2%; full corpus:
    4,471/4,568 = 97.9%)
  - footer phrases removed: 1,609 (P1 "Take your curiosity further":
    805; P2 "Scan to get the ChatGPT app": 804)
  - footer blocks removed (P1+P2 as one pair): 797
  - lone phrases removed (second pass): 15 (8 P1-only, 7 P2-only)
  - page markers removed: 806
  - "YouChatGPT" label pairs removed: 66
  - atoms changed by the stripper: 493 (98.6%)
  - atoms unchanged: 7 (no boilerplate found)
  - atoms that became EMPTY after stripping (footer/marker/labels
    only): 0; no atom fell below 20 characters after stripping
  - footer phrases remaining after stripping: 0 (verified by
    re-scan; the stripper is complete on this sample)
  - page markers remaining after stripping: 0 at line starts;
    3 mid-line "N / M" strings were preserved by design — all
    real content (JSON element indices, e.g. '7 / 8 "save_icon"')
  - total characters removed: 49,260 (mean 99.9 per changed atom)

  Gap-fill verification (no NEW glued words): across the sample
  there were 1,684 removal sites; 262 sat between two
  non-whitespace characters and each received exactly one
  gap-fill space, and the other 1,422 were already separated by
  whitespace, a line boundary, or the end of text. Zero removal
  sites could have glued words. Pre-existing glued words NOT
  adjacent to the footer (e.g. "ScriptImages", "evidenceVerify",
  "ownershipUEINot", "preserve:AGIOS") survive unchanged — the
  stripper does not repair them.

  Damage / preservation notes from the sample:
  - 8 atoms (1.6%) carry print-error or junk text: 3x "Images are
    still loading. Close print and try again.", 1x "Analysis
    errored", 4x control-character junk (binary runs after the
    footer). The stripper leaves that text in place (it is
    content, not footer) and :func:`damage_flags` reports it; the
    cleanup run should flag these atoms for human review, not
    silently drop them.
  - No atom in the sample lost real content to the stripper: the
    only mid-line "N / M" strings left after stripping are real
    content (see above), and "Your"/"You" words at content starts
    are untouched.

  What this report does NOT claim: the 4,568 stored atoms are NOT
  cleaned. This is the tool plus a measured 500-atom sample. The
  full cleanup run (all 4,568 atoms, with per-atom before/after
  records) is still open and needs the owner's approval.
"""

import re

__all__ = [
    "FOOTER_PHRASES",
    "strip_footer",
    "strip_footer_text",
    "damage_flags",
]

# --- the boilerplate -------------------------------------------------------
# Exact phrases verified in the ChatGPT run (7,467 / 7,465 hits in
# run_atoms.jsonl, always this exact case). Matched case-insensitively
# for robustness against other exports; the phrases are distinctive
# enough that a case variant is still the footer, not real content.
FOOTER_PHRASES = (
    "Take your curiosity further",
    "Scan to get the ChatGPT app",
)

# One footer block: both phrases with only whitespace between them
# (in atom content the gap is always empty — glued — but the line
# form in raw scratch text has a newline between them, so \s*
# covers both). Removed as ONE span so the gap-fill decision is
# made once for the whole block instead of once per phrase.
_FOOTER_BLOCK_RE = re.compile(
    re.escape(FOOTER_PHRASES[0]) + r"\s*" + re.escape(FOOTER_PHRASES[1]),
    re.IGNORECASE)

# Lone phrases left over after the block pass (unequal phrase
# counts: 180 atoms in the full corpus carry one phrase without
# the other).
_FOOTER_PHRASE_RE = re.compile(
    "|".join(re.escape(p) for p in FOOTER_PHRASES), re.IGNORECASE)

# Page markers at line starts, glued to the following text
# ("1 / 31Move") or alone on the line ("2 / 31"). Same rule as
# Batch 0 (dual-db/near_dup.py): only at a line start, only when
# followed by a non-space character, a newline, or the end of
# text. A marker followed by a space and a word ("3 / 4 cups") is
# preserved as a probable real fraction, as are mid-line markers.
# First alternative: a marker alone on its line is removed WITH
# its trailing newline, so no empty line is left behind; second
# alternative: the glued / end-of-text forms.
_MARKER_LINE_START_RE = re.compile(
    r"(?m)^[ \t\f]*\d+ / \d+(?:[ \t]*\n|(?=\S|[ \t]*(?:\n|$)))")

# Glued turn-boundary label pair ("...correctlyYouChatGPTUnderstood...").
# The literal pair cannot occur in real prose (444 atoms). Lone
# glued "You" is deliberately NOT stripped (real words: "Your").
_TURN_BOUNDARY_RE = re.compile("YouChatGPT")

# Runs of 3+ newlines left behind after removal collapse to a
# double newline (one blank line); the text is stripped of leading
# / trailing whitespace at the end.
_BLANK_RUN_RE = re.compile(r"\n{3,}")

# --- damage detection (report only, never repair) --------------------------
# Print-error strings from the ChatGPT print export, verified in
# run_atoms.jsonl: "Images are still loading. Close print and try
# again." 31 hits, "Analysis errored" 8 hits (70 atoms carry at
# least one of these; the full-corpus figure is from the Dec 8
# review, not re-derived here).
_PRINT_ERROR_RES = (
    re.compile(r"Images are still loading\. Close print and try again\.",
               re.IGNORECASE),
    re.compile(r"Analysis errored", re.IGNORECASE),
)
# Control characters other than tab / newline / form feed: binary
# junk from a corrupted print page (e.g. runs of \x03-\x08 bytes).
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")


def damage_flags(text: str) -> list:
    """Damage markers in ``text`` (report only — nothing is repaired).

    Returns a list of flag strings, possibly empty:

    * ``"print_error_images_loading"`` — "Images are still loading.
      Close print and try again." (the print export failed to render
      the page's images).
    * ``"print_error_analysis_errored"`` — "Analysis errored" (a
      failed analysis turn preserved in the export).
    * ``"control_chars"`` — control characters other than tab /
      newline / form feed (binary junk from a corrupted print page).

    A flagged atom is a candidate for human review in the cleanup
    run, not for silent dropping: the flag says the atom's SOURCE
    is damaged, not that the stripper damaged it.
    """
    flags = []
    if _PRINT_ERROR_RES[0].search(text):
        flags.append("print_error_images_loading")
    if _PRINT_ERROR_RES[1].search(text):
        flags.append("print_error_analysis_errored")
    if _CONTROL_CHAR_RE.search(text):
        flags.append("control_chars")
    return flags


# --- the stripper ----------------------------------------------------------

def _gap_fill_sub(pattern: re.Pattern, text: str) -> tuple:
    """Remove every ``pattern`` match, gap-filling where it glues words.

    Returns ``(new_text, n_removed)``. Where a removed span sits
    between two non-whitespace characters — i.e. the removal would
    join two words that the boilerplate was separating — a single
    space is inserted instead, so the stripper never creates a new
    glued word. Where at least one side is whitespace, a line
    start/end, or the end of the text, the span is removed with no
    replacement. Neighbours are read from the text as it stands at
    the start of this pass (``re.sub`` semantics), so adjacent
    matches each see their original neighbours.
    """
    removed = [0]

    def _replace(match: re.Match) -> str:
        removed[0] += 1
        start, end = match.span()
        before = text[start - 1] if start > 0 else ""
        after = text[end] if end < len(text) else ""
        if before and not before.isspace() and after and not after.isspace():
            return " "
        return ""

    return pattern.sub(_replace, text), removed[0]


def strip_footer(text: str) -> dict:
    """Strip ChatGPT print boilerplate from one atom's text.

    Passes, in order: (1) footer blocks (both phrases as one
    span); (2) lone footer phrases; (3) page markers at line
    starts; (4) glued "YouChatGPT" label pairs. Each pass
    gap-fills with a single space where the removal would
    otherwise join two words. Afterwards, runs of 3+ newlines
    collapse to a double newline and leading/trailing whitespace
    is stripped. A page marker alone on its line is removed with
    its trailing newline, so it leaves no empty line; a footer
    block removed from between two newlines may leave one blank
    line (the stripper does not re-flow interior spacing, and
    spaces surrounding a removed span are left as they were).
    Nothing else in the text is touched: real
    fractions, "Your"/"You" words, ligatures, and pre-existing
    glued words all survive unchanged.

    Returns a dict::

        {
            "text": cleaned text,
            "footer_blocks": n,      # P1+P2 pairs removed as one span
            "footer_phrases": n,     # lone phrases removed (pass 2)
            "page_markers": n,
            "label_pairs": n,        # "YouChatGPT" pairs removed
            "chars_removed": n,      # boilerplate chars removed
                                      # (net of gap-fill spaces)
            "changed": bool,
            "empty_after": bool,     # cleaned text is "" (atom was
                                      # boilerplate only)
            "damage": [...],         # damage_flags() of the ORIGINAL
                                      # text (before stripping)
        }

    ``damage`` is computed on the original text so a cleanup run
    can flag damaged atoms even when the footer around the damage
    was removed. The function is pure: it takes a string, returns
    a dict, and touches no files, no DB, and no global state.
    """
    original_len = len(text)
    damage = damage_flags(text)

    text, blocks = _gap_fill_sub(_FOOTER_BLOCK_RE, text)
    text, phrases = _gap_fill_sub(_FOOTER_PHRASE_RE, text)
    text, markers = _gap_fill_sub(_MARKER_LINE_START_RE, text)
    text, pairs = _gap_fill_sub(_TURN_BOUNDARY_RE, text)

    text = _BLANK_RUN_RE.sub("\n\n", text)
    text = text.strip()

    chars_removed = original_len - len(text)
    return {
        "text": text,
        "footer_blocks": blocks,
        "footer_phrases": phrases,
        "page_markers": markers,
        "label_pairs": pairs,
        "chars_removed": chars_removed,
        "changed": (blocks + phrases + markers + pairs) > 0,
        "empty_after": text == "",
        "damage": damage,
    }


def strip_footer_text(text: str) -> str:
    """Convenience wrapper: :func:`strip_footer` returning only the
    cleaned text. Use :func:`strip_footer` when the counts or the
    damage flags matter (the cleanup run wants them)."""
    return strip_footer(text)["text"]
