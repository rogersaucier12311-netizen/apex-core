#!/usr/bin/env python3
"""AGIOS V1 — near-duplicate + conflict detection (F2/F3), one-store copy.

Identical rules and thresholds to ``dual-db/near_dup.py`` (same
normalisation, same shingles/Jaccard, same 64-bit SimHash, same
auto-merge / flag lines). This file is the one-store module's own
copy so ``one-store/`` is standalone and never imports ``dual-db/``;
the only intentional difference is :func:`simhash64`, which is
faster (see its docstring) and bit-identical — proven by
``tests/test_parity.py`` against the dual-db implementation.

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
    "normalize_text",
    "normalised_hash",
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

    Implementation note (one-store only; output bit-identical to the
    dual-db version): the dual-db loop adds +1/-1 per word per bit,
    i.e. ``weights[bit] = S[bit] - (N - S[bit]) = 2*S[bit] - N`` where
    ``S[bit]`` is the number of word occurrences with that bit set
    and ``N`` the total word count. This version counts occurrences
    once per distinct word (``Counter``) and iterates only the set
    bits of each feature hash, then applies ``2*S[bit] > N`` — the
    same comparison, exact integer arithmetic, no float anywhere.
    Measured ~2.6x faster than the naive loop on the 7,615-atom
    corpus (17 s vs ~45 s); equality against the dual-db
    implementation is proven by ``tests/test_parity.py`` on a
    300-atom sample of the real corpus.
    """
    from collections import Counter
    counts = Counter(words_of(text))
    set_counts = [0] * SIMHASH_BITS
    total = 0
    for word, c in counts.items():
        h = _feature_hash(word)
        total += c
        while h:
            lsb = h & -h
            set_counts[lsb.bit_length() - 1] += c
            h ^= lsb
    out = 0
    for bit in range(SIMHASH_BITS):
        if 2 * set_counts[bit] > total:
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
    """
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
        (atom_id, to_sqlite_int(sim), bands[0], bands[1], bands[2], bands[3]))
    return {"shingles": len(shingles), "simhash": sim}


def find_candidates(conn: sqlite3.Connection, atom_id: str, content: str,
                    norm_hash: str | None = None) -> list:
    """Candidate near-duplicates for one atom, from the indexes only.

    Union of: same normalised hash, atoms sharing >= 1 shingle, atoms
    sharing >= 1 SimHash band. Each candidate carries its exact
    Jaccard and Hamming distance against ``content``. Sorted by
    Jaccard desc, Hamming asc. The atom itself is excluded.

    No O(N^2) scan: every candidate arrives through an index lookup.

    One-store implementation note: unlike the dual-db version, this
    does NOT recompute each candidate's shingles/SimHash from its
    content (that re-runs ``simhash64`` per candidate and is the
    bulk-load bottleneck at 7,615 atoms — measured: the naive path
    had not finished the corpus in 4 minutes). Jaccard is computed
    from COUNTS (|A ∩ B| via one GROUP BY over the shared shingles,
    |B| via one GROUP BY over the candidate ids) and Hamming from
    the stored SimHash — the same values ``index_atom`` stored, so
    the scores are identical. Proven identical by
    ``tests/test_parity.py`` (same candidates, same scores, same
    decisions on a shared fixture store).
    """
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
    if not cand_ids:
        return []

    # Jaccard via COUNTS, not by fetching every candidate's shingle
    # set: |A ∩ B| comes from one GROUP BY over the shared shingles,
    # |B| from one GROUP BY over the candidate ids, and
    # |A ∪ B| = |A| + |B| − |A ∩ B|. Same Jaccard formula, same
    # result — fetching full shingle sets for every candidate was the
    # bulk-load bottleneck (a common 5-word shingle can match hundreds
    # of atoms, each with ~200 shingles). Hamming comes from the
    # stored SimHash (one batched query). Candidates with no index
    # rows (ingested before the F2 tables existed) fall back to
    # computing from content, exactly as the dual-db version does.
    ids = sorted(cand_ids)
    placeholders = ",".join("?" * len(ids))
    shared: dict[str, int] = {}
    if shingles:
        sh_placeholders = ",".join("?" * len(shingles))
        for r in conn.execute(
                "SELECT atom_id, COUNT(*) AS n FROM atom_shingles"
                " WHERE shingle IN (%s) AND atom_id IN (%s)"
                " GROUP BY atom_id" % (sh_placeholders, placeholders),
                (*sorted(shingles), *ids)).fetchall():
            shared[r["atom_id"]] = r["n"]
    sizes = {r["atom_id"]: r["n"] for r in conn.execute(
        "SELECT atom_id, COUNT(*) AS n FROM atom_shingles"
        " WHERE atom_id IN (%s) GROUP BY atom_id" % placeholders,
        ids).fetchall()}
    stored_simhash = {
        r["atom_id"]: from_sqlite_int(r["simhash"]) for r in conn.execute(
            "SELECT atom_id, simhash FROM atom_simhash"
            " WHERE atom_id IN (%s)" % placeholders, ids).fetchall()}
    stored_norm = {
        r["id"]: r["norm_hash"] for r in conn.execute(
            "SELECT id, norm_hash FROM atoms WHERE id IN (%s)"
            % placeholders, ids).fetchall()}

    out = []
    for other_id in ids:
        inter = shared.get(other_id, 0)
        other_size = sizes.get(other_id)
        other_sim = stored_simhash.get(other_id)
        if other_size is None and other_sim is None:
            # No index rows (pre-F2 atom): fall back to content.
            r = conn.execute(
                "SELECT content, norm_hash FROM atoms WHERE id = ?",
                (other_id,)).fetchone()
            if r is None:
                continue
            other_shingles = word_shingles(r["content"])
            other_sim = simhash64(r["content"])
            other_norm = r["norm_hash"]
            jac = jaccard(shingles, other_shingles)
        else:
            other_norm = stored_norm.get(other_id)
            if not shingles and not other_size:
                jac = 1.0
            elif not shingles or not other_size:
                jac = 0.0
            else:
                jac = inter / (len(shingles) + other_size - inter)
        out.append({
            "atom_id": other_id,
            "jaccard": jac,
            "hamming": hamming_distance(sim, other_sim),
            "same_norm_hash": (other_norm == norm_hash),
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
