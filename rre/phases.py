"""RRE v2.0 reference data, grounded in the corpus.

Provenance — every structure below comes from one of these sources:

* ``NOTEBOOKLM_TAKEOUT_2026-11-26_EXTRACTION.md`` — the "RRE" note in the
  "master build" notebook (4,981 bytes): 8 phases; 46 files (8 white
  papers; core files 01-28; implementation files 29-38); 45 mathematical
  vectors V1-V45. The same file's "extractor" note: "RRE v2.0 — ULTIMATE
  CHAT LOG EXTRACTION ENGINE", a portable prompt that auto-detects the
  model (Gemini / Claude / ChatGPT / DeepSeek / Llama / Mistral) and
  adapts extraction strategy per model.
* ``AGGREGATED_MASTER_FILE_V1.md`` — L2 §3 row 15 / §4.5.4: "25 XOVEI
  vectors vs 45-vector RRE v2.0 — UNVERIFIED. No complete numbered vector
  inventory found; RRE 0 word-boundary hits in atoms and in `gpt cht 1`."
  Also: RRE 46-vs-36 contradiction; RRE v2.7.0 vs v2.0.0 contradiction;
  DRV-B009: the RRE v2.0 white-paper series (idx 036-044) is
  research-methodology input whose "data sources [are] simulated,
  metrics self-reported, [and the] 'production-ready' claim [is]
  unsupported".

What the corpus does NOT give (recorded here, not silently filled in):

* No V-number -> vector-name mapping. The extraction names 14 vector
  families (see NAMED_VECTOR_FAMILIES) but never says which V-number
  each one is. This module therefore tracks 45 numbered slots (V1-V45)
  and keeps the 14 named families as a separate, unnumbered list. A
  finding may cite a V-slot, a named family, or both — but this module
  never asserts that, say, V7 is Dixon-Coles.
* No enumeration of the 8 white papers. The "RRE" note says "8 white
  papers" and nothing more. The Graph/Tree-of-Thoughts papers listed in
  the source catalogue below are the papers actually collected in the
  "master build" notebook; the corpus never states they ARE the 8.
* No per-phase vector/file assignment. The corpus never says which
  vectors or files belong to which phase, so this module does not invent
  one: a plan carries one coverage set (vectors + files) for the whole
  run, and findings are recorded per vector within a phase.
* No completion rule, confidence scale, or report format. Those are this
  module's decisions; see checklist.py / report.py / README.md.
"""

# ---------------------------------------------------------------------------
# The 8 phases (verbatim from the "RRE" note, "master build" notebook).
# ---------------------------------------------------------------------------
PHASES = [
    {
        "id": 1,
        "name": "Research methodology",
        "purpose": "Fix how the research will be done before any data is touched.",
        "corpus_note": "Phase 1 of 8 in the RRE v2.0 note.",
    },
    {
        "id": 2,
        "name": "Input optimization",
        "purpose": "Prepare and optimise the inputs (sources, prompts, extraction settings).",
        "corpus_note": "Phase 2 of 8 in the RRE v2.0 note.",
    },
    {
        "id": 3,
        "name": "Research plan",
        "purpose": "Write the plan: what will be covered, in what order, with what outputs.",
        "corpus_note": "Phase 3 of 8 in the RRE v2.0 note.",
    },
    {
        "id": 4,
        "name": "Tool/engine development",
        "purpose": "Build or adapt the tools and engines the plan needs.",
        "corpus_note": "Phase 4 of 8 in the RRE v2.0 note.",
    },
    {
        "id": 5,
        "name": "Provenance & continuity",
        "purpose": "Record where every finding came from so the run can be re-checked and resumed.",
        "corpus_note": "Phase 5 of 8 in the RRE v2.0 note.",
    },
    {
        "id": 6,
        "name": "Re-run phases 1-2",
        "purpose": "Run the methodology and input-optimization phases again with what the first pass learned.",
        "corpus_note": (
            "Phase 6 of 8 in the RRE v2.0 note. A re-run presupposes a first "
            "run, so this module requires phases 1 and 2 to be complete "
            "before phase 6 can be completed (a decided rule, not a corpus "
            "statement — see README.md)."
        ),
    },
    {
        "id": 7,
        "name": "Version promotion",
        "purpose": "Promote the run's outputs to a new version (RRE v2.0 -> next).",
        "corpus_note": "Phase 7 of 8 in the RRE v2.0 note.",
    },
    {
        "id": 8,
        "name": "Execution & delivery",
        "purpose": "Execute the plan end to end and deliver the outputs.",
        "corpus_note": "Phase 8 of 8 in the RRE v2.0 note.",
    },
]

PHASE_IDS = [p["id"] for p in PHASES]

# ---------------------------------------------------------------------------
# The 46 files (8 white papers + core 01-28 + implementation 29-38).
# 8 + 28 + 10 = 46.
#
# The eight white-paper titles come from RRE.pdf, which is the NotebookLM
# master prompt (1AaBB2X83X8_tNGfV0HZ5XtZjphXS-V2pmDS47sY19dY) and does
# enumerate them. An earlier revision of this module set all eight to
# None with the note "not enumerated in the corpus"; that was wrong —
# the note is in the corpus and is the primary spec for this phase set.
# Corrected 2026-12-06, AUDIT_REPORT_2026-12-06.md §6 correction 1.
#
# Core titles are from the Apex Strategies FILE-series listing. Entries
# with title None are genuinely silent in the corpus; this module says
# so rather than guessing.
# ---------------------------------------------------------------------------
_CORE_TITLES = {
    "01": "Meta-Research Methodology",
    "02": "Card Identification",
    "03": "Pricing Data Sources",
    "04": "Marketplace Analysis",
    "05": "Sales Strategies",
    "06": "Set Grouping & Bundling",
    "07": "Technology Integration",
    "10": "DARPA/IARPA/CRISPR Logic",
    "11": "Mathematical Decision Router",
    "12": "Visual Authentication",
    "13": None,  # Title truncated in the corpus ("complete, self-contained, one fenced code block").
    "14": "Provisional Grading",
    "15": "Gap Filling Analysis",
    "16": "Master Integration Matrix",
    "17": "Self-Recording Ledger",
    "18": "Complete System Deployment Guide & Master Prompt",
    "19": "Quick Start Implementation Guide",
    "20": "Master Glossary & Index",
    "21": "Hardware & Systems Engineering — Handheld Scanner",
    "22": "Mesh Network & LoRa Infrastructure",
    "23": "Unified Device Production & Deployment",
    "24": "Complete System Integration & Deployment Protocol",
    "26": "Asset-Backed Cryptocurrency & Network Economy",
    "27": "Network Infrastructure & Resource Sharing Program",
    # 08, 09, 25, 28: absent / not named in the corpus.
}

# WP1-WP8, verbatim from RRE.pdf (the NotebookLM master prompt).
_WP_TITLES = {
    1: "Self-Validation",
    2: "Provenance",
    3: "Mathematics",
    4: "Data Integration",
    5: "Future Technology Scanner",
    6: "Social Media Integration",
    7: "Universal Variable Discovery",
    8: "Phase Execution",
}

_IMPL_TITLES = {
    "29": "Python backend",
    "30": "Database schema",
    "31": "ESP32-S3 firmware",
    "32": "Mesh protocol",
    "33": "API key router",
    "34": "APXC smart contract",
    "35": "Web scraper",
    "36": "Mobile app",
    "37": "Admin dashboard",
    "38": "Test suite",
}


def _build_files():
    files = []
    for n in range(1, 9):
        files.append(
            {
                "id": "WP-%d" % n,
                "kind": "white-paper",
                "title": _WP_TITLES[n],
                "note": None,
            }
        )
    for n in range(1, 29):
        key = "%02d" % n
        title = _CORE_TITLES.get(key)
        note = None
        if title is None:
            if key in ("08", "09", "25"):
                note = "Absent from the Apex Strategies notebook FILE series; not named in the corpus."
            elif key == "28":
                note = "In the 01-28 core range but not named in the corpus."
            else:  # "13"
                note = "Title truncated in the corpus; content not identified."
        files.append({"id": key, "kind": "core", "title": title, "note": note})
    for n in range(29, 39):
        key = "%02d" % n
        files.append(
            {"id": key, "kind": "implementation", "title": _IMPL_TITLES[key], "note": None}
        )
    return files


FILES_46 = _build_files()
FILE_IDS = [f["id"] for f in FILES_46]

# ---------------------------------------------------------------------------
# The 45 vectors (V1-V45). Only the count and the V1-V45 range are in the
# corpus. The 14 named families below are named in the "RRE" note with NO
# V-number attached — they are kept unnumbered on purpose.
# ---------------------------------------------------------------------------
VECTORS = ["V%d" % n for n in range(1, 46)]

NAMED_VECTOR_FAMILIES = [
    "Dixon-Coles",
    "EVT",  # extreme value theory
    "Bayesian",
    "TDA",  # topological data analysis
    "sheaf",
    "weighted graph",
    "recursive Bayesian",
    "algebraic topology",
    "differential geometry",
    "Fourier/wavelet",
    "functional analysis",
    "number theory",
    "optimization",
    "control theory",
]

# ---------------------------------------------------------------------------
# Source classes to consult. Grounded in the "master build" notebook's
# source groups (NotebookLM extraction §6): 119 Gemini chat logs; 37 URLs
# + 7 PDFs + 1 YouTube video (research papers / web research); ~18
# hardware sources; ~11 Termux/Android sources; ~10 card/arbitrage/
# business sources. The paper titles are the Graph/Tree-of-Thoughts
# cluster actually collected there — listed as examples, NOT as "the 8
# white papers" (see the note at the top of this file).
# ---------------------------------------------------------------------------
SOURCE_CLASSES = [
    {
        "id": "chat-logs",
        "description": "Chat logs (Gemini/Claude/ChatGPT/DeepSeek/Le Chat/Copilot) — the raw material the RRE v2.0 extraction engine was built to shred.",
        "corpus_ref": "NotebookLM extraction §6: 119 Gemini chat logs in 'master build'.",
    },
    {
        "id": "research-papers",
        "description": "Research papers — the Graph/Tree-of-Thoughts cluster collected in June 2026, e.g. Graph of Thoughts, Tree of Thoughts as a Classical Heuristic Search Problem, Language Agent Tree Search (LATS), GroundedPRM, I-MCTS, Novelty-based Tree-of-Thought Search, Learning the ARTS of Search for Automated Discovery, Learning a Generative Meta-Model of LLM Activations, HyperCLOVA X 32B Think, PRefLexOR.",
        "corpus_ref": "NotebookLM extraction §6 and durable fact 24.",
    },
    {
        "id": "web-research",
        "description": "Web research (URLs, docs, guides) — build/CI references, vendor docs, and domain sources relevant to the topic.",
        "corpus_ref": "NotebookLM extraction §6: 37 URLs in 'master build'.",
    },
    {
        "id": "core-files",
        "description": "Core files 01-28 (FILE series) relevant to the topic.",
        "corpus_ref": "NotebookLM extraction §6 'RRE' note; Apex Strategies FILE series.",
    },
    {
        "id": "implementation-files",
        "description": "Implementation files 29-38 (backend, schema, firmware, mesh protocol, API key router, APXC contract, scraper, mobile app, dashboard, test suite).",
        "corpus_ref": "NotebookLM extraction §6 'RRE' note.",
    },
    {
        "id": "notebooks",
        "description": "NotebookLM notebooks — 'master build' (canonical corpus), plus topic notebooks (Apex Strategies, Card Grading, mobile freelance, Q1Research, 'fuck shit', 'data', meta hackathon).",
        "corpus_ref": "NotebookLM extraction §§1-8.",
    },
    {
        "id": "hardware-docs",
        "description": "Hardware / PC / BIOS / Termux / Android sources where the topic touches devices (Lenovo AIO, Moto G, CH341A, LoRa/ESP32).",
        "corpus_ref": "NotebookLM extraction §6: ~18 hardware + ~11 Termux/Android sources.",
    },
]

# ---------------------------------------------------------------------------
# Validation / parsing helpers.
# ---------------------------------------------------------------------------
CONFIDENCES = ("high", "medium", "low", "unassessed")
CONFIDENCE_RANK = {"unassessed": 0, "low": 1, "medium": 2, "high": 3}


def is_vector(token):
    """True if token is a V-slot (V1-V45) or a named vector family."""
    if not isinstance(token, str):
        return False
    t = token.strip()
    return t in VECTORS or t in NAMED_VECTOR_FAMILIES


def is_file_id(token):
    """True if token is one of the 46 file ids (WP-1..WP-8, 01..38)."""
    return isinstance(token, str) and token.strip() in FILE_IDS


def parse_vector_spec(spec):
    """Parse a vector selection string into an ordered, deduped list.

    Accepts comma-separated items; each item is a V-slot (``V3``), a
    range (``V1-V5``), a named family (``Bayesian``), or ``all``.
    Raises ValueError on anything unknown.
    """
    if spec is None:
        return list(VECTORS)
    out = []
    for raw in str(spec).split(","):
        item = raw.strip()
        if not item:
            continue
        if item.lower() == "all":
            for v in VECTORS:
                if v not in out:
                    out.append(v)
            continue
        if "-" in item and item.upper().startswith("V"):
            lo_s, hi_s = item.split("-", 1)
            try:
                lo = int(lo_s[1:])
                hi = int(hi_s[1:] if hi_s.upper().startswith("V") else hi_s)
            except ValueError:
                raise ValueError("Bad vector range: %r" % item)
            if not (1 <= lo <= hi <= 45):
                raise ValueError("Vector range out of V1-V45: %r" % item)
            for n in range(lo, hi + 1):
                v = "V%d" % n
                if v not in out:
                    out.append(v)
            continue
        if item in VECTORS or item in NAMED_VECTOR_FAMILIES:
            if item not in out:
                out.append(item)
            continue
        raise ValueError(
            "Unknown vector: %r (use V1-V45, a range like V1-V5, or a named family)" % item
        )
    if not out:
        raise ValueError("Empty vector selection")
    return out


def parse_file_spec(spec):
    """Parse a file selection string into an ordered, deduped list.

    Accepts comma-separated items; each item is a file id (``02``,
    ``WP-3``), a range (``01-07``), or one of ``all``, ``white-papers``,
    ``core``, ``implementation``. Raises ValueError on anything unknown.
    """
    if spec is None:
        return list(FILE_IDS)
    out = []

    def _add(fid):
        if fid not in out:
            out.append(fid)

    for raw in str(spec).split(","):
        item = raw.strip()
        if not item:
            continue
        low = item.lower()
        if low == "all":
            for f in FILE_IDS:
                _add(f)
            continue
        group_kinds = {"white-papers": "white-paper", "core": "core",
                       "implementation": "implementation"}
        if low in group_kinds:
            for f in FILES_46:
                if f["kind"] == group_kinds[low]:
                    _add(f["id"])
            continue
        if "-" in item and not item.upper().startswith("WP"):
            lo_s, hi_s = item.split("-", 1)
            try:
                lo = int(lo_s)
                hi = int(hi_s)
            except ValueError:
                raise ValueError("Bad file range: %r" % item)
            if not (1 <= lo <= hi <= 38):
                raise ValueError("File range out of 01-38: %r" % item)
            for n in range(lo, hi + 1):
                _add("%02d" % n)
            continue
        if item in FILE_IDS:
            _add(item)
            continue
        raise ValueError(
            "Unknown file: %r (use WP-1..WP-8, 01..38, a range, or all/core/implementation/white-papers)"
            % item
        )
    if not out:
        raise ValueError("Empty file selection")
    return out
