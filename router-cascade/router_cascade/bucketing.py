#!/usr/bin/env python3
"""BM25 semantic bucketing over exemplar phrases (C2).

Per bucket, 5-20 human-curated exemplar phrases (seeded below from the
18 build-map buckets — ``02_XOVEI_ROUTER_BUILD_MAP.md`` — and the
keyword sets in ``xovei_scoring.BUCKETS``). A query is scored against
the exemplars with SQLite FTS5 ``bm25()`` (``tokenize='porter
unicode61'`` — the same engine ``dual-db`` already uses for atom
search), and combined with the existing keyword affinity::

    combined = 0.7 * bm25_norm + 0.3 * keyword_hit

where ``bm25_norm`` is 1.0 for the best-matching bucket and decays as
``1 / (1 + (bm25_bucket - bm25_best))`` (FTS5 ``bm25()`` is negative,
more negative = better). Buckets with no BM25 match get
``bm25_norm = 0``.

Which path fires is logged on every routing (``bucketing_path``):
  "bm25"    — FTS5 returned at least one exemplar match;
  "keyword" — no BM25 match, but at least one bucket has keyword hits;
  "fallback"— neither; the atom goes to UNCLASSIFIED_BUT_INDEXED.

The keyword path stays as a fallback, and when it fires the bucket is
scored with the pure keyword affinity — exactly the v1.0
``xovei_scoring.route_atom`` arithmetic — so a BM25 miss cannot make a
strong keyword match unroutable. (If the 0.7/0.3 blend were applied
with ``bm25_norm = 0``, a 3-keyword hit would score 0.3 and abstain;
the blend only applies when BM25 actually fired.) Consequence, stated
honestly: a BM25-only match with no keyword overlap tops out at
combined 0.7, which bands as REVIEW (0.57), not ROUTE_PROPOSAL —
semantic-only evidence is held for a human/approval, while
BM25+keyword evidence routes. Seeded exemplars deliberately contain
their bucket keywords, so exemplar queries route.

Exemplars are versioned (``EXEMPLAR_VERSION``) and stored in SQLite
with the FTS5 external-content pattern (content table + sync
triggers + ``rebuild`` command, as in ``dual-db``). Query text is
tokenised to ``[a-z0-9]+`` and each term double-quoted and OR-joined
before it reaches MATCH — user text is never string-concatenated into
FTS syntax (FTS injection, see E3).
"""

import os
import re
import sqlite3
import sys
from pathlib import Path

# Import pattern shared with calibration/cli.py: the scorer lives in the
# sibling xovei-router/ directory, imported read-only, never modified.
_HERE = Path(__file__).resolve().parent
_APEX = _HERE.parent.parent
_XOVEI_DIR = _APEX / "xovei-router"
if str(_XOVEI_DIR) not in sys.path:
    sys.path.insert(0, str(_XOVEI_DIR))

import xovei_scoring as _xs  # noqa: E402

EXEMPLAR_VERSION = "router-cascade-exemplars/1.0"
BM25_WEIGHT = 0.7
KEYWORD_WEIGHT = 0.3
FALLBACK_BUCKET = _xs.FALLBACK_BUCKET

_WORD_RE = re.compile(r"[a-z0-9]+")

# Small stopword list for the MATCH query only (keyword affinity in
# xovei_scoring is unaffected — no bucket keyword is a stopword).
# Without this, "the"/"and"/"in" match exemplars in every bucket and
# drown the content terms: a paraphrase query ranked ATOMIC_LIBRARY
# above DATABASE on stopwords alone before this list was added.
STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "of", "to", "in", "on", "for",
    "with", "by", "at", "from", "is", "are", "was", "were", "be",
    "been", "it", "its", "this", "that", "these", "those", "how",
    "what", "when", "where", "why", "which", "who", "do", "does",
    "did", "can", "could", "should", "would", "i", "we", "you",
    "he", "she", "they", "them", "his", "her", "their", "our",
    "my", "me", "us", "as", "if", "then", "than", "so", "but",
    "not", "no", "yes", "into", "about", "over", "under", "after",
    "before", "between", "through", "during", "each", "all", "any",
    "some", "such", "only", "own", "same", "too", "very",
})


# 10 exemplar phrases per bucket (17 scored buckets; the fallback bucket
# has none — it is never a scored target). Phrases are written from the
# build map's bucket purposes and the scorer's keyword sets; most contain
# at least one of their bucket's keywords, so seeded queries also hit
# the keyword path and route rather than merely reviewing.
SEED_EXEMPLARS = {
    "DOCS": (
        "architecture specification document",
        "user guide and manual",
        "whitepaper describing the system design",
        "handbook for operators",
        "documentation for the module",
        "readme file explaining setup",
        "build manual and reference guide",
        "design document and specification",
        "technical guide to the system",
        "spec sheet and user manual",
    ),
    "DATABASE": (
        "sqlite database schema design",
        "query the atom table",
        "manifest of stored records",
        "graph database of linked atoms",
        "persistence layer for the store",
        "database provenance and integrity check",
        "table schema migration plan",
        "query results from the database",
        "stored records and their provenance",
        "sqlite file with atom tables",
    ),
    "CODE": (
        "python script for the pipeline",
        "implement the function in code",
        "command line interface tool",
        "api server endpoint",
        "module configuration file",
        "code review of the implementation",
        "write a cli command",
        "server process and config",
        "function implementation in python",
        "source code module",
    ),
    "SECURITY": (
        "security approval gate",
        "policy compliance check",
        "credential and secret handling",
        "permission required for access",
        "integrity check on the ledger",
        "approval before execution",
        "risk assessment for the action",
        "gate that blocks unsafe operations",
        "secret rotation policy",
        "compliance review of the workflow",
    ),
    "DECISION_ENGINE": (
        "decision to buy watch or pass",
        "build or pass decision",
        "content decision for the video",
        "should we build this now",
        "buy pass or watch the market",
        "decision engine recommendation",
        "content plan decision",
        "evaluate and decide the next step",
        "watch list decision",
        "pass on this opportunity",
    ),
    "XOVEI_ROUTER": (
        "router scoring and bucketing",
        "route the atom to a bucket",
        "xovei router score",
        "vevo routing decision",
        "eigenvalue routing score",
        "scoring formula for routing",
        "bucket assignment for the atom",
        "route this input to the right engine",
        "router weights and thresholds",
        "xovei score calculation",
    ),
    "PROMPT_ENGINE": (
        "prompt template for the model",
        "instruction for the language model",
        "simulation prompt",
        "handoff prompt for the next agent",
        "llm instruction template",
        "model prompt engineering",
        "template for agent instructions",
        "prompt for the simulation run",
        "write instructions for the model",
        "handoff instructions",
    ),
    "CONTINUITY": (
        "continuity of memory across chats",
        "recovery of prior state",
        "lineage of the atom",
        "version history of the document",
        "state recovery after restart",
        "memory log of past decisions",
        "continuity log and lineage",
        "restore state from history",
        "version control of the record",
        "history of changes",
    ),
    "ARBITRAGE_ENGINE": (
        "arbitrage spread opportunity",
        "resale margin on the market",
        "price difference arbitrage",
        "market opportunity scan",
        "profit from the price spread",
        "resale price comparison",
        "arbitrage opportunity in the market",
        "margin calculation for resale",
        "find the price gap",
        "market spread analysis",
    ),
    "REVENUE_ENGINE": (
        "revenue from product licensing",
        "monetization tiers and pricing",
        "subscription revenue model",
        "license sale for the module",
        "product pricing tiers",
        "revenue engine and sales",
        "licensing terms for the product",
        "monetization plan",
        "subscription pricing",
        "sell the product license",
    ),
    "INTAKE_REFINERY": (
        "intake from dropbox",
        "ingest and normalize files",
        "dedupe duplicate atoms",
        "sort the intake queue",
        "normalize the incoming data",
        "ingest files from dropbox",
        "deduplication of records",
        "refinery intake sorting",
        "intake pipeline normalization",
        "sort and dedupe the intake",
    ),
    "TRIADE": (
        "triade manager coordinator",
        "agent role assignment",
        "coordinator for the triad",
        "manager agent oversight",
        "triad of agents working together",
        "role of the coordinator agent",
        "agent manager and roles",
        "triade coordination",
        "assign roles to agents",
        "manager coordinating the agents",
    ),
    "APPRAISAL_ENGINE": (
        "appraisal of the card photo",
        "comparable sales for the item",
        "confidence in the appraisal",
        "card appraisal with comparables",
        "photo appraisal of the collectible",
        "item value appraisal",
        "resale value estimate",
        "appraisal confidence score",
        "compare against similar items",
        "card photo and appraisal",
    ),
    "ATOMIC_LIBRARY": (
        "atomic library of reusable units",
        "extract atoms from the file",
        "reusable atomic unit",
        "atom extraction pipeline",
        "library of atoms",
        "atomic unit definition",
        "extract and store atoms",
        "reusable library entries",
        "atom unit from the text",
        "atomic library index",
    ),
    "VEVO": (
        "vevo optimization of value",
        "vector calculus optimization",
        "optimize the value function",
        "vevo value optimization",
        "vector optimization routine",
        "value maximization with vevo",
        "optimize using vector calculus",
        "vevo optimization pass",
        "value vector optimization",
        "calculus based optimization",
    ),
    "VORTEX": (
        "vortex refinement loop",
        "recursive feedback refinement",
        "replay the simulation",
        "refine through feedback loops",
        "recursive refinement cycle",
        "vortex simulation replay",
        "feedback loop refinement",
        "simulate and refine",
        "recursive loop with feedback",
        "refinement vortex",
    ),
    "AGIOS": (
        "agios canonical doctrine",
        "apex master authority",
        "agios system overview",
        "canonical agios architecture",
        "apex umbrella system",
        "master doctrine of agios",
        "agios authority and governance",
        "apex canonical system",
        "umbrella project agios",
        "agios master plan",
    ),
}


def connect(db_path):
    """Connection factory: WAL, synchronous FULL, FTS5 exemplar store."""
    directory = os.path.dirname(os.path.abspath(db_path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS exemplars (
               bucket TEXT NOT NULL,
               phrase TEXT NOT NULL,
               UNIQUE(bucket, phrase)
           )""")
    conn.execute(
        """CREATE VIRTUAL TABLE IF NOT EXISTS exemplars_fts USING fts5(
               phrase, content='exemplars', content_rowid='rowid',
               tokenize='porter unicode61')""")
    conn.execute(
        """CREATE TRIGGER IF NOT EXISTS exemplars_ai AFTER INSERT ON exemplars
           BEGIN
             INSERT INTO exemplars_fts(rowid, phrase)
             VALUES (new.rowid, new.phrase);
           END""")
    conn.execute(
        """CREATE TRIGGER IF NOT EXISTS exemplars_ad AFTER DELETE ON exemplars
           BEGIN
             INSERT INTO exemplars_fts(exemplars_fts, rowid, phrase)
             VALUES ('delete', old.rowid, old.phrase);
           END""")
    conn.execute(
        """CREATE TRIGGER IF NOT EXISTS exemplars_au AFTER UPDATE ON exemplars
           BEGIN
             INSERT INTO exemplars_fts(exemplars_fts, rowid, phrase)
             VALUES ('delete', old.rowid, old.phrase);
             INSERT INTO exemplars_fts(rowid, phrase)
             VALUES (new.rowid, new.phrase);
           END""")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS schema_meta (
               key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
    conn.execute(
        "INSERT OR REPLACE INTO schema_meta(key, value) VALUES(?, ?)",
        ("exemplar_version", EXEMPLAR_VERSION))
    conn.commit()
    return conn


def rebuild_fts(conn):
    """Repair the FTS index after bulk loads (E3 pattern)."""
    conn.execute("INSERT INTO exemplars_fts(exemplars_fts) VALUES('rebuild')")
    conn.commit()


def seed_exemplars(db_path, exemplars=None, force=False):
    """Seed the exemplar store. Returns (inserted, skipped).

    Idempotent by default: already-present (bucket, phrase) pairs are
    skipped. ``force=True`` clears the store first (re-seed after an
    exemplar-version bump).
    """
    source = exemplars if exemplars is not None else SEED_EXEMPLARS
    conn = connect(db_path)
    try:
        if force:
            conn.execute("DELETE FROM exemplars")
        inserted = 0
        skipped = 0
        for bucket, phrases in source.items():
            for phrase in phrases:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO exemplars(bucket, phrase) "
                    "VALUES(?, ?)", (bucket, phrase))
                if cur.rowcount:
                    inserted += 1
                else:
                    skipped += 1
        conn.commit()
        return inserted, skipped
    finally:
        conn.close()


def exemplar_counts(db_path):
    """{bucket: phrase count} for the store."""
    conn = connect(db_path)
    try:
        return {row["bucket"]: row["n"] for row in conn.execute(
            "SELECT bucket, COUNT(*) AS n FROM exemplars GROUP BY bucket")}
    finally:
        conn.close()


def _match_query(text):
    """Tokenise query text into a safe FTS5 MATCH expression.

    Terms are lower-cased ``[a-z0-9]+`` tokens, stopwords dropped,
    de-duplicated, each double-quoted and OR-joined. Returns "" when
    there are no terms.
    """
    terms = []
    for token in _WORD_RE.findall(text.lower()):
        if token in STOPWORDS:
            continue
        quoted = '"%s"' % token
        if quoted not in terms:
            terms.append(quoted)
    return " OR ".join(terms)


def bm25_scores(db_path, text):
    """Best (lowest) FTS5 bm25 per bucket for ``text``.

    Returns {bucket: bm25} for buckets with at least one exemplar
    match; empty dict when nothing matches. bm25 is negative —
    more negative = better match.
    """
    query = _match_query(text)
    if not query:
        return {}
    conn = connect(db_path)
    try:
        # bm25() cannot be used inside an aggregate (MIN) in FTS5, so
        # fetch per-row scores and take the best (lowest) per bucket in
        # Python.
        rows = conn.execute(
            "SELECT e.bucket AS bucket, bm25(exemplars_fts) AS score "
            "FROM exemplars_fts JOIN exemplars e "
            "ON e.rowid = exemplars_fts.rowid "
            "WHERE exemplars_fts MATCH ?",
            (query,)).fetchall()
        best = {}
        for row in rows:
            bucket = row["bucket"]
            if bucket not in best or row["score"] < best[bucket]:
                best[bucket] = row["score"]
        return best
    finally:
        conn.close()


def combined_scores(db_path, text):
    """Per-bucket (bm25, bm25_norm, keyword_hit, combined, path_inputs).

    ``path`` is decided from the inputs: "bm25" when any bucket has a
    BM25 match, else "keyword" when any bucket has a keyword hit, else
    "fallback". ``combined`` is the 0.7/0.3 blend when BM25 fired;
    when it did not, ``combined`` is the pure keyword affinity (the
    v1.0 keyword path, unchanged).
    """
    bm25 = bm25_scores(db_path, text)
    fired_bm25 = bool(bm25)
    best = min(bm25.values()) if bm25 else None
    out = {}
    any_keyword = False
    for name, _keywords in _xs.BUCKETS:
        if name == FALLBACK_BUCKET:
            continue
        keyword_hit = _xs.bucket_affinity(text, name)
        if keyword_hit > 0:
            any_keyword = True
        if name in bm25:
            bm25_norm = 1.0 / (1.0 + (bm25[name] - best))
            combined = BM25_WEIGHT * bm25_norm + KEYWORD_WEIGHT * keyword_hit
        else:
            bm25_norm = 0.0
            combined = keyword_hit  # keyword path, v1.0 arithmetic
        out[name] = {
            "bm25": bm25.get(name),
            "bm25_norm": round(bm25_norm, 6),
            "keyword_hit": round(keyword_hit, 6),
            "combined": round(combined, 6),
        }
    if fired_bm25:
        path = "bm25"
    elif any_keyword:
        path = "keyword"
    else:
        path = "fallback"
    return out, path


def route_atom(text, db_path, profile="balanced"):
    """Route one atom's text to a build-map bucket (BM25 + keyword).

    Same decision shape as ``xovei_scoring.route_atom`` plus
    ``bucketing_path`` and per-bucket ``bm25`` / ``bm25_norm`` /
    ``keyword_hit`` / ``combined`` in the top-5 ranking. Buckets are
    scored as candidates with capability_match = combined (BM25 path)
    or keyword affinity (keyword path), remaining factors neutral by
    design (buckets are files, not executors), risk 0.0 — exactly the
    v1.0 bucket design. Advisory only; authorization is always None.
    """
    scores, path = combined_scores(db_path, text)
    scored = []
    for index, (name, _keywords) in enumerate(_xs.BUCKETS):
        if name == FALLBACK_BUCKET:
            continue
        candidate = _xs.RouteCandidate(
            name=name,
            capability_match=scores[name]["combined"],
            performance=_xs.NEUTRAL,
            risk=0.0,
            health=_xs.NEUTRAL,
            availability=_xs.NEUTRAL,
            track_record=_xs.NEUTRAL,
            available=True,
            policy_allowed=True,
            dependencies_ready=True,
        )
        record = _xs.score(candidate, profile)
        record["bucket_index"] = index
        scored.append(record)
    ranked = sorted(scored, key=lambda r: (-r["score"], r["bucket_index"]))
    best = ranked[0]
    decision = {
        "formula": _xs.FORMULA_VERSION,
        "bucketing": EXEMPLAR_VERSION,
        "bucketing_path": path,
        "profile": profile,
        "score_semantics": _xs.SCORE_SEMANTICS,
        "authorization": None,
        "text_preview": text[:120],
        "ranking": [
            {"bucket": r["candidate"], "score": r["score"],
             "affinity": r["factors"]["capability_match"],
             "bm25": scores[r["candidate"]]["bm25"],
             "bm25_norm": scores[r["candidate"]]["bm25_norm"],
             "keyword_hit": scores[r["candidate"]]["keyword_hit"],
             "combined": scores[r["candidate"]]["combined"],
             "decision": r["decision"]} for r in ranked[:5]
        ],
    }
    neutral_note = ("bucket factors neutral by design (performance/health/"
                    "availability/track_record 0.5, risk 0.0 — buckets are "
                    "files, not executors)")
    if best["decision"] == "ABSTAIN":
        decision["decision"] = "ABSTAIN"
        decision["bucket"] = FALLBACK_BUCKET
        decision["score"] = best["score"]
        decision["best_bucket"] = best["candidate"]
        decision["reasons"] = best["reasons"] + [
            neutral_note,
            "bucketing path %s; no bucket reached the review threshold; "
            "indexed as %s for later routing, decoding, or human review"
            % (path, FALLBACK_BUCKET)]
    else:
        decision["decision"] = best["decision"]
        decision["bucket"] = best["candidate"]
        decision["score"] = best["score"]
        decision["reasons"] = best["reasons"] + [
            neutral_note,
            "bucketing path %s (combined = 0.7*bm25_norm + 0.3*keyword_hit"
            "%s)" % (path, "; keyword affinity used directly" if path == "keyword" else "")]
        decision["factors"] = best["factors"]
        decision["contributions"] = best["contributions"]
        decision["defaults_applied"] = best["defaults_applied"]
    return decision
