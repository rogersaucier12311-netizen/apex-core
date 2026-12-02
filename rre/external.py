"""External prior art for RRE v2.0, and where it disagrees with the corpus.

Every entry below was retrieved from the public web on 2026-12-02 (see
``url`` + ``retrieved``). Nothing here is invented: summaries paraphrase
the cited page, and the ``corpus_relation`` verdict is this module's
judgement, stated as such.

Corpus relations:
* ``agrees``    — the external source corroborates a corpus position.
* ``disagrees`` — the external source contradicts a corpus position
  (or the corpus contradicts established external practice). Each such
  case is spelled out in DISAGREEMENTS, and the README carries the
  same list. The module follows the CORPUS structure and records the
  external position as a gap/future option — it does not silently
  adopt the external position.
* ``fills-gap`` — the corpus is silent and the external source supplies
  a rule this module adopts (by analogy where noted).

Dual-database atom attestation is kept separately in
``atom_attestations.json`` (generated 2026-12-02 by direct extraction
from ``~/workspace/agios-drive-inventory/work/atoms.jsonl``): 39 atoms
match case-insensitive "recursive research", all in bucket
``00_CORE_LOGIC``; the acronym "RRE" itself has 0 word-boundary hits
in either atom file. See load_atom_attestations().
"""

import json
from pathlib import Path

RETRIEVED = "2026-12-02"

EXTERNAL_PRIOR_ART = [
    {
        "id": "storm",
        "name": "STORM — Synthesis of Topic Outlines through Retrieval and Multi-perspective Question Asking",
        "kind": "recursive-research pattern",
        "url": "https://arxiv.org/html/2402.14207v1",
        "citation": "Shao et al., NAACL 2024, arXiv:2402.14207",
        "retrieved": RETRIEVED,
        "summary": (
            "Pre-writing research system: discovers diverse perspectives on a topic, "
            "simulates multi-turn conversations in which writers holding those perspectives "
            "ask questions of a retrieval-grounded expert, and curates the results into an "
            "outline. Built on two hypotheses: diverse perspectives lead to varied questions, "
            "and in-depth questions require iterative research."
        ),
        "corpus_relation": "disagrees",
        "note": (
            "STORM recurses: follow-up questions arise from answers, and the loop runs "
            "until the outline is covered. RRE v2.0 recurses exactly once (phase 6 re-runs "
            "phases 1-2). See disagreement D1."
        ),
    },
    {
        "id": "deep-research-loop",
        "name": "Deep-research agent pattern (plan-execute-reflect loop)",
        "kind": "recursive-research pattern",
        "url": "https://llmbook.icsgen-ai.org/part-6-agentic-ai/module-29-specialized-agents/section-29.3.html",
        "citation": "Deep Research Agents, §29.3 (OpenAI Deep Research / Gemini Deep Research pattern, Feb 2025)",
        "retrieved": RETRIEVED,
        "summary": (
            "Plan, search, synthesize, reflect — as a loop, not a pipeline. A planner "
            "decomposes the question into sub-questions, the executor retrieves and reads "
            "sources per sub-question, and a reflection step scores coverage and proposes "
            "new sub-questions for whatever remains. The loop repeats until coverage "
            "crosses a threshold or a budget (search calls / wall-clock) is exhausted; "
            "both stopping conditions are needed."
        ),
        "corpus_relation": "disagrees",
        "note": (
            "Stopping rule differs from RRE: coverage threshold + budget, vs RRE's fixed "
            "46 files / 45 vectors. Also, replanning is continuous, not a single phase-6 "
            "re-run. See disagreements D1 and D2."
        ),
    },
    {
        "id": "tree-of-thoughts",
        "name": "Tree of Thoughts (ToT)",
        "kind": "recursive-research pattern",
        "url": "http://arxiv.org/abs/2305.10601",
        "citation": "Yao et al., NeurIPS 2023, arXiv:2305.10601",
        "retrieved": RETRIEVED,
        "summary": (
            "Generalises chain-of-thought: problem solving as search over a tree of "
            "coherent intermediate 'thoughts', with self-evaluation of states and "
            "lookahead/backtracking (BFS/DFS). GPT-4 Game-of-24 success 4% (CoT) -> 74% (ToT)."
        ),
        "corpus_relation": "agrees",
        "note": (
            "Corroborates the corpus: ToT is in the Graph/Tree-of-Thoughts cluster the "
            "'master build' notebook collected in June 2026. Branching + backtracking is "
            "real published method, not a corpus invention. RRE's own recursion is "
            "narrower (one re-run); ToT is the broader pattern RRE does not implement."
        ),
    },
    {
        "id": "graph-of-thoughts",
        "name": "Graph of Thoughts (GoT)",
        "kind": "recursive-research pattern",
        "url": "https://export.arxiv.org/abs/2308.09687",
        "citation": "Besta et al., AAAI 2024, arXiv:2308.09687",
        "retrieved": RETRIEVED,
        "summary": (
            "Models LLM-generated information as an arbitrary graph: thoughts are "
            "vertices, edges are dependencies. Enables aggregating arbitrary thoughts, "
            "distilling networks of thoughts, and feedback loops; generalises CoT and ToT. "
            "Sorting quality +62% over ToT at >31% lower cost in the paper's evaluation."
        ),
        "corpus_relation": "agrees",
        "note": (
            "Corroborates the corpus the same way ToT does: GoT is in the collected "
            "paper cluster. Its aggregation operation (vertices with several incoming "
            "edges) is the closest external analogue to RRE's synthesis step, but the "
            "corpus never states that RRE implements GoT — and neither does this module."
        ),
    },
    {
        "id": "prisma-2020",
        "name": "PRISMA 2020 statement (27-item reporting checklist)",
        "kind": "research-methodology tooling",
        "url": "https://editverse.com/prisma-2020-guidelines-complete-checklist-for-systematic-reviews/",
        "citation": "Page et al., BMJ 2021;372:n71",
        "retrieved": RETRIEVED,
        "summary": (
            "27-item checklist for REPORTING systematic reviews (not for running them): "
            "explicit objectives, inclusion/exclusion criteria (item 5), full search "
            "strategy for every source (item 7), selection process (item 8), flow diagram "
            "counting records identified -> included, registration/protocol items "
            "(24a-24c), certainty assessment (items 15, 22), and data/code availability "
            "(item 27). Protocol registration (e.g. PROSPERO) is standard practice."
        ),
        "corpus_relation": "disagrees",
        "note": (
            "RRE has no pre-registered protocol, no inclusion/exclusion criteria, and no "
            "flow accounting of sources considered vs included — all three are standard "
            "external practice. RRE's plan phase (phase 3) is the natural home for them, "
            "and this module's plan records scope verbatim; writing eligibility criteria "
            "into scope is recommended in the README. See disagreement D2."
        ),
    },
    {
        "id": "grade",
        "name": "GRADE certainty-of-evidence framework",
        "kind": "research-methodology tooling",
        "url": "https://casrai.org/dictionary/term/grade-evidence-rating",
        "citation": "GRADE Working Group (from 2000); used by Cochrane, WHO, guideline developers",
        "retrieved": RETRIEVED,
        "summary": (
            "Rates the certainty of a BODY of evidence per outcome as High, Moderate, Low, "
            "or Very Low. Starts from study design (randomised starts High, observational "
            "starts Low) and downgrades for risk of bias, inconsistency, indirectness, "
            "imprecision, publication bias; upgrades for large effect, dose-response, or "
            "plausible confounding working against the effect."
        ),
        "corpus_relation": "fills-gap",
        "note": (
            "The corpus specifies no confidence scale; this module's per-finding "
            "high/medium/low/unassessed scale parallels GRADE's labels ONLY. It is NOT "
            "GRADE: GRADE rates a body of evidence per outcome with downgrade domains, "
            "while this module rates single findings with no downgrade rules. Do not cite "
            "an RRE report's confidence column as a GRADE rating. See disagreement D3."
        ),
    },
    {
        "id": "gawande-checklist",
        "name": "The Checklist Manifesto (Gawande, 2009)",
        "kind": "checklist-runner pattern",
        "url": "https://grahammann.net/book-notes/the-checklist-manifesto-atul-gawande",
        "citation": "Atul Gawande, The Checklist Manifesto (2009)",
        "retrieved": RETRIEVED,
        "summary": (
            "Good checklists are short (5-9 'killer items' — steps both critical and "
            "commonly missed), run at defined pause points, and are either READ-DO "
            "(read then do, recipe-style) or DO-CONFIRM (do from expertise, then pause "
            "and confirm nothing was missed) — one type per checklist, never blended. "
            "Checklists fix ineptitude (not applying what is known), not ignorance. "
            "Later evidence tempers the claim: a 2014 Ontario study found no mortality "
            "improvement from mandated checklist use — adoption and culture do the work, "
            "not the paper."
        ),
        "corpus_relation": "agrees",
        "note": (
            "This module's design follows Gawande: the only BLOCKING gate is one killer "
            "item per phase (at least one finding), enforced by the tool at the "
            "completion pause point. The 45-vector coverage list is a DO-CONFIRM "
            "reference reported in the output, not a blocking gate — a 45 x 8 blocking "
            "checklist would be unusable, exactly Gawande's failure mode. The Ontario "
            "caveat is why the gate is enforced in code rather than left to discipline."
        ),
    },
    {
        "id": "prov-o",
        "name": "W3C PROV (PROV-DM / PROV-O provenance model)",
        "kind": "research-methodology tooling",
        "url": "https://www.w3.org/blog/2012/the-prov-ontology-an-update/",
        "citation": "W3C Recommendation, April 2013 (PROV-DM, PROV-O, PROV-N)",
        "retrieved": RETRIEVED,
        "summary": (
            "Domain-agnostic provenance model built on three classes — Entity (a thing "
            "provenance is recorded for), Activity (something occurring over time that "
            "acts on entities), Agent (bears responsibility) — and seven core relations "
            "including wasGeneratedBy, used, wasDerivedFrom, wasAttributedTo, "
            "wasAssociatedWith, actedOnBehalfOf, wasInformedBy."
        ),
        "corpus_relation": "fills-gap",
        "note": (
            "RRE phase 5 names 'provenance & continuity' but gives no model. PROV-O "
            "supplies one by analogy: a finding is an Entity, recording it is an "
            "Activity, its `source` field is a wasDerivedFrom edge, `recorded_at` is the "
            "activity timestamp. This module implements the analogy in flat JSON, not a "
            "full PROV-O graph. See disagreement D5."
        ),
    },
    {
        "id": "semver",
        "name": "Semantic Versioning 2.0.0 (SemVer)",
        "kind": "research-methodology tooling",
        "url": "https://semver.org/spec/v2.0.0-rc.2.html",
        "citation": "Semantic Versioning 2.0.0, semver.org",
        "retrieved": RETRIEVED,
        "summary": (
            "Version numbers MAJOR.MINOR.PATCH: MAJOR for backwards-incompatible changes, "
            "MINOR for backwards-compatible additions, PATCH for backwards-compatible bug "
            "fixes; a released version's contents must never be modified — changes ship "
            "as a new version. Major version zero (0.y.z) is for initial development."
        ),
        "corpus_relation": "fills-gap",
        "note": (
            "RRE phase 7 ('version promotion') states no numbering rule. SemVer fills "
            "the gap BY ANALOGY (it versions software APIs, not research outputs): a "
            "breaking methodology change promotes MAJOR, new coverage promotes MINOR, "
            "corrections promote PATCH. This module records the RRE version on the plan "
            "but does not auto-bump it — promotion is a human decision. See D6."
        ),
    },
]

EXTERNAL_IDS = [e["id"] for e in EXTERNAL_PRIOR_ART]
RELATIONS = ("agrees", "disagrees", "fills-gap")

# ---------------------------------------------------------------------------
# Where corpus and external sources disagree — stated explicitly.
# Each entry names both positions and what this module does about it.
# ---------------------------------------------------------------------------
DISAGREEMENTS = [
    {
        "id": "D1",
        "title": "Recursion shape: one fixed re-run vs iterate-until-covered",
        "corpus_position": (
            "RRE v2.0 phase 6 re-runs phases 1-2 exactly once; the 8-phase sequence "
            "is otherwise linear."
        ),
        "external_position": (
            "STORM asks follow-up questions until the outline is covered; the "
            "deep-research loop replans after every reflection step until coverage "
            "crosses a threshold or the budget runs out. Recursion is open-ended, "
            "not a single scheduled re-run."
        ),
        "external_refs": ["storm", "deep-research-loop"],
        "resolution": (
            "Module keeps the corpus shape (phase 6 gate: phases 1-2 must be complete "
            "first). The external pattern is recorded here and in the report as an "
            "open design question, not adopted: adopting it would change the phase "
            "structure the corpus specifies."
        ),
    },
    {
        "id": "D2",
        "title": "Stopping rule: fixed counts vs eligibility criteria + coverage threshold",
        "corpus_position": (
            "A run is complete when its 46 files and 45 vectors are covered — "
            "completeness is a fixed count."
        ),
        "external_position": (
            "PRISMA 2020 requires pre-stated inclusion/exclusion criteria and a flow "
            "diagram accounting for every record (identified -> included); deep-research "
            "systems stop on a coverage threshold or a budget. Completeness is a "
            "judgement against stated criteria, not a count."
        ),
        "external_refs": ["prisma-2020", "deep-research-loop"],
        "resolution": (
            "Module keeps fixed-count coverage as the plan default, but surfaces "
            "uncovered vectors/files as explicit gaps in the report, and the plan's "
            "scope field is the place to write eligibility criteria. A future RRE "
            "revision could add PRISMA-style inclusion/exclusion lists to the plan; "
            "this module does not invent them."
        ),
    },
    {
        "id": "D3",
        "title": "Confidence: no scale in the corpus vs GRADE's body-of-evidence rating",
        "corpus_position": "RRE specifies no confidence scale at all.",
        "external_position": (
            "GRADE rates certainty of a body of evidence per outcome (High / Moderate / "
            "Low / Very Low) with explicit downgrade domains (risk of bias, "
            "inconsistency, indirectness, imprecision, publication bias)."
        ),
        "external_refs": ["grade"],
        "resolution": (
            "Module uses a per-finding high/medium/low/unassessed scale whose labels "
            "parallel GRADE's but whose unit is a single finding, not a body of "
            "evidence, and which has no downgrade rules. Reports must not be cited as "
            "GRADE ratings. If a GRADE-style rating is ever wanted, it belongs in a "
            "separate per-outcome assessment, not in this scale."
        ),
    },
    {
        "id": "D4",
        "title": "Checklist length: exhaustive tracking vs 5-9 killer items",
        "corpus_position": (
            "RRE is exhaustive by definition: 45 vectors x 8 phases of tracking."
        ),
        "external_position": (
            "Gawande: a usable checklist has 5-9 killer items and runs in 60-90 seconds "
            "at a defined pause point; long checklists get shortcut and skipped. A "
            "2014 Ontario study found mandated checklist use alone did not improve "
            "outcomes — adoption does the work, not the document."
        ),
        "external_refs": ["gawande-checklist"],
        "resolution": (
            "Resolved by design, not by picking a side: the only BLOCKING gate is one "
            "killer item per phase (at least one finding), enforced in code at the "
            "completion pause point. The 45-vector list is a reported reference, not a "
            "gate. The corpus's exhaustiveness is preserved as coverage reporting; "
            "Gawande's usability rule is preserved as the gate."
        ),
    },
    {
        "id": "D5",
        "title": "Provenance: a named phase vs a formal model",
        "corpus_position": (
            "RRE phase 5 is 'provenance & continuity' — a phase name with no stated model."
        ),
        "external_position": (
            "W3C PROV-O is a formal model: Entity / Activity / Agent with relations "
            "such as wasDerivedFrom, wasAttributedTo, wasGeneratedBy."
        ),
        "external_refs": ["prov-o"],
        "resolution": (
            "Gap filled by analogy only: a finding is an Entity, its `source` field is "
            "a wasDerivedFrom edge, `recorded_at` is the activity time. The module "
            "stores flat JSON, not a PROV-O graph, and says so. A PROV-O export is a "
            "possible later addition, not claimed here."
        ),
    },
    {
        "id": "D6",
        "title": "Version promotion: no numbering rule vs SemVer",
        "corpus_position": "RRE phase 7 is 'version promotion' with no numbering rule.",
        "external_position": (
            "SemVer: MAJOR for breaking changes, MINOR for compatible additions, PATCH "
            "for bug fixes; released versions are immutable."
        ),
        "external_refs": ["semver"],
        "resolution": (
            "Gap filled by analogy: breaking methodology change -> MAJOR, new coverage "
            "-> MINOR, corrections -> PATCH. SemVer versions software APIs, so the "
            "analogy is flagged, not asserted as a standard. The module records the "
            "version but never auto-bumps it."
        ),
    },
]


def parse_external_spec(spec):
    """Parse an external prior-art selection into a list of entry ids.

    ``None`` or ``"all"`` -> every entry; ``"none"`` -> empty list;
    otherwise a comma-separated list of entry ids. Raises ValueError on
    anything unknown.
    """
    if spec is None:
        return list(EXTERNAL_IDS)
    if isinstance(spec, (list, tuple)):
        out = list(spec)
        for e in out:
            if e not in EXTERNAL_IDS:
                raise ValueError("Unknown external prior art: %r" % e)
        return out
    text = str(spec).strip()
    if text.lower() == "all":
        return list(EXTERNAL_IDS)
    if text.lower() == "none":
        return []
    out = []
    for raw in text.split(","):
        item = raw.strip()
        if not item:
            continue
        if item not in EXTERNAL_IDS:
            raise ValueError(
                "Unknown external prior art: %r (use one of %s, 'all', or 'none')"
                % (item, ", ".join(EXTERNAL_IDS))
            )
        if item not in out:
            out.append(item)
    return out


def entries_by_id(ids):
    """Return the catalogue entries for the given ids, in catalogue order."""
    wanted = set(ids)
    return [e for e in EXTERNAL_PRIOR_ART if e["id"] in wanted]


def disagreements_for(ids):
    """Disagreements touching any of the given external entry ids."""
    wanted = set(ids)
    return [d for d in DISAGREEMENTS if wanted & set(d["external_refs"])]


# ---------------------------------------------------------------------------
# Dual-database atom attestation (generated extraction, not hand-typed).
# ---------------------------------------------------------------------------
def load_atom_attestations():
    """Load atom_attestations.json (39 atoms, generated 2026-12-02)."""
    path = Path(__file__).resolve().parent / "atom_attestations.json"
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def atom_attestation_summary():
    """One-paragraph summary of what the dual-DB atoms attest (and don't)."""
    data = load_atom_attestations()
    counts = data["counts"]
    return (
        "Dual-DB atoms (atoms.jsonl, 6,701 atoms, checked 2026-12-02): "
        "%d atoms match case-insensitive 'recursive research', all in bucket "
        "00_CORE_LOGIC across %d source files; %d name the engine explicitly "
        "('(Recursive Research Engine)'). Most quote the same Section 2 passage "
        "with different surrounding text — one attested passage captured %d times, "
        "not %d independent attestations. The acronym 'RRE' itself has 0 "
        "word-boundary hits in either atom file (atoms.jsonl, atoms_AUG18.jsonl), "
        "corroborating the master file (L2 §3 row 15)."
        % (
            counts["hits"],
            len(counts["source_files"]),
            counts["naming_engine_explicitly"],
            counts["hits"],
            counts["hits"],
        )
    )
