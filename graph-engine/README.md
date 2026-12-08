# AGIOS V1 — Graph Engine (working core, v0.1.0)

A minimal, real, stdlib-only Python graph engine for atoms. Nodes are
atoms (by id); edges are typed, directed links. It builds deterministically,
traverses, finds paths and components, materializes chains as composite
atoms, and persists to SQLite.

## What it is

- **The working graph core** for V1: the first runnable graph code in the
  project that operates on the fixed atom contract, with typed edges,
  traversal, paths, components, chains, and persistence — all proven by
  tests, not just specified.
- **Deterministic by construction** — the C-702 fix. Same atoms, in any
  input order, produce the same edge set. Every enumeration is sorted;
  no operation depends on insertion order, wall-clock time, or hash seed.
  `tests/test_graph_engine.py` proves it by building the graph twice
  from shuffled input and comparing edge sets exactly.

## What it is NOT

- **Not the full AAGE.** Roger-stated definition (2026-10-15): each atom
  divided into 4 quadrants with stretchable connectors, 32 integrations
  per atom, chains stored and reusable as a single atom. This engine
  implements **only the chain idea**, in minimal real form (a chain is an
  ordered member list materialized as one composite atom). There are **no
  quadrants, no 32-integration model, no port/connector/adapter
  machinery** here — those remain SPECIFIED, not built.
- **Not a reuse of prior graph code.** The corpus was searched before
  writing anything (see "Corpus evidence" below). The prior art is a
  different kind of thing and was not reused.

## Relation to the Handoff Core contracts

- `handoff-core/agios/aage.py` is a **capability contract**:
  `validate_invocation` checks scopes and returns
  `{"execution": "NOT_PERFORMED"}`. It declares that an AAGE capability
  *may* be invoked; it performs nothing.
- `handoff-core/agios/graph.py` (`rebuild_graph_projection`) is a
  **projection**, not an engine: it copies atoms and sources into
  `graph_nodes`/`graph_edges` tables with a single `DERIVED_FROM` edge
  type. No traversal, no paths, no components, no chains, no linking
  rules.
- This engine is the **execution** those contracts only describe: it
  actually builds the graph, derives typed edges, traverses, and
  persists. It does not import or depend on either file, and it does not
  claim to implement the AAGE contract — it implements the graph core
  underneath it.

## Corpus evidence (searched 2026-12-01, before writing code)

Searched `~/workspace/agios-drive-inventory/` (`L1_*.md`,
`L2_SUBJECT_REPORTS.md`, `AGGREGATED_MASTER_FILE_V1.md`, `work/` trees)
for "graph engine", "AAGE", "atomic graph", "adjacency", "traversal".

- **AAGE itself: ABSENT from the connected corpus.** The master file
  records 0 hits in Drive (1,142 items + zips), Dropbox (2,076 items),
  and Notion; no file is named AAGE or TASK-004. The AAGE contract
  v0.1.0 (six registries, Q1–Q4 quadrants) exists only as ChatGPT-side
  report material (Part 2), marked "report-only / source gap". The only
  Roger-stated definition is the Oct 15, 2026 one quoted above.
- **Prior graph code found — none of it usable as this engine:**
  - `work/dbx-b003/extracted/108/.../apex_os/engines/eigenvector_graph.py`
    (also v3 copy at `.../135/...`): `EigenVectorGraphEngine` — pure-Python
    eigenvector centrality + power iteration, with `from_atoms` linking
    same-type neighbours (capped windows, score-weighted). It is a
    centrality/scoring engine, not an atom graph: no typed directed edges,
    no BFS/paths/components, no persistence, no chains, and it uses
    `uid`/`title`/`score` fields, not the fixed atom contract.
    Deterministic in itself, but the wrong shape — **not reused**.
  - `work/dbx-b003/extracted/109/cryptonexus/src/engines/math_engine.py`:
    `EigenvalueGraphEngine` — numpy spectral analysis (adjacency matrix,
    Laplacian spectrum). Its centrality starts from `np.random.rand(n)`
    — non-deterministic by construction, i.e. the C-702 class of defect.
    Requires numpy; mining-network oriented. **Not reused.**
  - `work/l1_11_14/008_DUAL_SYNC.py`: `sync_canon_and_graph` only counts
    tables in `vevo.db` and logs an event. A stub. **Not reused.**
- **C-702 (graph non-reproducibility)** is recorded in the master file by
  name only (DBX-B002 contradiction list); no deeper root-cause text was
  found in the processed layer. Whatever its original cause, this engine
  addresses the class: deterministic rules + sorted output + a test that
  builds twice and compares edge sets exactly.

## The fixed atom contract

```json
{
  "id": "atom_" + sha256_hex(canonical_text)[:16],
  "content": "...", "content_hash": "<sha256 of content>",
  "atom_type": "...", "source_path": "...",
  "source_sha256": "...", "source_offset": 0,
  "run_id": "...", "extracted_at": "<ISO-8601>",
  "quality": {"defensive": false, "reason": null}
}
```

The engine accepts atoms through a small store protocol — any object
with `get_atom(id)` and `all_atoms()`. It does **not** hard-depend on
another agent's store code. `graph_engine/atoms.py` provides
`InMemoryAtomStore` (used by the tests and CLI) plus `validate_atom`,
`make_atom`, and `mint_atom_id` (stable ids — the RC-2 fix pattern).

## Edge rules (the complete list, stated here and in `linking.py`)

| Relation | Rule (deterministic) |
|---|---|
| `same_source` | Atoms from one `source_path` link in sorted-id order, each to the next — a chain, not a clique (a clique would be O(n²) edges and adds no information). |
| `duplicate_of` | Atoms with identical `content_hash` but different ids (different canonical text) are duplicates. Smallest id is canonical; each other id gets a `duplicate_of` edge to it. Identical content *and* id is the same atom, already deduped by stable ids (RC-2). |
| `mentions` | (a) B's id appears verbatim in A's content, or (b) A and B share a *rare key phrase*: a word of ≥8 letters occurring in exactly two atoms' contents. A word in 3+ atoms is a common term, not a mention. (b) adds edges both ways; (a) follows the reference. |
| `supersedes` | **Manual only.** No field in the atom contract records supersession, so there is no automatic rule. Call `Graph.add_edge(a, b, "supersedes")` explicitly. |

## Chains

`materialize_chain(graph, [id1, id2, ...])` creates a composite atom:

- `atom_type: "chain"`, `id: "chain_" + sha256_hex(joined member ids)[:16]`
  — the digest is over the *ordered* member list, so the same members in
  the same order always give the same id, and a different order gives a
  different id.
- `content` is canonical JSON `{"members": [...]}`; `content_hash` is its
  SHA-256, exactly as for ordinary atoms.
- The chain atom is stored alongside ordinary atoms and retrievable by
  the same `get_atom`; each member gets a `mentions` edge to the chain.
- Re-materializing the same ordered list is idempotent (same id).

This is the working core of "chains reusable as a single atom" — not the
full AAGE chain/registry model, which remains specified-only.

## Layout

```
graph_engine/
  atoms.py        atom contract, validation, stable ids, in-memory store
  graph.py        Graph: add_atom/add_edge, neighbors, BFS, shortest
                  path, connected components (all deterministic)
  linking.py      the edge-derivation rules (same_source, duplicate_of,
                  mentions) + build_graph(store)
  chains.py       chain materialization as composite atoms
  persistence.py  SQLite save/load: atoms, edges, chains tables
  cli.py          CLI (below)
  tests/test_graph_engine.py   20 tests (see below)
```

## How to run

```bash
cd graph-engine
python3 -m unittest discover -s tests -v   # tests

# CLI (atoms.jsonl = one contract atom per line; --db is a global flag,
# it goes BEFORE the subcommand)
python3 -m graph_engine.cli --db graph.db build <atoms.jsonl>
python3 -m graph_engine.cli --db graph.db build --store <agios_store.db>
python3 -m graph_engine.cli --db graph.db neighbors <id>
python3 -m graph_engine.cli --db graph.db path <from> <to>
python3 -m graph_engine.cli --db graph.db chain <id1> <id2> ...
```

`build` links atoms sharing a source and detects `duplicate_of` by
identical `content_hash`, prints a JSON summary, and saves to SQLite.
`build --store` reads the atoms from a one-store SQLite file instead
of a JSONL file (Dec 8, 2026; a local SQLite read of the store's
`atoms` table, proven equal to the JSONL build on the same atoms).
`chain` materializes the composite atom, prints it, and saves the
updated graph back.

## Tests (24, all passing — 2026-12-08, Python 3.12.3)

```
Ran 24 tests in 4.040s — OK
```

Proving: (a) deterministic edge sets across two builds from shuffled
input (C-702 class); (b) BFS / shortest path / connected components
correct on a small fixture; (c) chain materialization round-trips with a
stable id (and is order-sensitive and idempotent); (d) save/load
round-trips atoms, edge sets, and chains exactly; (e) duplicate detection
links identical-content atoms; plus the mentions rules, edge validation,
atom-contract validation, the SQLite table shape, and the CLI end to end.

A live CLI smoke test was also run on 3 demo atoms: `build` reported 3
atoms / 1 edge (`same_source`) / 2 components; `neighbors`, `path`, and
`chain` (producing `chain_983e543580de838a`) all behaved as specified.

## Still open

- `supersedes` has no derivation rule (needs a contract field or an
  explicit source of supersession facts — a decision for Roger / the
  extractor agent, not something to guess heuristically).
- The mentions "rare phrase" cutoffs (≥8 letters, exactly 2 atoms) are
  fixed and documented but arbitrary; tune them against real atom
  volumes once the extractor produces them.
- No quadrant / 32-integration model — that is the full AAGE, still
  specified-only, pending real source material (none exists in the
  connected corpus) or a Roger decision to design it.
- Integration with the dual-DB store is by protocol only (`get_atom` /
  `all_atoms`); no shared store code exists yet.
- No secrets anywhere in this tree (checked by grep); stdlib only, no
  third-party dependencies.
