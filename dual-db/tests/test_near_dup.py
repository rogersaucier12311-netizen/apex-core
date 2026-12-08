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
    MAX_CANDIDATES,
    assess_near_dup,
    clean_for_index,
    find_candidates,
    hamming_distance,
    index_atom,
    jaccard,
    normalised_hash,
    normalize_text,
    simhash64,
    simhash_bands,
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


# ---------------------------------------------------------------------------
# Batch 0 (2026-12-08) tests: clean_for_index, candidate cap, batched
# fetch equivalence against the pre-Batch-0 implementation.
# ---------------------------------------------------------------------------

class CleanForIndexTest(unittest.TestCase):
    def test_footer_lines_stripped(self):
        text = (
            "Some real content here about the router design.\n"
            "         Take your curiosity further\n"
            "         Scan to get the ChatGPT app\n"
            "\n"
            "More real content follows after the footer block.\n")
        cleaned = clean_for_index(text)
        self.assertNotIn("Take your curiosity further", cleaned)
        self.assertNotIn("Scan to get the ChatGPT app", cleaned)
        self.assertIn("Some real content here about the router design.",
                      cleaned)
        self.assertIn("More real content follows after the footer block.",
                      cleaned)

    def test_page_markers_stripped_spaceless_kept(self):
        # Spaced "N / M" lines are verified page markers (6,772 in the
        # ChatGPT run's scratch text); the spaceless form is NOT
        # stripped, because fractions like "85/12" occur in content.
        text = (
            "Real content line one.\n"
            "\x0c   2 / 31\n"
            "Real content line two.\n"
            "1/1\n"
            "the 85/12/3 revenue split was agreed in the meeting\n")
        cleaned = clean_for_index(text)
        self.assertNotIn("2 / 31", cleaned)
        self.assertIn("Real content line one.", cleaned)
        self.assertIn("Real content line two.", cleaned)
        self.assertIn("1/1", cleaned)
        self.assertIn("the 85/12/3 revenue split was agreed in the meeting",
                      cleaned)

    def test_speaker_labels_stripped_only_as_standalone_lines(self):
        text = (
            "You\n"
            "\n"
            "it was already setup correctly\n"
            "ChatGPT\n"
            "\n"
            "Understood. Leave the configuration unchanged.\n"
            "I asked ChatGPT about routers and You know what it said\n")
        cleaned = clean_for_index(text)
        self.assertIn("it was already setup correctly", cleaned)
        self.assertIn("Understood. Leave the configuration unchanged.",
                      cleaned)
        # "ChatGPT" / "You" inside a sentence are real content: kept.
        self.assertIn("I asked ChatGPT about routers and You know what "
                      "it said", cleaned)
        self.assertEqual(
            [ln for ln in cleaned.splitlines()
             if ln.strip() in ("ChatGPT", "You")], [])

    def test_all_boilerplate_cleans_to_empty(self):
        text = ("Take your curiosity further\n"
                "Scan to get the ChatGPT app\n"
                "3 / 31\n"
                "ChatGPT\n"
                "You\n")
        self.assertEqual(clean_for_index(text), "")

    def test_glued_footer_and_marker_stripped(self):
        # The form atom content actually takes: the extractor glues
        # the footer to the surrounding words (verified in
        # run_atoms.jsonl: "furtherScan" in 7,557 cases, never on a
        # standalone line).
        text = (
            "1 / 1Move Audit ScriptImages are still loading. Close print "
            "and try again.Take your curiosity furtherScan to get the "
            "ChatGPT app\n"
            "2 / 31Some real content about the router design here.\n"
            "More real content follows on the next page.")
        cleaned = clean_for_index(text)
        self.assertNotIn("Take your curiosity further", cleaned)
        self.assertNotIn("Scan to get the ChatGPT app", cleaned)
        self.assertNotIn("1 / 1", cleaned)
        self.assertNotIn("2 / 31", cleaned)
        self.assertIn("Move Audit ScriptImages are still loading.", cleaned)
        self.assertIn("Some real content about the router design here.",
                      cleaned)
        self.assertIn("More real content follows on the next page.",
                      cleaned)

    def test_real_fractions_and_your_preserved(self):
        # Mid-line "N / M" hits are real fractions, and glued "Your"
        # is real content ("Your actual strategy") — both verified in
        # run_atoms.jsonl. Neither is stripped.
        text = (
            "Current system level: 8.5 / 10 (engineering execution)\n"
            "Submit PSA Value Plus ($59 / 20-30 day turnaround)\n"
            "app\n25 / 31Your actual strategy is a modular sale")
        cleaned = clean_for_index(text)
        self.assertIn("8.5 / 10", cleaned)
        self.assertIn("$59 / 20-30 day turnaround", cleaned)
        self.assertIn("Your actual strategy is a modular sale", cleaned)
        self.assertNotIn("25 / 31", cleaned)

    def test_glued_turn_boundary_pair_removed(self):
        text = ("it was already setup correctlyYouChatGPTThat is expected "
                "for the device-sharing checkbox.")
        cleaned = clean_for_index(text)
        self.assertNotIn("YouChatGPT", cleaned)
        self.assertIn("it was already setup correctly", cleaned)
        self.assertIn("That is expected for the device-sharing checkbox.",
                      cleaned)

    def test_no_boilerplate_is_identity(self):
        text = "The XOVEI router scores each candidate atom.\nSecond line."
        self.assertEqual(clean_for_index(text), text)

    def test_index_atom_stores_cleaned_shingles_but_raw_content(self):
        # Stored content and norm_hash are untouched by cleaning.
        tmp = tempfile.TemporaryDirectory(prefix="clean-index-test-")
        try:
            d = Path(tmp.name) / "dbs"
            lib, cont = paths_for(d)
            initialize(lib, cont)
            conn = dual_db.connect(lib)
            content = ("quantum lattice annealing schedules improve "
                       "convergence rates steadily\n"
                       "Take your curiosity further\n"
                       "Scan to get the ChatGPT app\n")
            conn.execute(
                "INSERT INTO atoms(id, content, content_hash, atom_type,"
                " source_path, source_sha256, run_id, extracted_at,"
                " extractor_version, confidence, norm_hash, status)"
                " VALUES(?, ?, ?, 'text', 's.md', ?, 'r',"
                " '2026-12-02T00:00:00Z', 'extractor/1.1', 1.0, ?,"
                " 'active')",
                ("atom_clean", content, "f" * 64, "a" * 64,
                 normalised_hash(content)))
            index_atom(conn, "atom_clean", content)
            conn.commit()
            stored = conn.execute(
                "SELECT content, norm_hash FROM atoms WHERE id = ?",
                ("atom_clean",)).fetchone()
            self.assertEqual(stored["content"], content)
            self.assertEqual(stored["norm_hash"],
                             normalised_hash(content))
            shingles = {r["shingle"] for r in conn.execute(
                "SELECT shingle FROM atom_shingles"
                " WHERE atom_id = ?", ("atom_clean",))}
            self.assertNotIn("take your curiosity further scan", shingles)
            self.assertIn("quantum lattice annealing schedules improve",
                          shingles)
            conn.close()
        finally:
            tmp.cleanup()


def _old_index_atom(conn, atom_id, content):
    """Pre-Batch-0 index_atom: shingles + SimHash on the RAW content."""
    shingles = word_shingles(content)
    sim = simhash64(content)
    bands = simhash_bands(sim)
    conn.execute("DELETE FROM atom_shingles WHERE atom_id = ?", (atom_id,))
    conn.execute("DELETE FROM atom_simhash WHERE atom_id = ?", (atom_id,))
    conn.executemany(
        "INSERT OR IGNORE INTO atom_shingles(atom_id, shingle) VALUES(?, ?)",
        [(atom_id, s) for s in sorted(shingles)])
    conn.execute(
        "INSERT OR REPLACE INTO atom_simhash"
        "(atom_id, simhash, b0, b1, b2, b3) VALUES(?, ?, ?, ?, ?, ?)",
        (atom_id, near_dup.to_sqlite_int(sim), bands[0], bands[1],
         bands[2], bands[3]))
    return {"shingles": len(shingles), "simhash": sim}


def _old_find_candidates(conn, atom_id, content, norm_hash=None):
    """Pre-Batch-0 find_candidates: raw-text scoring, no cap, one
    SELECT per candidate. Kept here so the equivalence test compares
    the new implementation against the old behaviour on a fixture
    where cleaning and the cap are no-ops."""
    if norm_hash is None:
        norm_hash = normalised_hash(content)
    cand_ids = set()
    row = conn.execute(
        "SELECT id FROM atoms WHERE norm_hash = ? AND id != ?",
        (norm_hash, atom_id)).fetchall()
    cand_ids.update(r["id"] for r in row)
    shingles = word_shingles(content)
    if shingles:
        placeholders = ",".join("?" * len(shingles))
        rows = conn.execute(
            "SELECT DISTINCT atom_id FROM atom_shingles WHERE shingle IN (%s)"
            " AND atom_id != ?" % placeholders,
            (*sorted(shingles), atom_id)).fetchall()
        cand_ids.update(r["atom_id"] for r in rows)
    sim = simhash64(content)
    bands = simhash_bands(sim)
    rows = conn.execute(
        "SELECT atom_id FROM atom_simhash"
        " WHERE (b0 = ? OR b1 = ? OR b2 = ? OR b3 = ?) AND atom_id != ?",
        (*bands, atom_id)).fetchall()
    cand_ids.update(r["atom_id"] for r in rows)
    out = []
    for other_id in cand_ids:
        r = conn.execute(
            "SELECT content, norm_hash FROM atoms WHERE id = ?",
            (other_id,)).fetchone()
        if r is None:
            continue
        other_shingles = word_shingles(r["content"])
        out.append({
            "atom_id": other_id,
            "jaccard": jaccard(shingles, other_shingles),
            "hamming": hamming_distance(sim, simhash64(r["content"])),
            "same_norm_hash": (r["norm_hash"] == norm_hash),
        })
    out.sort(key=lambda c: (-c["jaccard"], c["hamming"]))
    return out


def _old_assess_near_dup(conn, atom_id, content, norm_hash=None):
    """Pre-Batch-0 assess_near_dup: same thresholds / best-candidate
    rule as the current one, over _old_find_candidates."""
    candidates = _old_find_candidates(conn, atom_id, content, norm_hash)
    if not candidates:
        return {"decision": "none", "candidate": None,
                "reason": "no indexed candidate", "candidates": []}
    best = candidates[0]
    if best["same_norm_hash"]:
        return {"decision": "auto_merge", "candidate": best,
                "reason": "identical normalised text",
                "candidates": candidates}
    if best["jaccard"] >= near_dup.AUTO_MERGE_JACCARD:
        return {"decision": "auto_merge", "candidate": best,
                "reason": "Jaccard %.3f" % best["jaccard"],
                "candidates": candidates}
    flagged = [c for c in candidates
               if c["jaccard"] >= near_dup.FLAG_JACCARD
               or c["hamming"] <= near_dup.SIMHASH_HAMMING]
    if flagged:
        flagged.sort(key=lambda c: (-c["jaccard"], c["hamming"]))
        pick = flagged[0]
        return {"decision": "needs_review", "candidate": pick,
                "reason": "Jaccard %.3f, Hamming %d"
                          % (pick["jaccard"], pick["hamming"]),
                "candidates": candidates}
    return {"decision": "none", "candidate": None,
            "reason": "below flag thresholds", "candidates": candidates}


class CandidateCapTest(unittest.TestCase):
    def _build_cap_fixture(self, n=150):
        """n atoms sharing exactly one 5-word shingle with the query
        and no SimHash band / norm-hash overlap, so the only
        candidate source is the shingle index and the cap must bind.
        Band collisions are checked in-test (SimHash is
        deterministic); a colliding atom is rebuilt with a salt word
        until it is clean."""
        query = " ".join(
            ["alpha", "beta", "gamma", "delta", "epsilon"]
            + ["queryword%02d" % i for i in range(40)])
        qbands = set(simhash_bands(simhash64(clean_for_index(query))))
        atoms = []
        salt = 0
        for i in range(n):
            for _try in range(50):
                words = (["alpha", "beta", "gamma", "delta", "epsilon"]
                         + ["atom%03dword%02d" % (i, j)
                            for j in range(40)])
                if salt:
                    words.append("salt%d" % salt)
                text = " ".join(words)
                if not (set(simhash_bands(
                        simhash64(clean_for_index(text)))) & qbands):
                    break
                salt += 1
            else:
                self.fail("could not build a band-clean cap atom")
            atoms.append(("atom_cap%03d" % i, text))
        return query, atoms

    def test_more_than_100_shingle_sharers_scores_at_most_100(self):
        tmp = tempfile.TemporaryDirectory(prefix="cap-test-")
        try:
            d = Path(tmp.name) / "dbs"
            lib, cont = paths_for(d)
            initialize(lib, cont)
            conn = dual_db.connect(lib)
            query, atoms = self._build_cap_fixture()
            for atom_id, content in atoms:
                conn.execute(
                    "INSERT INTO atoms(id, content, content_hash,"
                    " atom_type, source_path, source_sha256, run_id,"
                    " extracted_at, extractor_version, confidence,"
                    " norm_hash, status)"
                    " VALUES(?, ?, ?, 'text', 's.md', ?, 'r',"
                    " '2026-12-02T00:00:00Z', 'extractor/1.1', 1.0, ?,"
                    " 'active')",
                    (atom_id, content, "f" * 64, "a" * 64,
                     normalised_hash(content)))
                index_atom(conn, atom_id, content)
            conn.commit()
            cands = find_candidates(conn, "atom_new", query)
            # 150 atoms share a shingle; the cap binds exactly.
            self.assertEqual(len(cands), MAX_CANDIDATES)
            self.assertTrue({c["atom_id"] for c in cands}
                            <= {a for a, _ in atoms})
            conn.close()
        finally:
            tmp.cleanup()


class BatchedFetchEquivalenceTest(unittest.TestCase):
    """On a fixture with no boilerplate and < 100 candidates, the new
    implementation (cleaning + cap + batched fetch) must return the
    same candidates, scores, and decisions as the pre-Batch-0 code:
    cleaning and the cap are no-ops there, so any difference would be
    a regression in the fetch refactor itself."""

    # No boilerplate anywhere in this fixture: no footer lines, no
    # page markers, no bare speaker-label lines.
    FIXTURE = [
        ("atom_base", BASE),
        ("atom_near", NEAR_ONE_WORD),
        ("atom_diff", DIFFERENT),
        ("atom_shuf", SHUFFLED),
    ]
    PROBES = [
        ("probe_case", BASE.upper()),       # identical norm hash
        ("probe_near", NEAR_ONE_WORD),      # Jaccard ~0.9 -> flag
        ("probe_diff", DIFFERENT),          # genuinely different
        ("probe_shuf", SHUFFLED),           # same words, reordered
        ("probe_other",
         "Garden soil preparation begins with compost and mulch and "
         "watering schedules for the tomato beds every morning before "
         "the summer heat arrives in the vegetable garden plots."),
    ]

    def _db_with(self, index_fn):
        tmp = tempfile.TemporaryDirectory(prefix="equiv-test-")
        d = Path(tmp.name) / "dbs"
        lib, cont = paths_for(d)
        initialize(lib, cont)
        conn = dual_db.connect(lib)
        for atom_id, content in self.FIXTURE:
            conn.execute(
                "INSERT INTO atoms(id, content, content_hash, atom_type,"
                " source_path, source_sha256, run_id, extracted_at,"
                " extractor_version, confidence, norm_hash, status)"
                " VALUES(?, ?, ?, 'text', 's.md', ?, 'r',"
                " '2026-12-02T00:00:00Z', 'extractor/1.1', 1.0, ?,"
                " 'active')",
                (atom_id, content, "f" * 64, "a" * 64,
                 normalised_hash(content)))
            index_fn(conn, atom_id, content)
        conn.commit()
        return tmp, conn

    def test_same_decisions_and_scores_as_old_code(self):
        tmp_old, conn_old = self._db_with(_old_index_atom)
        tmp_new, conn_new = self._db_with(index_atom)
        try:
            for probe_id, probe_text in self.PROBES:
                old_cands = _old_find_candidates(
                    conn_old, probe_id, probe_text)
                new_cands = find_candidates(
                    conn_new, probe_id, probe_text)
                norm = lambda cs: sorted(
                    (c["atom_id"], round(c["jaccard"], 9),
                     c["hamming"], c["same_norm_hash"]) for c in cs)
                self.assertEqual(norm(new_cands), norm(old_cands),
                                 msg=probe_id)
                old_dec = _old_assess_near_dup(
                    conn_old, probe_id, probe_text)
                new_dec = assess_near_dup(
                    conn_new, probe_id, probe_text)
                self.assertEqual(new_dec["decision"], old_dec["decision"],
                                 msg=probe_id)
                if old_dec["candidate"] is None:
                    self.assertIsNone(new_dec["candidate"], msg=probe_id)
                else:
                    self.assertEqual(
                        new_dec["candidate"]["atom_id"],
                        old_dec["candidate"]["atom_id"], msg=probe_id)
                    self.assertAlmostEqual(
                        new_dec["candidate"]["jaccard"],
                        old_dec["candidate"]["jaccard"], msg=probe_id)
                    self.assertEqual(
                        new_dec["candidate"]["hamming"],
                        old_dec["candidate"]["hamming"], msg=probe_id)
        finally:
            conn_old.close()
            conn_new.close()
            tmp_old.cleanup()
            tmp_new.cleanup()

    def test_boilerplate_only_pair_flagged_before_not_after_glued(self):
        """Same behaviour change in the glued form atom content
        actually takes (8 pages: old Jaccard 0.824, Hamming 1 ->
        needs_review; new Jaccard 0.000 -> none)."""
        def mk_glued(real, pages=8):
            parts = [real]
            for p in range(1, pages + 1):
                parts.append("Take your curiosity furtherScan to get the "
                             "ChatGPT app\n%d / %d" % (p, pages))
            return "".join(parts)
        atom_a = mk_glued("tiny real text here ok")
        probe_b = mk_glued("sourdough starter hydration ratios")
        tmp_old, conn_old = self._db_with(_old_index_atom)
        tmp_new, conn_new = self._db_with(index_atom)
        try:
            for conn, index_fn in ((conn_old, _old_index_atom),
                                   (conn_new, index_atom)):
                conn.execute(
                    "INSERT INTO atoms(id, content, content_hash,"
                    " atom_type, source_path, source_sha256, run_id,"
                    " extracted_at, extractor_version, confidence,"
                    " norm_hash, status)"
                    " VALUES(?, ?, ?, 'text', 's.md', ?, 'r',"
                    " '2026-12-02T00:00:00Z', 'extractor/1.1', 1.0, ?,"
                    " 'active')",
                    ("atom_boiler", atom_a, "f" * 64, "a" * 64,
                     normalised_hash(atom_a)))
                index_fn(conn, "atom_boiler", atom_a)
                conn.commit()
            old_dec = _old_assess_near_dup(
                conn_old, "probe_boiler", probe_b)
            new_dec = assess_near_dup(
                conn_new, "probe_boiler", probe_b)
            self.assertEqual(old_dec["decision"], "needs_review")
            self.assertEqual(new_dec["decision"], "none")
            self.assertEqual(new_dec["candidates"], [])
        finally:
            conn_old.close()
            conn_new.close()
            tmp_old.cleanup()
            tmp_new.cleanup()

    def test_boilerplate_only_pair_flagged_before_not_after(self):
        """Two atoms sharing nothing but repeated print boilerplate:
        the old code flags them (Jaccard 0.800 on the 6-page footer);
        the new code says none (Jaccard 0.000 after cleaning). This
        is the expected behaviour change, not a regression."""
        footer = ("Take your curiosity further\n"
                  "Scan to get the ChatGPT app\n")
        def mk(real):
            parts = [real]
            for p in range(1, 7):
                parts += [footer.rstrip("\n"), "%d / 6" % p, "ChatGPT"]
            return "\n".join(parts)
        atom_a = mk("tiny real text here ok")
        probe_b = mk("sourdough starter hydration ratios")
        tmp_old, conn_old = self._db_with(_old_index_atom)
        tmp_new, conn_new = self._db_with(index_atom)
        try:
            for conn, index_fn in ((conn_old, _old_index_atom),
                                   (conn_new, index_atom)):
                conn.execute(
                    "INSERT INTO atoms(id, content, content_hash,"
                    " atom_type, source_path, source_sha256, run_id,"
                    " extracted_at, extractor_version, confidence,"
                    " norm_hash, status)"
                    " VALUES(?, ?, ?, 'text', 's.md', ?, 'r',"
                    " '2026-12-02T00:00:00Z', 'extractor/1.1', 1.0, ?,"
                    " 'active')",
                    ("atom_boiler", atom_a, "f" * 64, "a" * 64,
                     normalised_hash(atom_a)))
                index_fn(conn, "atom_boiler", atom_a)
                conn.commit()
            old_dec = _old_assess_near_dup(
                conn_old, "probe_boiler", probe_b)
            new_dec = assess_near_dup(
                conn_new, "probe_boiler", probe_b)
            self.assertEqual(old_dec["decision"], "needs_review")
            self.assertEqual(new_dec["decision"], "none")
            self.assertEqual(new_dec["candidates"], [])
        finally:
            conn_old.close()
            conn_new.close()
            tmp_old.cleanup()
            tmp_new.cleanup()
