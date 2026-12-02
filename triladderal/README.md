# AGIOS V1 — Tri-Ladderal Binding (code skeleton, v0.1.0)

Binding interfaces + data structures for the Tri-Ladderal ladder,
a read-only validator, and a plug-in to `graph-engine/` — stdlib-only
Python, no network, no secrets.

This is a **skeleton**: it binds atoms to ladder levels and checks
those bindings against a ladder definition. It does not implement the
full Tri-Ladderal system (no promotion math, no triadic equations —
see "Still open" below), and it deliberately does not pick a
definition family where Roger has not ruled.

## What is canonical vs what is parameterized

Canonical here means **Roger's Oct 15 rulings**, as narrowed by the
A2 brief (`~/workspace/goals/agios-v1-core-build/QUESTIONS_ANSWERED_FROM_DUAL_DB_2026-12-01.md`,
dual-DB research run 2026-12-01). Those rulings are the **default
definition** (`oct15-rulings`), not the only one:

| Item | Status | Where it lives |
|---|---|---|
| Named levels: 1, 2, 3, 4, 5, 6, 12, 19, 31, 50, 1000, T1, T2, T3, DNA | Canonical (Oct 15 ruling) | `definitions.OCT15_RULINGS` |
| No levels between 6 and 12 | Canonical (Oct 15 ruling) | Enforced by the level set itself — levels 7–11 are not in the definition, so any atom bound to one is a `FORBIDDEN_LEVEL` error |
| Lines 1–6 on paper: 1 DATA dot, 2 Arrow, 3 Triad, 4 X-Factor, 5 Pentagram, 6 Hexagon/Hexagram (Line 4: master file §14.2, Photos burst A31; Lines 5–6: pages A32–A33) | Canonical (paper attestation) | `LevelSpec.line` / `attestation="paper"`; Lines 1–6 are the validator's required levels |
| Level-3 names SIDED / SIDID / TRIAD, with expansions resolved | Canonical (owner-confirmed) | `definitions.LEVEL3_EXPANSIONS` |
| Shape register `(3,TRIAD):2`, `(6,HEXAGON):4`, `(6,HEXAGRAM):4` | Contract (Handoff Core 0.1.0) — **contract-only, not math-validated** | `registry.SHAPE_REGISTER`, `registry.check_shape` |
| Which of the ≥8 definition families (C-202: F-1…F-8, plus F-9…F-12) is canonical | **Open — Roger's call** | `definitions.FAMILY_CATALOG` (name + description only); plug in via `definitions.custom_definition()` |
| 12 → 1000 intermediate level set | **Open (C-671)** — missing/contested; named intermediates 19, 31, 50 do not close it | Validator reports `GAP_12_1000_OPEN` as an *open item*, never an error, never invented |
| X-Factor word: "Transitional" (handwriting) vs "Transcendental" (spec/code) | **Open (B4)** — Roger's ruling | Level 4 is named `X-FACTOR` only; the word is not hard-coded anywhere |
| DATA expansion: "Transcribable" vs "Transferable" | **Open (B5)** — Roger's ruling | Level 1 is named `DATA` only |
| Spelling "Tri-Ladderal" vs "Tri-Ladderral" | **Open** (spelling fork, 777 vs 64 atoms) | This module uses "Tri-Ladderal" (the task's spelling); the fork is recorded, not resolved |
| F-2 vs F-4 merge (possibly one family restated) | **Open** — explicitly NOT merged | `definitions.FAMILY_MERGE_OPEN` |

## Layout

```
triladderal/
  triladderal/
    definitions.py   LadderDefinition, LevelSpec, OCT15_RULINGS,
                     FAMILY_CATALOG, custom_definition()
    registry.py      LadderRegistry (level name -> shape),
                     SHAPE_REGISTER, check_shape()
    assignment.py    Assignment, AssignmentSet (atom -> level)
    validator.py     validate(), ValidationReport, Violation
    graph_adapter.py level_atoms / level_edges / level_counts /
                     atoms_missing_from_graph (duck-typed Graph)
    cli.py           levels / validate subcommands
  tests/
    test_triladderal.py   42 tests
```

## Interfaces

```python
from triladderal import LadderRegistry, AssignmentSet, validate
from triladderal import custom_definition

registry = LadderRegistry()          # default: Oct 15 rulings
assignments = AssignmentSet(registry=registry)
assignments.assign("atom_01", 1, "DOT")
assignments.assign("atom_03", 3, "TRIAD", terminal_endpoints=2,
                   source="notebook A31")
report = validate(assignments, atom_ids=[...])  # read-only
report.is_valid        # True when no error-severity violation
report.summary()       # JSON-friendly dict
```

- `AssignmentSet.assign()` is **strict**: unknown levels and
  disallowed shapes raise `ValueError` at the boundary.
- `AssignmentSet.from_records()` is **lenient**: it loads raw records
  unchecked, so the validator has real violations to report (external
  data, a JSON file, a definition that changed under old assignments).
- `validate()` works from a **snapshot** of the assignments and never
  mutates the registry, the assignments, or the atom list.
- Severities: `error` (fails the run), `warning` (reported, e.g.
  `UNASSIGNED_ATOM`), `open` (an undecided item for Roger, e.g.
  `GAP_12_1000_OPEN`).

Violation codes: `FORBIDDEN_LEVEL`, `MISSING_REQUIRED_LEVEL`,
`SHAPE_MISMATCH`, `SHAPE_COUNT_MISMATCH`, `UNKNOWN_SHAPE_REGISTER`,
`UNASSIGNED_ATOM`, `GAP_12_1000_OPEN`.

### Parameterized definitions

A definition choice plugs in by constructing a `LadderDefinition`
— no code change:

```python
f3 = custom_definition("F-3", "9-level shape ladder (example)", [
    (1, "DATA", ("DOT",)),
    ...
    (7, "HEPTAGON", ("HEPTAGON",)),   # legal here; forbidden under Oct 15
])
report = validate(assignments, registry=LadderRegistry(f3))
```

The same assignments validated under two definitions can give
different verdicts — that is the point: the definition is data.
`--definition F-3` on the CLI exits 2 with an explanation, because no
F-family ships with level data in this module; a definition for it
must be supplied in code first.

## How it plugs into graph-engine/

By import, never by modification. `graph_adapter.py` works against
the graph-engine `Graph` interface by duck typing (`get_atom`,
`atom_ids`, `edges`) — it adds, removes, and relabels nothing:

```python
from graph_engine.graph import Graph          # graph-engine/, untouched
from triladderal.graph_adapter import level_atoms, level_edges

level_atoms(graph, assignments, 3)   # atom dicts at Level 3, sorted by id
level_edges(graph, assignments, 3)   # edges with both endpoints at Level 3
```

The tests import the real graph engine (a `sys.path` addition only)
and prove the adapter leaves the graph byte-identical.

## How to run

```bash
cd triladderal
python3 -m unittest discover -s tests -v   # tests

python3 -m triladderal.cli levels
python3 -m triladderal.cli validate assignments.json
# assignments.json: [{"atom_id": "...", "level": 3, "shape": "TRIAD",
#                      "terminal_endpoints": 2, "source": "..."}]
# exit 0 = valid, 1 = error-severity violations, 2 = bad definition
```

## Tests (42, all passing — 2026-12-02, Python 3.12.3)

```
Ran 42 tests in 0.987s — OK
```

Proving: (a) the Oct 15 level list exactly, no 7–11, Lines 1–6
shapes, Level-3 names and expansions; (b) the shape-register
contract checks; (c) strict vs lenient assignment construction;
(d) validator pass on a conforming set and each violation class
(forbidden level, missing required level, shape mismatch,
endpoint-count mismatch, unknown register entry, unassigned atom,
open 12→1000 gap) plus non-mutation; (e) the parameterized path —
a custom F-3-style definition makes level 7 legal, and the same
records give different verdicts under different definitions;
(f) the graph-engine plug-in over a real `Graph`;
(g) the CLI end to end.

## Divergence note — parallel design doc

A parallel worker is writing a Tri-Ladderal design doc at the same
time as this code. The two were **not** reconciled during this build
(by instruction: do not block on disagreement). Points where this
code makes a choice the doc may differ on, for Roger / the parent
agent to reconcile:

1. **Required levels = Lines 1–6 only.** This code demands at least
   one atom per Line 1–6 and nothing for 12/19/31/50/1000/T1–T3/DNA.
   If the doc requires the higher levels too, the `required` flags in
   `OCT15_RULINGS` are the single place to change.
2. **The 12→1000 gap is reported even though 19/31/50 are named.**
   This code treats named intermediates as not closing C-671 (the
   complete intermediate set is contested). If the doc treats
   19/31/50 as closing the gap, the `GAP_12_1000_OPEN` rule in
   `validator.py` is the single place to change.
3. **Unknown shape-register entries with endpoint counts are errors.**
   If the doc treats them as warnings, the severity in `validator.py`
   is the single place to change.
4. **Level 4 is named `X-FACTOR` and Level 1 `DATA`, with the
   contested words left out entirely** (B4/B5 open). If the doc
   picks a word, it should land as a parameterized field, not a
   hard-coded rename — the rulings are still Roger's to make.

## Still open

- No promotion math and no triadic equations anywhere in this module:
  `C_n = 3G_n` and the authorization-credit rule have zero
  attestations in the dual-DB slice (B3, still open) — there is
  nothing to bind them to, so nothing was invented.
- TETRAN / TETRINE order (C-672) and "Sira" vs Sahasrara (C-675)
  are not modelled; they need a Roger ruling before they become
  level data.
- The F-1…F-12 families are catalogued by name only. Supplying a
  real level list for any of them is a one-call
  `custom_definition()` — plus a decision about which family, if
  any, replaces `OCT15_RULINGS` as the default.
- No secrets anywhere in this tree; stdlib only, no third-party
  dependencies.
