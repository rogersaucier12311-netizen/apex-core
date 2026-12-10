# AGENTS.md — apex-core

Working instructions for any AI assistant (or human contributor)
picking up this repo. This file is the repo's standing rules. The
owner is Roger Saucier (`rogersaucier12311-netizen`). Nothing here
overrides an explicit instruction from the owner.

## What this repo is

`apex-core` is the home of the AGIOS build — normally PRIVATE,
currently PUBLIC temporarily for AI access (Roger-directed,
Dec 8, 2026; see "Repo visibility" below). It holds the working-code
pieces of a modular, local-first AI integration platform (AGIOS /
APEX), built from atomic units (DATA IN → SYNTHESIS → DATA OUT +
HEALTH). Every module is real, tested, standard-library-only Python
(unless its own README says otherwise) — not a design doc, not a
simulation. The router spine is XOVEI (Xenogenetic Optimized
Value-Eigenvalue Integrator); "VIVO"/"VEVO" is historical
terminology only, do not reintroduce it as current.

V1 is NOT working end-to-end as a single system yet. Every major
piece exists as tested code; integration into one running V1 is
still open. Keep that distinction visible: planned vs completed,
specified vs implemented. Never present this repo as finished V1.

## Repo layout

```
README.md            — module-by-module inventory, test counts, repo rules
AGENTS.md            — this file
docs/AI_ACCESS.md    — step-by-step for an AI assistant starting work here
agios_watcher.py / agios_worker.py / agios_status.sh /
run_agios_watcher.sh / ollama_healthcheck.py / BUILD_STATE.md
                     — original Aug 2026 watcher/worker loop + Ollama
                       health check, kept as they were
handoff-core/        — AGIOS Engineering Handoff Core 0.1.0 (reference core)
safe-run/            — Step 0 repair: guarded pipeline + change detector
xovei-router/        — XOVEI Router Score v1.0 (C-728; UNCALIBRATED)
calibration/         — routing feedback loop (UNCALIBRATED; 30-outcome gate)
extractor/           — atomic extractor, Step 1 (content-addressed atom IDs)
dual-db/             — canonical dual-database, Step 2 (atoms + ledger)
graph-engine/        — graph core (explicitly not the full AAGE)
router-cascade/      — cascade routing with verifier + BM25 bucketing
simulation/          — simulation engine v1 (plan candidates only)
resilience/          — timeouts, backoff, retry budget, circuit breaker
observability/       — structured JSON logs + daily digest
one-store/           — one-store migration, Step 2 follow-on (N-04 approved)
triladderal/         — Tri-Ladderal binding skeleton, Step 4
acls/                — ACLS code skeleton, Step 5 (SIDED/SIDID/TRIAD)
rre/                 — Recursive Research Engine executable (RRE v2.0)
shed-bridge/         — shed LoRa/WiFi bridge (MicroPython + host sim)
amacg/               — AGIOS Multi-Agent Continuity Gateway (IN PROGRESS)
apex-runtime/        — Apex Local Agent Runtime v0.1 (Codex Local research, compliance controls, policy/audit/worker/environment primitives)
```

Each module has its own `README.md` — read it before changing
anything in that module. The root `README.md` is the inventory of
record for what each module is and how many tests it has.

## How to build and test

- No build step. Standard-library-only Python 3; run the tests.
- Every module has a `tests/` directory, run the same way:

```sh
cd <module>
python3 -m unittest discover -s tests -v
```

- Core commands (from `handoff-core/`):

```sh
python3 -m unittest discover -s tests -v
python3 -m agios.cli --db ./state/continuity.db init
python3 -m agios.cli --db ./state/continuity.db health
```

- Test counts as of Dec 2, 2026: handoff-core 8/8, safe-run 10/10,
  xovei-router 30/30, calibration 35/35, extractor 26/26, dual-db
  10/10, graph-engine 20/20, router-cascade 22/22, simulation
  42/42, resilience 26/26, observability 8/8, one-store 32/32,
  triladderal 42/42, acls 35/35, rre 79/79, shed-bridge 81/81.
- If you change a module, run its tests and report the result.
  Do not claim a change works if you did not run its tests.
- The ~280 MB one-store database is NOT in git (GitHub's 100 MB
  limit). Rebuild it on demand from the migration code in
  `one-store/`; do not try to push it.

## What not to do

- **No pushes without owner approval.** Work locally in the staged
  tree; the owner decides what gets pushed, and when.
- **No production Supabase schema, RLS, auth, or deployment
  changes** without the owner's specific approval. Read-only
  review of continuity state is fine; changing it is not.
- **No secrets in code, docs, or commit messages.** No API keys,
  tokens, passwords, or credentials of any kind — ever. The
  Supabase project ref (`fvdwdwpdlmicqdrxmijd`) is public
  infrastructure naming and is fine; a key is not.
- **Never overwrite an existing `continuity.db`.** Append-only
  ledger: new events are appended, old ones are never rewritten
  or deleted.
- **No route score grants permission.** XOVEI scores are advisory
  only. Approvals are exact-plan records made by a human (or an
  explicit approval record), never implied by a score. This holds
  even after calibration.
- **No network calls, model calls, or external actions in the
  core.** The core is local-first and offline-capable by design.
- **Do not change repo visibility.** This repo is normally
  private and is PUBLIC only temporarily for AI access
  (Roger-directed, Dec 8, 2026). Making it public again, or
  connecting it to any external AI service, is the owner's
  decision alone (see `docs/AI_ACCESS.md`).
- **Pending step — revert apex-core to private once the
  AI-access work is working. Roger-directed, do not skip.**
  The temporary public window exists only until the AI-access
  work is working; after that the repo goes back to private.
  After the revert, the two routes in `docs/AI_ACCESS.md`
  (GitHub connection in ChatGPT, or making it public again)
  are the fallback for AI access, and either is the owner's
  decision alone.
- **Do not re-open settled rulings as disputes.** XOVEI expansion,
  the VEVO→XOVEI rename, one-store (N-04), and the Tri-Ladderal
  Q1 rulings are settled. Record open questions (e.g. C-742, the
  RSE Risk-term sign convention) as open; do not relitigate
  settled ones.
- **Keep planned vs completed and specified vs implemented
  distinct.** A spec, a prototype, tested code, and a running V1
  are four different states. Say which one you are describing.

## Where continuity state lives

Continuity state — workstreams, tasks, hash-chained events,
checkpoints, source and artifact registries — lives in Supabase
project **AGIOS-CONTINUITY-CORE**, project ref
`fvdwdwpdlmicqdrxmijd`, `agios` schema: 6 tables, 188 rows as of
Dec 7, 2026 (workstreams 8, tasks 31, continuity_events 82
hash-chained, continuity_checkpoints 24 v1.0–v1.4, source_registry
9, artifact_registry 34). RLS is deny-all on all 6 tables.

Findings and new implementation tasks go into the continuity
mechanism, not into ad-hoc notes. The V1 build plan lives outside
this repo at
`~/workspace/goals/agios-v1-core-build/V1_BUILD_PLAN_2026-12-01.md`
(on the owner's machine, not in git).

## AMACG — the gateway assignment, and the interphase detour (guardrail)

The **AGIOS Multi-Agent Continuity Gateway (AMACG)** in `amacg/`
is the assignment: build the gateway on Supabase project
AGIOS-CONTINUITY-CORE so Meta Muse and other approved AI assets
can access and contribute to the same continuity mechanism.

**Guardrail — do not repeat the Dec 8 detour:** an AI assistant
given this gateway assignment first detoured into building "the
interphase" instead. The gateway is the assignment. SIDED/SIDID
"interphase" is a separate corpus concept, not the gateway, and
not a substitute for it. If you are working on `amacg/`, build
the gateway: authenticated multi-agent read/write access to the
continuity mechanism on AGIOS-CONTINUITY-CORE. Do not pivot to
an "interphase" concept. If the two seem to overlap, stop and ask
the owner before proceeding.

## Working style

- Work from the owner's existing material; make it work without
  asking for steps you can find in the repo or the corpus.
- Exhaustive, verifiable, and honest: cite the file and the test
  result, not a claim. If you did not run it, say so.
- Prefer real, working code over templates or simulations, and
  direct file paths over vague references.
- When in doubt about scope, do the smaller, reversible thing and
  say what you left open.
