#!/usr/bin/env python3
"""Tests for near-duplicate detection (F2): normalisation, shingles,
Jaccard, SimHash, and the SQLite-indexed candidate search.

Covers:
  * layer (b): the normalised hash catches case / punctuation /
    whitespace variants and does NOT equate genuinely different text;
  * layer (c): shingle Jaccard and SimHash catch near-duplicates and
    do NOT fire on genuinely different text;
  * candidates come from the indexes (shingle + SimHash bands), so a
    near-duplicate is found without a pairwise scan;
  * the auto-merge / flag thresholds in ``assess_near_dup`` behave as
    documented (identical normalised text and Jaccard >= 0.95 merge;
    0.80-0.95 or Hamming <= 3 flags; below that, nothing).

Stdlib only. Run from ~/workspace/github-apex-core/dual-db:
    python3 -m unittest discover -s tests -v
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import dual_db
import near_dup
from dual_db import initialize, paths_for
from near_dup import (
    assess_near_dup,
    find_candidates,
    hamming_distance,
    index_atom,
    jaccard,
    normalised_hash,
    normalize_text,
    simhash64,
    word_shingles,
)

# Long-enough texts that 5-word shingles are meaningful. The near-duplicate
# pair differs in one word out of ~60 (Jaccard ~0.9); the different text
# shares the topic words but says something else.
BASE = (
    "The XOVEI router scores each candidate atom against the routing "
    "buckets and selects the highest scoring destination for the atom "
    "while respecting the guard stop limits and the availability gates "
    "that protect the system from routing work to unhealthy candidates "
    "under load in production environments every single day"
)
NEAR_ONE_WORD = BASE.replace("production environments", "production systems")
DIFFERENT = (
    "The calibration loop watches routing outcomes over time and adjusts "
    "the scoring weights when the measured error falls below the target "
    "threshold for three consecutive evaluation windows in a row before "
    "any automatic update is applied to the live router configuration "
    "by the operator who reviews every proposed change first"
)
SHUFFLED = " ".join(reversed(BASE.split()))


class NormalizeTest(unittest.TestCase):
    def test_case_punctuation_whitespace_variants_share_hash(self):
        variants = [
            BASE,
            BASE.upper(),
            BASE.lower(),
            BASE.replace(" ", "   "),
            BASE.replace(".", "!").replace(",", ";"),
            "  " + BASE + "\n\n",
            BASE.replace("router", "Router"),
        ]
        hashes = {normalised_hash(v) for v in variants}
        self.assertEqual(len(hashes), 1)

    def test_different_text_different_hash(self):
        self.assertNotEqual(normalised_hash(BASE), normalised_hash(DIFFERENT))

    def test_nfc_normalisation(self):
        # "e" + combining acute vs precomposed "e-acute": same text.
        self.assertEqual(normalize_text("cafe\u0301"),
                         normalize_text("caf\u00e9"))

    def test_punctuation_becomes_space_not_glue(self):
        # Word boundaries survive punctuation removal.
        self.assertEqual(normalize_text("well-known router"),
                         "well known router")


class ShingleJaccardTest(unittest.TestCase):
    def test_shingles_are_five_word_windows(self):
        shingles = word_shingles("one two three four five six seven")
        self.assertEqual(len(shingles), 3)
        self.assertIn("one two three four five", shingles)
        self.assertIn("three four five six seven", shingles)

    def test_short_text_is_one_shingle(self):
        self.assertEqual(word_shingles("only three words"),
                         {"only three words"})
        self.assertEqual(word_shingles(""), set())

    def test_jaccard_near_duplicate_high_different_low(self):
        near = jaccard(word_shingles(BASE), word_shingles(NEAR_ONE_WORD))
        self.assertGreaterEqual(near, 0.80)
        self.assertLess(near, 0.95)  # one changed word: flag, not merge
        diff = jaccard(word_shingles(BASE), word_shingles(DIFFERENT))
        self.assertLess(diff, 0.30)
        self.assertEqual(jaccard(word_shingles(BASE), word_shingles(BASE)), 1.0)

    def test_jaccard_empty_sets(self):
        self.assertEqual(jaccard(set(), set()), 1.0)
        self.assertEqual(jaccard({"a"}, set()), 0.0)


class SimHashTest(unittest.TestCase):
    def test_identical_text_zero_hamming(self):
        self.assertEqual(hamming_distance(simhash64(BASE), simhash64(BASE)), 0)

    def test_near_duplicate_small_hamming(self):
        self.assertLessEqual(
            hamming_distance(simhash64(BASE), simhash64(NEAR_ONE_WORD)), 3)

    def test_different_text_large_hamming(self):
        dist = hamming_distance(simhash64(BASE), simhash64(DIFFERENT))
        self.assertGreater(dist, 3)

    def test_reordered_words_zero_hamming_low_jaccard(self):
        # Same vocabulary, reversed order: SimHash (unigram features)
        # sees the same words; shingle Jaccard collapses.
        self.assertEqual(
            hamming_distance(simhash64(BASE), simhash64(SHUFFLED)), 0)
        self.assertLess(
            jaccard(word_shingles(BASE), word_shingles(SHUFFLED)), 0.80)


class IndexCandidateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="neardup-test-")
        self.dir = Path(self.tmp.name) / "dbs"
        self.lib, self.cont = paths_for(self.dir)
        initialize(self.lib, self.cont)
        self.conn = dual_db.connect(self.lib)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def _store(self, atom_id, content):
        self.conn.execute(
            "INSERT INTO atoms(id, content, content_hash, atom_type,"
            " source_path, source_sha256, run_id, extracted_at,"
            " extractor_version, confidence, norm_hash, status)"
            " VALUES(?, ?, ?, 'text', 's.md', ?, 'r', '2026-12-02T00:00:00Z',"
            " 'extractor/1.1', 1.0, ?, 'active')",
            (atom_id, content, "f" * 64, "a" * 64,
             normalised_hash(content)))
        index_atom(self.conn, atom_id, content)
        self.conn.commit()

    def test_candidates_found_via_index_not_scan(self):
        self._store("atom_base", BASE)
        self._store("atom_diff", DIFFERENT)
        cands = find_candidates(self.conn, "atom_new", NEAR_ONE_WORD)
        ids = [c["atom_id"] for c in cands]
        self.assertIn("atom_base", ids)
        self.assertNotIn("atom_diff", ids)
        base = next(c for c in cands if c["atom_id"] == "atom_base")
        self.assertGreaterEqual(base["jaccard"], 0.80)
        self.assertLessEqual(base["hamming"], 3)

    def test_assess_decisions(self):
        self._store("atom_base", BASE)
        # Identical normalised text (case variant) -> auto-merge.
        decision = assess_near_dup(self.conn, "atom_case", BASE.upper())
        self.assertEqual(decision["decision"], "auto_merge")
        self.assertEqual(decision["candidate"]["atom_id"], "atom_base")
        # One word changed in ~60 -> Jaccard ~0.9 -> needs_review.
        decision = assess_near_dup(self.conn, "atom_near", NEAR_ONE_WORD)
        self.assertEqual(decision["decision"], "needs_review")
        # Genuinely different text -> none.
        decision = assess_near_dup(self.conn, "atom_other", DIFFERENT)
        self.assertEqual(decision["decision"], "none")
        # Same words, reordered -> SimHash flags, Jaccard does not.
        decision = assess_near_dup(self.conn, "atom_shuf", SHUFFLED)
        self.assertEqual(decision["decision"], "needs_review")

    def test_auto_merge_at_jaccard_095(self):
        # 250 distinct words -> 246 shingles; changing one word alters
        # 5 shingles -> Jaccard 241/251 = 0.960 >= 0.95 -> auto-merge.
        words = ["word%03d" % i for i in range(250)]
        long_base = " ".join(words)
        changed = list(words)
        changed[125] = "word125x"
        long_near = " ".join(changed)
        jac = jaccard(word_shingles(long_base), word_shingles(long_near))
        self.assertGreaterEqual(jac, 0.95)
        self._store("atom_long", long_base)
        decision = assess_near_dup(self.conn, "atom_long2", long_near)
        self.assertEqual(decision["decision"], "auto_merge")


if __name__ == "__main__":
    unittest.main()
