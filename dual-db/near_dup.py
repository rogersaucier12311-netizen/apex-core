#!/usr/bin/env python3
"""AGIOS V1 — near-duplicate + conflict detection (F2/F3 follow-on).

Three layers, cheapest first, run at ingest time against the atoms
already in the library. Nothing here ever deletes an atom: the worst
outcome for a new atom is ``needs_review`` status plus a ``related``
link and a ledger event, so a human decides. Auto-merge is reserved
for the very-high-similarity cases where the two records are the same
fact under trivially different text.

Layer (a) — exact: same source + offset. Already handled before this
module is reached: the extractor checkpoints atom ids and the store
dedups by content-hash id (``INSERT OR IGNORE``). This module does not
re-implement it.

Layer (b) — normalised SHA-256: Unicode NFC, case-fold, punctuation
removed (replaced by a space so word boundaries survive), whitespace
collapsed. Two texts that differ only in case, punctuation, or
whitespace have the same normalised hash. That is deterministic
identity, not similarity, so a normalised-hash match auto-merges.

Layer (c) — near-duplicate: 5-word shingles + Jaccard, OR 64-bit
SimHash (word-unigram features) with Hamming distance. Shingles
capture phrasing/order; SimHash captures vocabulary regardless of
order, so the two signals are complementary — a paraphrase that keeps
the words but reorders them scores low on Jaccard and ~0 on Hamming.
Candidates come from SQLite indexes (a shingle index and four 16-bit
SimHash bands, LSH-style), never from an O(N^2) pairwise scan: per
ingested atom the work is one indexed lookup per shingle/band plus a
similarity computation per candidate only.

Thresholds (stated, see ``assess_near_dup``):

* ``AUTO_MERGE_JACCARD = 0.95`` — auto-merge. With 5-word shingles,
  Jaccard >= 0.95 means at most ~1 shingle in 20 differs; for a
  typical 100-word atom (96 shingles) that is <= 4 shingles — a typo
  fix or one clause reworded. Merging loses nothing: the merged row
  stays stored, keeps its own content, and points at the canonical
  atom via ``supersedes`` + an ``alias-of`` link. A human can still
  find both via readback.
* ``FLAG_JACCARD = 0.80`` and ``SIMHASH_HAMMING = 3`` — flag for
  human review (status ``needs_review`` + ``related`` link + ledger
  event). Below 0.95 the similarity is genuinely ambiguous: a
  paraphrase, a correction, or a different claim sharing boilerplate.
  SimHash alone never auto-merges — it is a probabilistic sketch, so
  it flags and Jaccard decides.
* A normalised-hash match auto-merges for the same reason Jaccard
  0.95 does: the normalised texts are identical, so the records are
  the same fact.

Conflict / supersession model (F3), stored in the atoms table and the
links table (see ``dual_db.py``):

* ``status``: ``active`` | ``superseded`` | ``contradicted`` |
  ``needs_review``.
* ``supersedes``: the id this atom corrects or duplicates (set at
  ingest for corrections; set by auto-merge for duplicates).
* ``valid_from`` / ``valid_to``: temporal validity. A correction sets
  the old atom's ``valid_to`` to the new atom's ``extracted_at`` and
  the new atom's ``valid_from`` to its own ``extracted_at``. A merged
  duplicate gets neither: it was never a distinct valid fact, it is
  the same fact twice. A contradicted atom gets ``valid_to`` = the
  time it was disputed.
* Typed links: ``supersedes`` / ``contradicts`` / ``related`` /
  ``alias-of`` (plus the pre-existing free-form relations — the links
  table does not enforce a closed vocabulary, so older relations such
  as ``routes_to`` keep working).

Stdlib only (``hashlib`` / ``re`` / ``unicodedata`` / ``sqlite3``).

Batch 0 (2026-12-08) — ingest-cost fix. The ChatGPT run (544 PDFs ->
4,568 atoms, ~12.5 h cumulative wall time) proved the near-duplicate
check's candidate fan-out is driven by boilerplate shared by nearly
every atom: the print footer ("Take your curiosity further" / "Scan
to get the ChatGPT app", 7,559 hits in the run's scratch text, in
4,464/4,568 atoms), page markers ("N / M", 6,772 lines), and bare
"ChatGPT" / "You" speaker-label lines (1,171 / 1,143). Three changes:

* :func:`clean_for_index` strips exactly those verified boilerplate
  lines before shingling/SimHash. Two forms, both verified: in raw
  scratch text the footer sits on standalone lines ("Take your
  curiosity further" / "Scan to get the ChatGPT app", 7,559 hits
  each; page markers "N / M", 6,772 lines; bare "ChatGPT" / "You"
  speaker-label lines, 1,171 / 1,143) — but in atom content the
  extractor glues them to the surrounding words ("...again.Take your
  curiosity furtherScan to get the ChatGPT app\n1 / 31Move..."), so
  the phrases are also removed as substrings and markers at line
  starts (7,467 footer hits, 7,539 markers, 556 "YouChatGPT" label
  pairs in run_atoms.jsonl; the 48 mid-line "N / M" hits are real
  fractions like "$59 / 20-30 day" and are preserved, as is "Your"
  at content starts). A line-only cleaner is a no-op on atom
  content — proven during this fix when the first fixed run indexed
  the footer shingles anyway. BOUNDARY: cleaning applies ONLY
  to the near-dup indexing text (the shingles and SimHash computed
  in :func:`index_atom` / :func:`find_candidates`). Stored atom
  content is never changed, and the layer-(b) ``norm_hash`` stays
  computed on raw normalised text, so existing DBs keep working
  and exact-match auto-merge is unaffected. :func:`reindex_near_dup`
  in ``dual_db.py`` calls :func:`index_atom`, so re-running it
  picks the new indexing up for atoms already stored.
* :data:`MAX_CANDIDATES` caps the exact-scoring set at 100
  candidates, ranked by shared-shingle count (``GROUP BY`` over the
  shingle index). Exact normalised-hash matches and SimHash-band
  matches are always scored — they are the identity and
  order-insensitive signals, and dropping an exact match would
  break auto-merge correctness — so the cap bounds the
  shingle-ranked portion and the scored set is at most 100 in
  every realistic case.
* :func:`find_candidates` fetches candidate content with a single
  batched ``WHERE id IN (...)`` query instead of one query per
  candidate, and computes each candidate's shingles/SimHash once
  from the fetched row.

``assess_near_dup`` decision semantics are unchanged: same
thresholds (``FLAG_JACCARD`` 0.80, ``AUTO_MERGE_JACCARD`` 0.95,
``SIMHASH_HAMMING`` 3), same best-candidate rule, same return shape.
What changes on boilerplate-heavy corpora is the input to those
rules: footer-driven false flags drop, because atoms no longer look
near-identical just for sharing a footer.
"""

import hashlib
import re
import sqlite3
import unicodedata

__all__ = [
    "SHINGLE_N",
    "FLAG_JACCARD",
    "AUTO_MERGE_JACCARD",
    "SIMHASH_HAMMING",
    "SIMHASH_BITS",
    "SIMHASH_BANDS",
    "MAX_CANDIDATES",
    "normalize_text",
    "normalised_hash",
    "clean_for_index",
    "words_of",
    "word_shingles",
    "jaccard",
    "simhash64",
    "hamming_distance",
    "simhash_bands",
    "index_atom",
    "find_candidates",
    "assess_near_dup",
]

# --- thresholds (see module docstring for the reasoning) -------------------
SHINGLE_N = 5
FLAG_JACCARD = 0.80
AUTO_MERGE_JACCARD = 0.95
SIMHASH_HAMMING = 3
SIMHASH_BITS = 64
SIMHASH_BANDS = 4  # 4 bands x 16 bits; sharing any band -> candidate
# Batch 0 (2026-12-08): cap on the exact-scoring set in
# find_candidates (see module docstring). Only the capped set gets
# exact Jaccard/Hamming computed.
MAX_CANDIDATES = 100


# ---------------------------------------------------------------------------
# Layer (b): normalisation
# ---------------------------------------------------------------------------

_PUNCT_OR_SPACE_RE = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """Normalised form for the layer-(b) hash and for shingling.

    Unicode NFC, case-fold, punctuation removed (each punctuation or
    symbol character becomes a space, so ``well-known`` stays two
    words instead of becoming ``wellknown``), whitespace collapsed to
    single spaces. Diacritics are NOT stripped and compatibility
    characters are NOT folded (no NFKD): the spec lists NFC +
    case-fold + punctuation/whitespace removal, and anything more
    would silently equate texts that differ in meaning.
    """
    text = unicodedata.normalize("NFC", text)
    text = text.casefold()
    chars = []
    for ch in text:
        cat = unicodedata.category(ch)
        if cat.startswith("P") or cat.startswith("S"):
            chars.append(" ")
        else:
            chars.append(ch)
    return _PUNCT_OR_SPACE_RE.sub(" ", "".join(chars)).strip()


def normalised_hash(text: str) -> str:
    """Full SHA-256 hex of :func:`normalize_text` (UTF-8)."""
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def words_of(text: str) -> list:
    """Word list of the normalised text (empty text -> [])."""
    norm = normalize_text(text)
    return norm.split(" ") if norm else []


# ---------------------------------------------------------------------------
# Batch 0: boilerplate stripping for the near-dup INDEX ONLY
# ---------------------------------------------------------------------------

# Print-footer lines from the ChatGPT print/PDF export, verified in
# the 2026-12-05 run's scratch_text/ (7,559 hits each, as standalone
# lines, usually indented). Matched case-insensitively on the
# stripped line. In atom content these NEVER occur as standalone
# lines (0 in run_atoms.jsonl) — see _FOOTER_PHRASE_RE below for
# the form they actually take there.
_BOILERPLATE_LINES = frozenset({
    "take your curiosity further",
    "scan to get the chatgpt app",
})

# Bare speaker-label lines from the same export, verified as
# standalone lines in scratch_text/ (1,171 "ChatGPT" / 1,143 "You").
# Also 0 as standalone lines in atom content — the glued form is
# handled by _TURN_BOUNDARY_RE below.
_SPEAKER_LABEL_LINES = frozenset({"chatgpt", "you"})

# Page markers from the same export, verified as lines that are
# nothing but "N / M" after stripping (6,772 lines in scratch_text/,
# e.g. "1 / 31", often preceded by a form feed on the same line).
# The spaceless form (bare "1/1") is deliberately NOT stripped:
# fractions like "85/12" occur inside real content ("the 85/12/3
# revenue split"), so a bare digits/digits line is not provably a
# marker.
_PAGE_MARKER_RE = re.compile(r"^\d+ / \d+$")

# --- Glued form (what atom content actually looks like) ----------------
# The extractor glues the print layout into the atom text, so the
# boilerplate that is line-based in scratch_text/ arrives glued to
# the surrounding words, e.g.:
#   "...again.Take your curiosity furtherScan to get the ChatGPT app\n
#    1 / 31Move Audit Script..."
# Verified in run_atoms.jsonl (4,568 atoms): the footer phrases occur
# 7,467 times, glued ("furtherScan") in 7,557 cases and NEVER on a
# standalone line, never with a space or newline between the two
# phrases. A line-only cleaner is a no-op on this input (proven by
# the Batch 0 A/B: the first fixed run indexed the footer shingles
# anyway) — so the phrases are removed as substrings wherever they
# occur. They are distinctive enough that they cannot occur in real
# content except as the actual footer.
_FOOTER_PHRASES = (
    "Take your curiosity further",
    "Scan to get the ChatGPT app",
)
_FOOTER_PHRASE_RE = re.compile(
    "|".join(re.escape(p) for p in _FOOTER_PHRASES), re.IGNORECASE)

# Glued turn-boundary label pair ("...correctlyYouChatGPTUnderstood..."):
# the user-turn "You" label immediately followed by the assistant-turn
# "ChatGPT" label. The literal pair cannot occur in real prose (556
# occurrences in run_atoms.jsonl). Lone glued "You" is deliberately
# NOT stripped: the hits are real words ("Your actual strategy",
# "Your intended outcome") — stripping would corrupt content. The
# glued label tokens are unique per atom anyway (e.g. the single
# token "youchatgptunderstood"), so they drive no shingle fan-out;
# removing the pair is SimHash-noise cleanup, not a fan-out fix.
_TURN_BOUNDARY_RE = re.compile("YouChatGPT")

# Page markers at line starts, glued to the following text ("1 / 31Move")
# or alone on the line ("2 / 31"). Verified in run_atoms.jsonl: 7,539
# spaced "N / M" hits, 7,491 at a line start; the 48 mid-line hits are
# ALL real fractions ("$5.00 / 0.03", "4x6 / 24-card", "$59 / 20-30
# day", "8.5 / 10") — so the marker is removed only at a line start
# and only when followed by a non-space character, a newline, or the
# end of text. A marker followed by a space and a word ("3 / 4 cups")
# is preserved as a probable real fraction.
_MARKER_LINE_START_RE = re.compile(
    r"(?m)^[ \t\f]*\d+ / \d+(?=\S|[ \t]*(?:\n|$))")


def clean_for_index(text: str) -> str:
    """Boilerplate-stripped text for near-dup INDEXING ONLY.

    Removes, in order: (1) the print-footer phrases and the glued
    "YouChatGPT" turn-boundary pair, as substrings — this is the
    form they take in atom content, where the extractor glues them
    to the surrounding words; (2) page markers at line starts;
    (3) whole lines that are nothing but a footer line, a page
    marker, or a bare speaker label — the form they take in raw
    scratch text. Kept lines keep their original text; only
    boilerplate is dropped. Removing a glued phrase joins the
    surrounding text, which can create a few boundary shingles from
    content words — never from boilerplate.

    Boundary (see module docstring): this feeds ONLY the shingles
    and SimHash computed in :func:`index_atom` / :func:`find_candidates`.
    It never touches stored atom content, and it never touches the
    layer-(b) ``norm_hash`` (computed on raw normalised text), so
    existing DBs keep working and exact-match auto-merge is
    unaffected. A text that is all boilerplate cleans to ``""``.
    """
    # (1) Glued form: footer phrases + turn-boundary label pair.
    text = _FOOTER_PHRASE_RE.sub("", text)
    text = _TURN_BOUNDARY_RE.sub("", text)
    # (2) Page markers at line starts (glued or standalone).
    text = _MARKER_LINE_START_RE.sub("", text)
    # (3) Standalone-line form (raw scratch text). Blank lines carry
    # no content for shingling, so they are dropped too — this keeps
    # the "all boilerplate cleans to ''" property after the substring
    # passes above leave empty lines behind.
    kept = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        lowered = stripped.casefold()
        if lowered in _BOILERPLATE_LINES:
            continue
        if lowered in _SPEAKER_LABEL_LINES:
            continue
        if _PAGE_MARKER_RE.match(stripped):
            continue
        kept.append(line)
    return "\n".join(kept)


# ---------------------------------------------------------------------------
# Layer (c): shingles, Jaccard, SimHash
# ---------------------------------------------------------------------------

def word_shingles(text: str, n: int = SHINGLE_N) -> set:
    """Set of n-word shingles (joined with a single space).

    A text shorter than ``n`` words yields one shingle: the whole word
    list. That keeps short atoms comparable instead of shingle-less
    (an empty shingle set would make Jaccard undefined).
    """
    words = words_of(text)
    if not words:
        return set()
    if len(words) < n:
        return {" ".join(words)}
    return {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}


def jaccard(a: set, b: set) -> float:
    """Jaccard similarity of two sets. Empty/empty is 1.0 by convention
    (two empty texts are identical); empty/non-empty is 0.0."""
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _feature_hash(feature: str) -> int:
    """64-bit feature hash. MD5 is used as a plain bit mixer, not as a
    security hash — SimHash needs uniform bits, not collision
    resistance, and MD5 is in the stdlib."""
    digest = hashlib.md5(feature.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "little")


def simhash64(text: str) -> int:
    """64-bit SimHash over word-unigram features (each occurrence
    counts once per occurrence, so repeated words weigh more).

    Word unigrams — not shingles — deliberately: shingle SimHash
    would be order-sensitive and would duplicate the Jaccard signal.
    Unigram SimHash is order-insensitive, which is exactly the second
    opinion Jaccard needs (same words, reordered -> Hamming ~0 while
    Jaccard falls).
    """
    weights = [0] * SIMHASH_BITS
    for word in words_of(text):
        h = _feature_hash(word)
        for bit in range(SIMHASH_BITS):
            weights[bit] += 1 if (h >> bit) & 1 else -1
    out = 0
    for bit in range(SIMHASH_BITS):
        if weights[bit] > 0:
            out |= 1 << bit
    return out


def hamming_distance(a: int, b: int) -> int:
    """Hamming distance between two 64-bit SimHashes (unsigned)."""
    return bin(a ^ b).count("1")


def to_sqlite_int(h: int) -> int:
    """Store a 64-bit unsigned hash as a signed SQLite INTEGER.

    SQLite INTEGER is signed 64-bit (max 2**63 - 1); a SimHash above
    that overflows. Two's-complement wrap preserves the bit pattern
    exactly — :func:`from_sqlite_int` restores the unsigned value.
    Band columns never need this (16 bits each).
    """
    return h - (1 << 64) if h >= (1 << 63) else h


def from_sqlite_int(h: int) -> int:
    """Restore the unsigned 64-bit hash stored by :func:`to_sqlite_int`."""
    return h + (1 << 64) if h < 0 else h


def simhash_bands(simhash: int, bands: int = SIMHASH_BANDS) -> tuple:
    """Split a 64-bit SimHash into ``bands`` equal bands (LSH keys).

    Two hashes within Hamming distance ``d`` must agree on at least
    one band when ``bands > d`` — with 4 bands and Hamming <= 3, any
    true near-duplicate shares a band, so band lookup finds every
    candidate the Hamming test would accept (no false negatives from
    the index; false positives are filtered by the exact Hamming
    computation afterwards).
    """
    width = SIMHASH_BITS // bands
    mask = (1 << width) - 1
    return tuple((simhash >> (i * width)) & mask for i in range(bands))


# ---------------------------------------------------------------------------
# SQLite index (library DB: atom_shingles + atom_simhash)
# ---------------------------------------------------------------------------

def index_atom(conn: sqlite3.Connection, atom_id: str, content: str) -> dict:
    """(Re)build the shingle + SimHash index rows for one atom.

    Idempotent: existing rows for the atom are deleted first. Returns
    ``{"shingles": n, "simhash": int}``. The caller owns the
    transaction.

    Batch 0: the shingles and SimHash are computed on
    :func:`clean_for_index` (content), so shared print boilerplate
    no longer makes unrelated atoms look near-identical. Stored
    content and the layer-(b) ``norm_hash`` are untouched.
    """
    cleaned = clean_for_index(content)
    shingles = word_shingles(cleaned)
    sim = simhash64(cleaned)
    bands = simhash_bands(sim)
    conn.execute("DELETE FROM atom_shingles WHERE atom_id = ?", (atom_id,))
    conn.execute("DELETE FROM atom_simhash WHERE atom_id = ?", (atom_id,))
    conn.executemany(
        "INSERT OR IGNORE INTO atom_shingles(atom_id, shingle) VALUES(?, ?)",
        [(atom_id, s) for s in sorted(shingles)])
    conn.execute(
        "INSERT OR REPLACE INTO atom_simhash"
        "(atom_id, simhash, b0, b1, b2, b3) VALUES(?, ?, ?, ?, ?, ?)",
        (atom_id, to_sqlite_int(sim), bands[0], bands[1], bands[2], bands[3]))
    return {"shingles": len(shingles), "simhash": sim}


def find_candidates(conn: sqlite3.Connection, atom_id: str, content: str,
                    norm_hash: str | None = None) -> list:
    """Candidate near-duplicates for one atom, from the indexes only.

    Union of: same normalised hash, atoms sharing >= 1 shingle, atoms
    sharing >= 1 SimHash band. Each candidate carries its exact
    Jaccard and Hamming distance against the (boilerplate-stripped)
    ``content``. Sorted by Jaccard desc, Hamming asc. The atom itself
    is excluded.

    No O(N^2) scan: every candidate arrives through an index lookup.

    Batch 0: (a) shingles/SimHash are computed on
    :func:`clean_for_index` (content) on both sides, so the scores
    compare boilerplate-stripped text; (b) the shingle-derived
    candidates are ranked by shared-shingle count (``GROUP BY`` over
    the shingle index) and the exact-scoring set is capped at
    ``MAX_CANDIDATES`` — exact normalised-hash matches and
    SimHash-band matches are always scored (see module docstring),
    so the cap bounds the shingle-ranked portion and the scored set
    is at most ``MAX_CANDIDATES`` in every realistic case; (c)
    candidate content is fetched with ONE batched ``WHERE id IN
    (...)`` query (chunked at 500 ids) instead of one query per
    candidate, and each candidate's shingles/SimHash are computed
    once from the fetched row.
    """
    if norm_hash is None:
        norm_hash = normalised_hash(content)
    cleaned = clean_for_index(content)
    shingles = word_shingles(cleaned)
    sim = simhash64(cleaned)
    bands = simhash_bands(sim)

    # Priority candidates: always scored (see module docstring).
    cand_ids = set()
    row = conn.execute(
        "SELECT id FROM atoms WHERE norm_hash = ? AND id != ?",
        (norm_hash, atom_id)).fetchall()
    cand_ids.update(r["id"] for r in row)
    rows = conn.execute(
        "SELECT atom_id FROM atom_simhash"
        " WHERE (b0 = ? OR b1 = ? OR b2 = ? OR b3 = ?) AND atom_id != ?",
        (*bands, atom_id)).fetchall()
    cand_ids.update(r["atom_id"] for r in rows)
    priority_count = len(cand_ids)

    # Shingle candidates, ranked by shared-shingle count; fill the
    # exact-scoring set up to MAX_CANDIDATES.
    room = MAX_CANDIDATES - priority_count
    if shingles and room > 0:
        placeholders = ",".join("?" * len(shingles))
        rows = conn.execute(
            "SELECT atom_id, COUNT(*) AS shared FROM atom_shingles"
            " WHERE shingle IN (%s) AND atom_id != ?"
            " GROUP BY atom_id ORDER BY shared DESC" % placeholders,
            (*sorted(shingles), atom_id)).fetchall()
        for r in rows:
            if room <= 0:
                break
            if r["atom_id"] not in cand_ids:
                cand_ids.add(r["atom_id"])
                room -= 1

    # One batched fetch for the whole scored set.
    out = []
    if cand_ids:
        ids = sorted(cand_ids)
        by_id = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            placeholders = ",".join("?" * len(chunk))
            for r in conn.execute(
                    "SELECT id, content, norm_hash FROM atoms"
                    " WHERE id IN (%s)" % placeholders, chunk):
                by_id[r["id"]] = r
        for other_id in ids:
            r = by_id.get(other_id)
            if r is None:
                continue
            other_cleaned = clean_for_index(r["content"])
            other_shingles = word_shingles(other_cleaned)
            out.append({
                "atom_id": other_id,
                "jaccard": jaccard(shingles, other_shingles),
                "hamming": hamming_distance(
                    sim, simhash64(other_cleaned)),
                "same_norm_hash": (r["norm_hash"] == norm_hash),
            })
    out.sort(key=lambda c: (-c["jaccard"], c["hamming"]))
    return out


def assess_near_dup(conn: sqlite3.Connection, atom_id: str, content: str,
                    norm_hash: str | None = None) -> dict:
    """Decide what a new atom's near-duplicate situation is.

    Returns ``{"decision": ..., "candidate": ...|None, "reason": str,
    "candidates": [...]}`` where ``decision`` is one of:

    * ``"none"`` — no candidate at or above the flag thresholds.
    * ``"auto_merge"`` — the best candidate is the same fact:
      identical normalised hash, or Jaccard >= ``AUTO_MERGE_JACCARD``.
      The caller stores the new atom as ``superseded`` by the
      candidate with an ``alias-of`` link.
    * ``"needs_review"`` — a candidate is at or above ``FLAG_JACCARD``
      or within ``SIMHASH_HAMMING``, but below the auto-merge line.
      The caller marks the new atom ``needs_review`` with a ``related``
      link and a ledger event; a human decides.

    Only the best candidate (highest Jaccard, lowest Hamming) is ever
    acted on: one canonical decision per atom, so the ledger stays
    readable and a human reviews one link, not a fan-out.
    """
    candidates = find_candidates(conn, atom_id, content, norm_hash)
    if not candidates:
        return {"decision": "none", "candidate": None,
                "reason": "no indexed candidate", "candidates": []}
    best = candidates[0]
    if best["same_norm_hash"]:
        return {"decision": "auto_merge", "candidate": best,
                "reason": "identical normalised text (case/punctuation/"
                          "whitespace variant of %s)" % best["atom_id"],
                "candidates": candidates}
    if best["jaccard"] >= AUTO_MERGE_JACCARD:
        return {"decision": "auto_merge", "candidate": best,
                "reason": "Jaccard %.3f >= %.2f against %s"
                          % (best["jaccard"], AUTO_MERGE_JACCARD,
                             best["atom_id"]),
                "candidates": candidates}
    # Flag check runs over ALL candidates, not just the best by
    # Jaccard: a candidate can qualify via SimHash (same words,
    # reordered) while another leads on Jaccard.
    flagged = [c for c in candidates
               if c["jaccard"] >= FLAG_JACCARD
               or c["hamming"] <= SIMHASH_HAMMING]
    if flagged:
        flagged.sort(key=lambda c: (-c["jaccard"], c["hamming"]))
        pick = flagged[0]
        return {"decision": "needs_review", "candidate": pick,
                "reason": "Jaccard %.3f, SimHash Hamming %d against %s"
                          % (pick["jaccard"], pick["hamming"],
                             pick["atom_id"]),
                "candidates": candidates}
    return {"decision": "none", "candidate": None,
            "reason": "best candidate Jaccard %.3f, Hamming %d — below "
                      "flag thresholds" % (best["jaccard"], best["hamming"]),
            "candidates": candidates}
