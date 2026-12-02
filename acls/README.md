# ACLS — Acronym Continuity Ladder System (registry / resolver skeleton)

**Status: SKELETON, REGISTRY/RESOLVER LAYER ONLY — v0.1.0.**
This module is the registry + resolver + ladder-validation layer for
acronym continuity. It is **not** the full continuity mechanism, and it
does not pick one.

## What this module is

ACLS = **Acronym Continuity Ladder System** (attested in the DRV-B005
acronym glossary sample; "ACLS" appears in only 7 atoms in the processed
slice and is elsewhere named as a dependency and never defined — so the
expansion is *attested, not owner-confirmed*).

The ACLS mechanism choice itself is **STILL OPEN** (dual-DB report,
2026-12-01, brief A3): five specified shapes, one verified null shell
at the centre, zero implementations:

1. **Null shell + founder seeding** — the only verified artifact
   (B009 idx 022 / DRV-B013 idx 44 / P-21: 13-symbol chain, every
   `acronym_expansion` null, `expansion_status: "founder_required"`,
   engine status `"founder-seeded-shell"`). Governing correction:
   algorithm-ladder-primary, acronym-secondary — the acronym ladder
   "should never be mistaken for the ladder itself".
2. **CLES** — cryptographic obfuscation with schema/label rotation
   (DBX-B007 idx 36). Specified-only, no code.
3. **IPCL** — provenance chaining (DBX-B007 idx 11). Specified-only.
4. **P-12 static table + P-13 substring match** — simplest and most
   buildable, but a lookup table, not a "system"; the P-12 table itself
   contains the SIDED/SIDID collision.
5. **FILE 20 flat list** — a list, not a mechanism.

This skeleton is the layer all five options share: a registry of
acronyms, a resolver that never invents an expansion, and a validator
for ladder sequences. Whichever mechanism Roger picks, it builds on
this layer; none of the five is implemented here.

## Design basis (resolved rulings)

Roger's Oct 15 rulings, via the dual-DB report
(`~/workspace/goals/agios-v1-core-build/QUESTIONS_ANSWERED_FROM_DUAL_DB_2026-12-01.md`,
briefs A2/A3/B4/B5):

| Acronym | Expansion | Level | Status |
|---|---|---|---|
| SIDED | Sided Interphase Dynamic Efficient Directed | 3 | owner-confirmed |
| SIDID | Sided Interphase Dynamic Interlinking Directed | 3 | owner-confirmed |
| TRIAD | Transactional Recursive Intuitive Adaptive Distruter | 3 | owner-confirmed |

- **SIDID is level 3** on the topology ladder (Link 23: T3 Triad).
- **TRIAD spelling:** "distruter" is Roger's spelling in the export.
  The corpus also records "Distributor" as the corrected form — see
  "Known divergences" below.
- **Levels:** DATA 1, ARROW 2, TRIAD 3, X_FACTOR 4, PENTAGRAM 5,
  HEXAGON 6, HEXAGRAM 6, ANAHATA 12, SAHASRARA 1000. Roger's ruling:
  no levels between 6 and 12. (Named levels 19, 31, 50, T1, T2, T3,
  DNA exist in the rulings but have no registered steps here yet —
  see "Still open".)

## Layout

```
acls/
  __init__.py        # public API: resolve, validate_ladder, registry access
  registry.py        # ACRONYM_REGISTRY: acronym -> expansion, level, role, status
  resolver.py        # resolve(acronym, context=None, level=None) -> Resolution
  ladder.py          # validate_ladder(steps) -> LadderValidation; TOPOLOGY_LADDER
  tests/
    test_acls.py     # 35 tests (unittest, stdlib only)
  README.md          # this file
```

Stdlib only. No file writes, no network calls, no execution, no
approval. A resolution is a lookup, never an authorization.

## Registry

`registry.py` holds `ACRONYM_REGISTRY`. Every entry carries:

- `expansion` — full expansion, or `None` when none is settled.
- `level` — topology-ladder level, or `None` (e.g. ACLS itself).
- `role` — short plain-language role.
- `status` — one of:
  - `owner_confirmed` — expansion ruled by Roger (SIDED/SIDID/TRIAD).
  - `attested` — expansion attested in the corpus, not owner-confirmed (ACLS).
  - `unresolved` — acronym known, expansion NOT settled; `candidates`
    lists the attested variants and **no pick is made** (DATA, X_FACTOR,
    PENTAGRAM).
  - `founder_required` — no expansion attested anywhere; only the
    founder can supply one (ARROW, HEXAGON, HEXAGRAM, ANAHATA, SAHASRARA).
- `candidates` — attested expansion variants for unresolved entries.
- `provenance` — the corpus evidence for the entry.

Rules enforced by `RegistryEntry.__post_init__`: `unresolved` /
`founder_required` entries must NOT carry an expansion; `owner_confirmed`
/ `attested` entries MUST carry one. `register_entry()` (the founder
seeding path) refuses to overwrite an existing entry, so no silent
overwrite can erase an owner-confirmed expansion.

## Resolver contract

```python
from acls import resolve

r = resolve("SIDID")
# Resolution(found=True, expansion="Sided Interphase Dynamic Interlinking Directed",
#            level=3, status="owner_confirmed", ...)

r = resolve("DATA")
# Resolution(found=True, expansion=None, status="unresolved",
#            candidates=("Digital Atomic Transcribable Application", ...),
#            reason="... Roger's ruling is pending ...")

r = resolve("ZZZQ")
# Resolution(found=False, expansion=None, status="unknown",
#            reason="No expansion registered ... does not invent expansions ...")

r = resolve("SIDID", level=4)
# Resolution(found=False, status="level_mismatch",
#            reason="'SIDID' is registered at level 3, not level 4.")
```

- **Never invents an expansion.** Unknown acronyms return
  `found=False, expansion=None` with an explicit reason.
- **Known-but-unsettled is not unknown.** `found=True` with
  `expansion=None` and `status="unresolved"` / `"founder_required"`;
  candidates are listed, never picked.
- Optional `level` disambiguates by ladder position; a mismatch is an
  explicit `level_mismatch` result, not a silent wrong answer.
- Optional `context` is recorded on the result for audit only; it does
  not change the lookup (no context-dependent expansion is attested in
  the corpus, so none is implemented).
- Lookups are case-insensitive; `X-FACTOR` and `X_FACTOR` are the same entry.

## Continuity check (ladder validation)

```python
from acls import validate_ladder

v = validate_ladder(["DATA", "ARROW", "TRIAD", "X_FACTOR", "PENTAGRAM",
                     "HEXAGON", "HEXAGRAM", "ANAHATA", "SAHASRARA"])
# LadderValidation(valid=True, ordered=True, issues=(), gaps=())
```

Canonical ladder (`TOPOLOGY_LADDER` in `ladder.py`):

```
DATA (1) -> ARROW (2) -> TRIAD (3) -> X_FACTOR (4) -> PENTAGRAM (5)
-> HEXAGON (6) -> HEXAGRAM (6) -> ANAHATA (12) -> SAHASRARA (1000)
```

Rules:

- Every step must be a known ladder step (registered with a level).
  Unknown steps are `unknown_step` errors.
- Levels must be **non-decreasing**. HEXAGON and HEXAGRAM share level 6,
  so equal levels are allowed; a lower level after a higher one is
  `out_of_order`. A repeated step is `repeated_step`.
- A **gap** is reported when a known ladder level is skipped between two
  consecutive steps. Because Roger's ruling states there are no levels
  between 6 and 12, HEXAGRAM (6) -> ANAHATA (12) is **not** a gap.
- `valid` is True only when there are no issues at all. `ordered` is
  True when nothing is out of order or repeated — a sequence can be
  ordered yet gapped (e.g. `DATA -> TRIAD -> SAHASRARA` is ordered with
  two gaps: level 2, then levels 4/5/6/12).
- Validation never invents levels: the known-level set is exactly the
  levels of the canonical ladder.

## Tests

35 tests, stdlib `unittest`, in `acls/tests/test_acls.py`:

```sh
cd ~/workspace/github-apex-core
python3 -m unittest discover -s acls/tests -v
# Ran 35 tests — OK
```

Coverage: registry lookups (presence, case-insensitivity, hyphen
handling, levels, unresolved-has-no-expansion, overwrite refusal),
the SIDED/SIDID/TRIAD expansions exactly as ruled (word-for-word,
case-insensitive), resolver known/unknown/unresolved/level-match/
level-mismatch/context cases, and ladder validation (canonical pass,
empty/single, out-of-order, reversed, gaps, 6->12 non-gap, same-level
pair, unknown step, repeated step, case-insensitivity).

## Still open (not decided here — Roger's calls)

- **ACLS mechanism choice (brief A3):** the five shapes above; this
  skeleton is the shared registry/resolver layer, not the mechanism.
- **DATA expansion (brief B5):** three-way — "Digital Atomic
  Transcribable Application" vs "Digital Atom Transcribable
  Application" vs "Digital Atom Transferable Application". All three
  are recorded as candidates; no pick.
- **X-Factor word (brief B4):** "Transitional" (Roger's handwriting)
  vs "Transcendental" (generated spec + P-12 code). Both recorded; no pick.
- **PENTAGON vs PENTAGRAM at T5:** topology ladder attests T5 as
  "Pentagon/Pentagram". Registered under PENTAGRAM (the form used in
  the canonical sequence); the choice is open.
- **SIDED vs SIDID — which label applies where:** the *expansions* are
  resolved, but the P-12 table carries "SIDED vs SIDID both… for the
  same level-3 concept". Both are registered at level 3; the
  label-assignment question is not settled here.
- **Tri-Ladderal definition choice (brief A2):** ≥ eight definition
  families; Roger's Oct 15 rulings narrow but do not settle a canonical
  ladder. This module implements only the Link 23 / Codex ladder
  sequence above; the other families (F-2–F-12, SymbolLadder, cubic
  ladder) are not registered.
- **Named levels without steps:** 19, 31, 50, T1, T2, T3, DNA are
  named in Roger's rulings but have no registered ladder steps yet.
  The 12->1000 intermediate set is described as missing/contested
  (C-671); nothing is invented to fill it.
- **12-step/16-field registry schema (O-05), CONTINUITY expansion
  (O-01), ADNLCA (O-02), ACSE/AVG-C/HYO candidates (C-430):**
  report-only / not owner-confirmed; not registered.

## Known divergences

- **TRIAD "Distributor" vs "distruter":** the dual-DB report (brief A3)
  states TRIAD = "Transactional Recursive Intuitive Adaptive Distributor
  ('distruter' is Roger's spelling in the export)". This skeleton
  registers **"distruter"** — Roger's spelling, as specified in the
  build task — and records "Distributor" here as the known corrected
  variant. If Roger rules for "Distributor", the registry entry (and
  its test) change in one place.
- **Parallel ACLS design doc:** a parallel worker is writing an ACLS
  design doc at the same time as this code. If that doc and this code
  disagree, the disagreement is a divergence to reconcile, not a
  blocker — this README will be updated when the doc is available for
  comparison. No divergence is known at the time of writing (the doc
  was not available to this worker).
