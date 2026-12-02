# simulation — Simulation Engine v1 (AGIOS V1 build, piece D)

**Status: IMPLEMENTED, UNCALIBRATED, STAGED ONLY (not pushed).**
Stdlib-only Python. Tests: `python3 -m unittest discover -s tests` —
**42/42 pass.**

A first REAL simulation engine, built from scratch. The corpus has no
usable one: the shed RF calculator is real code but broken (crashes, and
its FSPL formula applies the km/MHz constant to metres, ~60 dB too lossy)
and narrow (RF link budgets only); the Recursive Simulation Engine (FILE
38) is spec-only prose + a prompt with no code; R-08 PART 15 is policy
and schema only. This module implements the RSE's formulas and R-08
PART 15's branch model as runnable code.

## Design inputs (sourced — exact corpus locations)

### 1. Recursive Simulation Engine (RSE), FILE 38

- **Source file:** `FILE 38- RECURSIVE SIMULATION ENGINE (RSE) —
  COMPLETE SPECIFICATION.pdf`, Drive fileId
  `1z9RgLYWOryHz9Kk4-9A5O13zaFYubATb`, SHA-256
  `35ce450bd686738fda5951175283e3cbb8530332db92aa7b40bda0dad4860f8c`,
  176,834 bytes, 16 pages, 3 identical copies (queue 92, 189, 272).
  A Google Doc copy also exists (DRIVE-1JEKR7MvOhxLxM8JlHzbEi6uwfv6VJZyYruKMuXh9pFU,
  11,522 B, 2026-08-08). No separate `.docx` file was located in the
  processed layer — the "docx" in the task brief could not be confirmed;
  the PDF is the located source and the Doc is the second copy.
- **Processed layer:** `L1_DRV_B009.md` §092 (lines ~6095–6180),
  `L1_DBX_B007.md` §46 (lines ~3128), `L1_DRV_B006.md` §8.38.
- **Verdict in the processed layer:** specified-only — prose + a prompt
  + tables, no code, no run evidence. Dependencies named (COLES,
  A.P.E.X., XOVEI Router) are themselves unimplemented in the corpus.
- **What it contributed:**
  - **Branch score** (§3): `SCORE = 0.30·Performance + 0.25·Stability
    + 0.20·Efficiency + 0.15·Scalability + 0.10·Risk`, each factor
    0–100, score 0–100.
  - **Confidence** (§6): `CONFIDENCE = 0.40·Accuracy + 0.25·Consistency
    + 0.20·Completeness + 0.15·Novelty`, with bands 90–100 very high
    (proceed immediately), 70–89 high (minor review), 50–69 medium
    (review required), 30–49 low (significant review), 0–29 very low
    (do not proceed).
  - **Risk levels** (§6): Critical (STOP — redesign), High (REVIEW),
    Medium (MONITOR), Low (PROCEED). No numeric rule is given for
    `RISK = f(Complexity, Dependencies, Impact, Failure_Probability)`.
  - **Anomaly taxonomy** (§4): Unexpected Outcome, Pathological
    Behavior, Resource Exhaustion, Hallucination (immediately
    reverted). Protocol: monitor → classify (Low/Medium/High/Critical)
    → respond (log; human review if High; reversion if Critical).
  - **Error reversion** (§5): detect → save state → revert to last
    known good state, discard error path, notify → recover.
  - **Branch tree limits** (§3): max depth 10; branching factor 2–4
    per decision.
  - **Agent swarm** (§2): agent fields, message types
    FINDING/REQUEST/RESPONSE/BRANCH/CONVERGE/ERROR, JSON message
    format. NOT implemented in v1 (see Limits).

### 2. R-08 PART 15 — Recursive simulation engine (branch/governance model)

- **Source file:** R-08 = "APEX DEEBO Complete Implementation Readiness
  Specification V1_20260808", file `Here is the.docx`, 47,938 B,
  SHA `e6cb617e4f58`, 3 copies (idx 13/30/41 in DRV-B012).
- **Processed layer:** `L1_DRV_B012.md` §4.8 and PART 15 entries at
  lines 722, 1321, 1871. Related: PART 16 (AIR recursion / error
  recovery), PART 17 (anomaly engine, 22 classes), PART 18 (knowledge
  promotion — "no simulation result automatically becomes canonical").
- **Verdict in the processed layer:** the most implementation-ready
  piece of the simulation material — but policy/schema only, no code.
- **What it contributed:**
  - **Branch model:** branch_id, parent_branch_id, parameter_delta
    with 0.03 limit, assumptions, outputs, confidence, anomaly_state
    (NONE | DETECTED | RETRACTED), termination_state (RUNNING |
    COMPLETED | FAILED | RETRACTED). Max initial structural delta
    0.03, configurable.
  - **Hard boundary (non-negotiable):** simulation output may create a
    plan candidate or recommendation ONLY — never execution commands,
    connector calls, listings, purchases, transfers, messages, or
    external state changes. Enforced in code (see below).
  - **Terminology rule:** use "quantum-inspired parallel simulation"
    for classical computation; "quantum" only with an actual quantum
    backend + documented receipt.
  - **Backends:** classical (12 claimed — see the count note below;
    default approved_for_local_prototyping), quantum-inspired (6
    allowed, required label `quantum_inspired_classical_computation`,
    prohibited claims incl. quantum speedup/advantage without
    benchmark/reproducible evidence; default experimental), actual
    quantum (allowed only with approved backend connector + recorded
    identity + execution receipt + circuit/program hash + policy
    allowance + reproducibility; default future).

### 3. What was NOT reused

- **Shed RF calculator** (CONTINUITY_MANIFEST v2.0 Appendix B,
  `L1_DRV_B005.md`): real code, but broken — its FSPL formula
  `20·log10(distance_m) + 20·log10(frequency_MHz) + 32.45` applies the
  km/MHz constant to metres (~60 dB too lossy) — and narrow (RF link
  budgets only). Not reused; nothing in v1 descends from it.
- **The shortfall review** (`CORPUS_SHORTFALL_REVIEW_2026-12-01.md`)
  contains no simulation section at all (0 hits for "simul" in the
  whole file). The design inputs above were located directly in the
  processed layer (L1_DRV_B009 §092, L1_DBX_B007 §46, L1_DRV_B012
  PART 15), not via the review.

## Formulas implemented

| Formula | Source | Implementation |
|---|---|---|
| Branch score `0.30P + 0.25S + 0.20E + 0.15Sc + 0.10R` | FILE 38 §3 | `branch_score()` — verbatim |
| Confidence `0.40A + 0.25C + 0.20C + 0.15N` | FILE 38 §6 | `confidence_score()` — verbatim |
| Confidence bands 90/70/50/30 | FILE 38 §6 | `confidence_band()` |
| Risk levels Critical/High/Medium/Low | FILE 38 §6 | `RISK_LEVELS`, caller-supplied |
| Branch model + 0.03 delta limit + states | R-08 PART 15 | `Branch`, `SimulationRun` |
| Anomaly taxonomy + reversion | FILE 38 §4–§5 | `record_anomaly()` |
| Backend list + terminology rule | R-08 PART 15 | `validate_backend()` |

## Hard policy — enforced in code

1. **No execution path exists.** The module imports only `hashlib`,
   `json`, `math`, `random`, `re`, `dataclasses`. No subprocess, no
   shell, no eval, no run hook, no connector call. A structural test
   (`test_no_execution_path_in_module_source`) reads the module source
   and fails if any execution primitive appears.
2. **Plan candidates are the only output type.** `PlanCandidate` is a
   frozen dataclass with no execution-shaped field; `SimulationRun`
   outputs ranking + plan candidates + anomalies + refusals, nothing
   else. `to_dict()` scans every result with
   `assert_plan_candidate_only()` before returning it.
3. **Attaching an execution command is refused.** `attach_execution_command()`
   (module function and `SimulationRun` method) ALWAYS raises
   `ExecutionRefusedError` and appends a refusal record. The attempted
   command text is never stored — only a SHA-256 prefix — so a hostile
   or mistaken command string is not echoed into stored records.
4. **The scanner** (`assert_plan_candidate_only()`) rejects forbidden
   keys (`execution_command`, `command`, `shell`, `subprocess`,
   `connector_call`, `listing`, `purchase`, `transfer`, `send_message`,
   `external_state_change`, `execute`, …) and command-like string
   values (leading `rm`, `curl`, `sudo`, `bash`, `python3`, …) anywhere
   in a result object.

## What v1 does

- Define branches (`Branch`: id, parent, parameter_delta, factors,
  evidence, assumptions, risk level, anomaly/termination states) with
  RSE tree limits enforced (max depth 10, max 4 children per parent,
  |parameter_delta| ≤ 0.03, configurable).
- Score each branch (RSE branch score + confidence) and rank branches
  (score desc, confidence desc, branch_id for determinism).
- Recommend: eligible branches become `PlanCandidate`s. A branch is
  ineligible when termination is FAILED/RETRACTED, anomaly is
  RETRACTED, or risk is Critical (RSE: Critical = STOP, redesign).
  Ineligible branches stay in the ranking with their reason — per
  R-08 PART 16, no failed branch silently disappears.
- Run scenarios: named what-if relative perturbations of branch
  factors, each |delta| ≤ 0.03, re-scored; and Monte Carlo
  (`run_monte_carlo`, uniform perturbations in ±delta_limit) using
  `random.Random(seed)` — the same seed always gives the same result.
  Run ids are deterministic (`sim_<sha256[:16]>` of name/seed/backend).
- Record anomalies (RSE §4 taxonomy) and revert on Critical severity
  or hallucination (RSE §5): the branch becomes RETRACTED and records
  `reverted_to` = its parent branch id (the last known good state).
- Validate backends: classical (the enumerated list), quantum-inspired
  (experimental, required label), actual quantum REFUSED in v1
  (default future; no approved backend connector exists).

## Designed, not sourced

These choices have no rule in the source; they are recorded here, not
presented as corpus material:

- **Scenario deltas are RELATIVE fractions** of the factor value
  (+0.03 = +3% of the current value). The source states the 0.03
  limit but never its scale; a relative fraction is the only
  interpretation that makes the limit meaningful on 0–100 factors.
- **The branch-score Risk term is implemented VERBATIM** (`+ 0.10·Risk`).
  The source never states whether "Risk" is a risk level (higher =
  worse, should subtract) or a risk-handling score (higher = better
  managed). A test pins the verbatim behaviour (risk 20 → 30 raises
  the score by exactly 1.0). Do not "fix" the sign without a ruling.
- **No risk formula is implemented.** The RSE gives
  `RISK = f(Complexity, Dependencies, Impact, Failure_Probability)`
  with no weights and no mapping to levels, so v1 takes `risk_level`
  as a caller-supplied input.
- **Reversion is a state transition**, not a real rollback: there is
  no executed state to roll back, because nothing here executes.
- **Recommendation text** is composed from sourced vocabulary only
  (RSE band guidance + risk action).

## Limits — what v1 cannot simulate

- **No agent swarm.** RSE §2 (swarm generation, message bus,
  convergence) is not implemented; v1 simulates branches, not agents.
- **No real-world models.** Factors and evidence are caller-supplied
  0–100 inputs; v1 scores and ranks them but cannot measure
  performance, stability, efficiency, or scalability of anything real.
  There is no data source, no measurement, and no connection to the
  dual-database, extractor, router, or any live system.
- **No risk formula.** See above — risk level is an input, not a
  computation.
- **No calibration.** The RSE weights (0.30/0.25/0.20/0.15/0.10 and
  0.40/0.25/0.20/0.15) are used as written; no outcome data exists to
  fit them against. Do not call v1 calibrated.
- **No quantum backend.** Actual quantum is refused; quantum-inspired
  is accepted as experimental with its required label only.
- **No execution, by design.** Nothing in v1 can run a plan, call a
  connector, or change external state. A plan candidate must pass
  through a human-governed execution gate elsewhere (cf. R-08 PART 22
  Rego policy, PART 11 step 14) before anything happens.
- **Monte Carlo is illustrative.** It perturbs factor scores, not a
  physical or economic model; its spread reflects the ±3% delta limit,
  not measured uncertainty.

## Open questions / contradictions

- **C-742 (candidate — needs coordinator confirmation of the number):
  the RSE branch-score Risk term has no sign convention.** The formula
  as written adds `+ 0.10·Risk`. If Risk is a risk level, higher risk
  raising the score is perverse; if it is a risk-handling score, the
  addition is correct. The source does not say. Implemented verbatim;
  needs Roger's ruling.
- **Classical backend count: the processed layer says "12 allowed" but
  enumerates 13 names** (`L1_DRV_B012.md:1321`: deterministic scenario
  analysis, Monte Carlo, bootstrap resampling, sensitivity sweep,
  discrete event simulation, agent-based simulation, graph search,
  dynamic programming, integer programming, evolutionary optimization,
  multiprocessing, distributed workers, GPU vectorized computation).
  v1 accepts all 13 enumerated names and carries the discrepancy.
- **Quantum-inspired backend names are not enumerated** anywhere in the
  processed layer (only "6 allowed"). v1 accepts the kind with its
  label and records no names it cannot source.
- **FILE 38 "docx":** no separate `.docx` file was located in the
  processed layer; the located sources are the 3 identical PDFs plus a
  Google Doc copy (see Design inputs §1).
- **RSE dependencies (COLES, A.P.E.X., XOVEI Router) are unimplemented
  in the corpus** — the engine stands alone in v1 and integrates with
  nothing yet.

## Files

- `simulation_engine.py` — the engine (1,012 lines, stdlib only)
- `tests/test_simulation_engine.py` — 42 tests (510 lines)
- `README.md` — this file

Run: `python3 -m unittest discover -s tests` (from this directory).
