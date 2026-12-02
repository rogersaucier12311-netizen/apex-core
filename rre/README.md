# rre — Recursive Research Engine v2.0 (executable tool)

**Status: IMPLEMENTED.** Stdlib-only Python. Tests:
`python3 -m unittest discover -s tests` (from this directory) — **79/79 pass**.

RRE is the deep/exhaustive research methodology behind the AGIOS build:
given a topic, run 8 phases over 46 files and 45 mathematical vectors,
recording where every finding came from, and deliver a report that shows
its gaps instead of hiding them. This module is the *tooling* for that
methodology — a plan generator, a checklist runner with a completion
gate, and a report writer — not the methodology itself, and not a
research result.

Every run draws on **both** the corpus **and** external prior art: the
plan records which external sources it consults (default: all 9, see
below), and every report carries a "Corpus vs external — disagreements"
section. A plan generated with `--external none` says so in its JSON
and its report — corpus-only is an explicit, recorded choice, never a
silent default.

## What the corpus specifies (grounded)

Sources read before building:

- `~/workspace/agios-drive-inventory/NOTEBOOKLM_TAKEOUT_2026-11-26_EXTRACTION.md`
  — the "RRE" note in the "master build" NotebookLM notebook, and the
  "extractor" note in the same notebook.
- `~/workspace/agios-drive-inventory/AGGREGATED_MASTER_FILE_V1.md`
  — L2 §3 row 15 / §4.5.4, DRV-B009, DRV-B012 S-02, and the
  contradiction lists.

What the corpus specifies, as implemented:

| Item | Corpus statement | Where |
| --- | --- | --- |
| 8 phases | Research methodology; input optimization; research plan; tool/engine development; provenance & continuity; re-run phases 1–2; version promotion; execution & delivery | `phases.py: PHASES` |
| 46 files | 8 white papers + core files 01–28 + implementation files 29–38 (8+28+10=46) | `phases.py: FILES_46` |
| Core file titles | FILE 01–07, 10–12, 14–24, 26–27 named in the Apex Strategies FILE series | `phases.py: _CORE_TITLES` |
| Implementation files | 29 Python backend, 30 database schema, 31 ESP32-S3 firmware, 32 mesh protocol, 33 API key router, 34 APXC smart contract, 35 web scraper, 36 mobile app, 37 admin dashboard, 38 test suite | `phases.py: _IMPL_TITLES` |
| 45 vectors | V1–V45 (count and range only) | `phases.py: VECTORS` |
| Named vector families | Dixon-Coles, EVT, Bayesian, TDA, sheaf, weighted graph, recursive Bayesian, algebraic topology, differential geometry, Fourier/wavelet, functional analysis, number theory, optimization, control theory | `phases.py: NAMED_VECTOR_FAMILIES` |
| Extraction engine | "RRE v2.0 — ULTIMATE CHAT LOG EXTRACTION ENGINE": portable prompt, auto-detects the model (Gemini / Claude / ChatGPT / DeepSeek / Llama / Mistral), adapts per model | `phases.py` header; source catalogue |
| Source classes | Chat logs (119 Gemini logs in "master build"); research papers (Graph/Tree-of-Thoughts cluster); web research (37 URLs); core + implementation files; NotebookLM notebooks; hardware/Termux docs | `phases.py: SOURCE_CLASSES` |
| "Mother Prompt" framework; RRE v2.0 extraction/adaptation protocol | Named in the "AGIOS / APEX / XOVEI Unified System Registry" artifact (master build) | README only — see "Not implemented" below |

## What the corpus does NOT specify — decisions this module had to make

| Gap | Decision in this module |
| --- | --- |
| No V-number → vector-name mapping. The corpus names 14 families but never says which V-number each one is; the master file records "No complete numbered vector inventory found" (L2 §3 row 15, UNVERIFIED). | Vectors are tracked as 45 numbered slots (V1–V45) and the 14 families are kept as a separate **unnumbered** list. A finding may cite a slot, a family, or both. This module never asserts e.g. "V7 is Dixon-Coles". If a numbered inventory turns up, `phases.py` gains the mapping and nothing else changes. |
| No enumeration of the 8 white papers. The "RRE" note says "8 white papers", nothing more. | They appear as WP-1..WP-8 with **no titles**. The Graph/Tree-of-Thoughts papers in `SOURCE_CLASSES` are the papers actually collected in "master build" — listed as examples, NOT as "the 8". |
| FILE 08, 09, 25 absent from the Apex Strategies notebook; FILE 28 not named anywhere. | They are in the 46-file map with `title: None` and a note saying so, instead of guessed titles. |
| No per-phase vector/file assignment. | A plan carries **one coverage set** (vectors + files) for the whole run. No per-phase mapping is invented. |
| No completion rule. | The gate is the one this task states: a phase cannot complete with **zero findings in that phase**. Per-vector coverage is *reported*, not gated — a phase can complete on 1 finding and the report will say 1/45 vectors are covered. Inventing a blocking per-vector rule would be methodology this module has no authority to add. |
| Phase 6 is "re-run phases 1–2" — no ordering rule stated. | Completing phase 6 requires phases 1 and 2 complete (a re-run presupposes a first run). This is the module's only ordering gate. |
| No confidence scale or report format. | Confidence is high / medium / low / unassessed (default unassessed). Per-vector confidence is the **lowest** among that vector's findings, so one unassessed finding keeps the vector unassessed. The report format (findings by phase, vector coverage, file coverage, sources, open questions, confidence notes, corpus caveats) is this module's design. |
| Default coverage. | Full: all 45 vectors, all 46 files — RRE is exhaustive by definition. Narrowing (`--vectors`, `--files`) is an explicit, recorded user choice, never a default. |
| Version recorded. | "2.0" — the version of the 8-phase structure. See the v2.7.0 note below. |

## Dual-database atom attestation (checked 2026-12-02)

Direct extraction from `~/workspace/agios-drive-inventory/work/atoms.jsonl`
(6,701 atoms); full ID list in `atom_attestations.json`:

- **0 word-boundary hits for "RRE"** in `atoms.jsonl` *and* in
  `atoms_AUG18.jsonl` — corroborates the master file (L2 §3 row 15).
  The acronym itself is unattested in the atom store.
- **39 atoms match case-insensitive "recursive research"**, all in bucket
  `00_CORE_LOGIC`, across 9 source files. Most quote the same passage
  ("[SECTION 2: RECURSIVE RESEARCH & KNOWLEDGE BASE ENGINE] — MISSION: Act
  as the Primary Research Department to build a 10x knowledge base —
  GAP-FILL LOGIC…") with different surrounding text: **one attested passage
  captured 39 times, not 39 independent attestations.**
- **4 of the 39 name the engine explicitly** ("PRIMARY_LEG: Section 2
  (Recursive Research Engine)"): `ATOM_66f9cab3890a3e6a72`,
  `ATOM_81c28d97796240d4c6`, `ATOM_12bd540b23241b73d0`,
  `ATOM_4d13fbf5205aaf79`.

So the methodology *is* attested in the dual-DB atoms — as "Recursive
Research Engine" / "Recursive Research & Knowledge Base Engine", never as
the acronym "RRE". The report's "Dual-database atom attestation" section
states this every time.

## External prior art (retrieved 2026-12-02)

Nine entries in `external.py`, each with a verbatim URL, a citation, a
summary, and a `corpus_relation` verdict (`agrees` / `disagrees` /
`fills-gap`):

| ID | Source | Relation |
| --- | --- | --- |
| `storm` | STORM, Shao et al., NAACL 2024 (arXiv:2402.14207) — multi-perspective question asking, iterative research until the outline is covered | disagrees (D1) |
| `deep-research-loop` | Deep-research agent pattern (OpenAI/Gemini Deep Research, Feb 2025) — plan → search → synthesize → reflect loop; stops on coverage threshold or budget | disagrees (D1, D2) |
| `tree-of-thoughts` | Tree of Thoughts, Yao et al., NeurIPS 2023 (arXiv:2305.10601) — branching search with backtracking | agrees |
| `graph-of-thoughts` | Graph of Thoughts, Besta et al., AAAI 2024 (arXiv:2308.09687) — thoughts as graph vertices, aggregation | agrees |
| `prisma-2020` | PRISMA 2020, Page et al., BMJ 2021;372:n71 — 27-item reporting checklist, protocol registration, flow diagram | disagrees (D2) |
| `grade` | GRADE certainty-of-evidence framework (High/Moderate/Low/Very Low, body of evidence per outcome) | fills-gap (D3) |
| `gawande-checklist` | The Checklist Manifesto, Gawande (2009) — 5–9 killer items, DO-CONFIRM vs READ-DO, pause points | agrees (D4) |
| `prov-o` | W3C PROV (PROV-DM/PROV-O, Rec. April 2013) — Entity/Activity/Agent provenance model | fills-gap (D5) |
| `semver` | Semantic Versioning 2.0.0 — MAJOR.MINOR.PATCH | fills-gap (D6) |

## Corpus vs external — disagreements (stated explicitly)

Where corpus and external sources disagree, this module follows the
**corpus structure** and records the external position as an open
question. It never silently adopts the external position, and never
presents a corpus position as if external practice agreed with it.

| ID | Disagreement | Corpus position | External position | Resolution in this tool |
| --- | --- | --- | --- | --- |
| D1 | Recursion shape | Phase 6 re-runs phases 1–2 exactly once; otherwise linear | STORM / deep-research loop: iterate and replan until coverage or budget | Keep corpus shape (phase 6 gate); external pattern recorded as an open design question |
| D2 | Stopping rule | Complete = fixed counts (46 files, 45 vectors) | PRISMA: pre-stated inclusion/exclusion criteria + flow accounting; deep research: coverage threshold or budget | Keep fixed counts as default; surface uncovered vectors/files as gaps; write eligibility criteria into the plan's scope field |
| D3 | Confidence | No scale specified | GRADE rates a *body of evidence per outcome* with downgrade domains | Per-finding scale parallels GRADE's labels only — **not a GRADE rating**; do not cite report confidence as GRADE |
| D4 | Checklist length | Exhaustive: 45 vectors × 8 phases | Gawande: 5–9 killer items, 60–90 seconds, at a pause point; mandated use alone did not improve outcomes (Ontario 2014) | Resolved by design: one blocking killer item per phase (≥1 finding), enforced in code; the 45-vector list is reported, not gated |
| D5 | Provenance | Phase 5 names provenance, no model given | PROV-O: formal Entity/Activity/Agent model with relations | Gap filled by analogy only (finding = Entity, `source` = wasDerivedFrom edge); flat JSON, not a PROV-O graph |
| D6 | Version promotion | Phase 7 names promotion, no numbering rule | SemVer: MAJOR breaking / MINOR addition / PATCH fix; released versions immutable | Gap filled by analogy (SemVer versions software APIs, flagged as analogy); module records the version, never auto-bumps it |

## Open contradictions carried from the corpus (not resolved here)

- **RRE 46-vs-36.** The master file lists a 46-vs-36 count contradiction for RRE. This module implements 46 (8+28+10, which adds up); if the "36" figure is ever sourced, the file map gets a correction note.
- **RRE v2.7.0 vs v2.0.0.** RRE v2.7.0 was the active extraction-prompt version in Aug 2026 (Copilot export: "ULTIMATE CHAT LOG EXTRACTION PROMPT"). That is the *prompt* artefact; the 8-phase structure implemented here is v2.0. The two are not merged.
- **25 XOVEI vectors vs 45-vector RRE v2.0 — UNVERIFIED** (L2 §3 row 15). No complete numbered vector inventory was found anywhere in the processed layer.
- **Source-count drift in "master build":** 208 documents (chat) / 205 sources (codex directive) vs 168 distinct sources in the Takeout export. Unresolved.
- **RRE v2.0 white-paper series "production-ready" claim unsupported** (DRV-B009 idx 036–044): data sources simulated, metrics self-reported. Treat RRE outputs as method, not as validated results.

## Not implemented (out of scope for this module)

- The "Mother Prompt" framework and the RRE extraction/adaptation protocol are named in the corpus but their text is not in the two sources read for this build; no prompt text is reproduced or invented here. If the protocol text is located, it belongs in a `prompts.py` addition.
- No model auto-detection / per-model extraction adaptation (the "extractor" note's behaviour) — that is a prompt behaviour, not a checklist behaviour. Findings record a `source` string so the model used can be noted per finding.
- No web fetching, no NotebookLM access, no database. State is one local JSON file per run.

## Usage

Run from the `github-apex-core/` directory (or anywhere, with this repo on `PYTHONPATH`).

```bash
# 1. Plan: topic + scope -> structured plan + empty checklist state.
python3 -m rre plan --topic "Graph of Thoughts" --scope full
# -> rre-state-graph-of-thoughts.json (vectors: 45, files: 46)

# Narrowed plan: only some vectors/files, scope recorded verbatim.
python3 -m rre plan --topic "Graph of Thoughts" --scope "papers only" \
    --vectors V1-V5,Bayesian --files white-papers,01-07

# External prior art: all 9 entries by default. Narrow or drop explicitly:
python3 -m rre plan --topic "Graph of Thoughts" --external storm,prisma-2020
python3 -m rre plan --topic "Graph of Thoughts" --external none  # corpus only, recorded

# 2. Check: record findings per vector, complete phases.
python3 -m rre check --state rre-state-graph-of-thoughts.json add-finding \
    --phase 1 --vector V3 --text "Methodology fixed: exhaustive, per-source." \
    --confidence high --source "RRE note, master build notebook"
python3 -m rre check --state rre-state-graph-of-thoughts.json complete --phase 1

# Rejected: a phase with no findings cannot complete (exit code 1).
python3 -m rre check --state rre-state-graph-of-thoughts.json complete --phase 2
# rejected: Phase 2 (Input optimization) cannot be completed: no findings recorded. ...

# Open questions and consulted sources.
python3 -m rre check --state rre-state-graph-of-thoughts.json add-question \
    --text "Which V-number is Dixon-Coles?" --phase 1
python3 -m rre check --state rre-state-graph-of-thoughts.json add-source \
    --text "Graph of Thoughts (arXiv PDF)"

# 3. Report: Markdown from the recorded state (gaps listed, not hidden).
python3 -m rre report --state rre-state-graph-of-thoughts.json
# -> rre-report-graph-of-thoughts.md

# 4. Status: one-screen summary.
python3 -m rre status --state rre-state-graph-of-thoughts.json
```

Exit codes: 0 ok; 1 domain error (empty-phase completion, unknown
vector, missing state file); 2 usage error (argparse).

## Layout

```
rre/
  __init__.py      package exports + __version__ = "2.0.0"
  __main__.py      `python3 -m rre`
  cli.py           argparse: plan / check / report / status
  phases.py        8 phases, 46-file map, 45-vector registry, source catalogue
  external.py      external prior art (9 entries) + 6 disagreements + atom attestation
  atom_attestations.json  39 dual-DB atoms (generated extraction, 2026-12-02)
  plan.py          Plan generation + JSON save/load
  checklist.py     Checklist state, findings, completion gate, coverage
  report.py        Markdown report writer
  tests/
    test_plan.py       21 tests — reference data, spec parsing, plan generation
    test_checklist.py  20 tests — completion gate, findings, coverage, round-trip
    test_report.py      8 tests — sections, gaps, confidence, file output
    test_cli.py         6 tests — subprocess smoke tests incl. gate rejection
    test_external.py   24 tests — catalogue integrity, disagreements, atoms, CLI
```

## Tests

```bash
cd rre && python3 -m unittest discover -s tests -v
# Ran 79 tests — OK
```

Per-file counts: `test_plan.py` 21, `test_checklist.py` 20,
`test_report.py` 8, `test_cli.py` 6, `test_external.py` 24.
