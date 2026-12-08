# AI_ACCESS.md — starting work on apex-core as an AI assistant

This is the step-by-step for an AI assistant (ChatGPT, Muse, or
any other) that is about to work in this repo. Read it before
touching anything. The companion files are the root `README.md`
(module inventory and test counts) and `AGENTS.md` (standing
rules — read that too).

## 0. First, the access question — current status

Owner: `rogersaucier12311-netizen`. Repository:
<https://github.com/rogersaucier12311-netizen/apex-core>.

**Current status (Roger-directed, Dec 8, 2026): this repo is
PUBLIC temporarily, so AIs can read it.** It is being made public
now for AI access only. While it is public, any AI (including
ChatGPT by browsing/search) can read it.

**Pending step — do not skip: revert apex-core to private once
the AI-access work is working.** That revert is Roger-directed
and explicit. The temporary public window ends when the
AI-access work is working.

### After the revert: how an AI reaches this (then-private) repo

Once reverted, the repo is private again, and ChatGPT cannot see
it — not by browsing, not by search — unless the owner (Roger)
chooses one of these two routes. Both are his decision, not yours
and not any assistant's:

### Route A — Connect GitHub inside ChatGPT (repo stays private)

1. In ChatGPT: Settings → Apps / Connectors → GitHub.
2. Authorize the GitHub account and grant access to this repo
   (`rogersaucier12311-netizen/apex-core`).
3. ChatGPT can then read the repo (and, if authorized, propose
   changes) while it stays private.

### Route B — Make the repo public

1. In GitHub: repo Settings → Danger Zone → Change visibility →
   Make public.
2. Anyone (including ChatGPT's browsing/search) can then read it.

Do NOT change visibility, and do NOT ask the owner for
credentials. If you are an assistant that already has access
(e.g. you were given a local copy of the tree, as in this staged
tree), you do not need either route — just work from the tree you
were given and do not push anything without owner approval.

## 1. Clone (public while the temporary window lasts; normally owner-only, as the repo is private)

```sh
git clone https://github.com/rogersaucier12311-netizen/apex-core.git
cd apex-core
git log --oneline -5   # HEAD was 8577271e as of Dec 2, 2026
```

While the repo is temporarily public (Dec 8, 2026, Roger-directed),
anyone can clone it. After the revert to private, cloning requires
owner access again.

If you are working from a staged local tree instead of a clone
(e.g. `~/workspace/github-apex-core/` on the owner's machine),
work in that tree and do not push.

## 2. Orient: read these first

1. Root `README.md` — the module-by-module inventory: what each
   module is, when it was built, and its test count.
2. `AGENTS.md` — the standing rules, including the "what not to
   do" list and the AMACG interphase-detour guardrail.
3. The `README.md` inside any module you are about to touch.
4. `handoff-core/` — the reference core. If you only read one
   module, read this one.

## 3. Run the tests

Every module has a `tests/` directory, run the same way:

```sh
cd <module>
python3 -m unittest discover -s tests -v
```

Core commands (from `handoff-core/`):

```sh
cd handoff-core
python3 -m unittest discover -s tests -v
python3 -m agios.cli --db ./state/continuity.db init
python3 -m agios.cli --db ./state/continuity.db health
```

Expected results as of Dec 2, 2026: handoff-core 8/8, safe-run
10/10, xovei-router 30/30, calibration 35/35, extractor 26/26,
dual-db 10/10, graph-engine 20/20, router-cascade 22/22,
simulation 42/42, resilience 26/26, observability 8/8, one-store
32/32, triladderal 42/42, acls 35/35, rre 79/79, shed-bridge
81/81. If a module's tests fail on a clean tree, stop and report
it — do not "fix" the tests to match broken code.

## 4. Key files per module

| Module | Key files |
|---|---|
| `handoff-core/` | `agios/` package, `agios/cli.py`, `tests/`, `SHA256SUMS.json`, `docs/` |
| `safe-run/` | `bin/`, `engines/`, `ORIGINAL_SHA256SUMS.txt`, `tests/` |
| `xovei-router/` | `xovei_scoring.py`, `tests/` |
| `calibration/` | `calibrator.py`, `checker.py`, `cli.py`, `ledger.py`, `registry.py`, `golden/` |
| `extractor/` | `extractor.py`, `pdf_text.py`, `quality_gate.py`, `quarantine.py`, `tests/` |
| `dual-db/` | `dual_db.py`, `entities.py`, `near_dup.py`, `tests/` |
| `graph-engine/` | `graph_engine/` package, `tests/` |
| `router-cascade/` | `router_cascade/` package, `tests/` |
| `simulation/` | `simulation_engine.py`, `tests/` |
| `resilience/` | `resilience.py`, `store.py`, `tests/` |
| `observability/` | `jsonlog.py`, `digest.py`, `tests/` |
| `one-store/` | `one_store.py`, `entities.py`, `MIGRATION_RUN_REPORT_2026-12-02.md`, `tests/` |
| `triladderal/` | `triladderal/` package, `tests/` |
| `acls/` | `ladder.py`, `registry.py`, `resolver.py`, `tests/` |
| `rre/` | `cli.py`, `phases.py`, `plan.py`, `report.py`, `tests/` |
| `shed-bridge/` | `firmware/`, `host/`, `tests/` |
| `amacg/` | `docs/` — gateway in progress; see `AGENTS.md` guardrail |

The ~280 MB one-store database is NOT in git (GitHub's 100 MB
limit). Rebuild it on demand from the migration code in
`one-store/`; do not try to push it.

## 5. Continuity pointers

- **Continuity state lives in Supabase**, project
  **AGIOS-CONTINUITY-CORE**, project ref
  `fvdwdwpdlmicqdrxmijd`, `agios` schema — 6 tables, 188 rows as
  of Dec 7, 2026: workstreams 8, tasks 31, continuity_events 82
  (hash-chained), continuity_checkpoints 24 (v1.0–v1.4),
  source_registry 9, artifact_registry 34. RLS is deny-all on
  all 6 tables.
- **The AMACG gateway** (`amacg/`, in progress) is the intended
  multi-agent access path to that continuity mechanism.
- **The V1 build plan** lives outside this repo at
  `~/workspace/goals/agios-v1-core-build/V1_BUILD_PLAN_2026-12-01.md`
  (on the owner's machine, not in git).
- Findings and new implementation tasks go into the continuity
  mechanism, not into ad-hoc notes.

## 6. V1 status — be honest about it

V1 is NOT working end-to-end as a single system yet. Every major
piece exists as tested code; integration into one running V1 is
still open. Do not present this repo as finished V1, and keep
planned vs completed and specified vs implemented distinct in
anything you write.

## 7. Hard limits (restated from AGENTS.md)

- No pushes without owner approval.
- No production Supabase schema / RLS / auth / deployment
  changes without the owner's specific approval.
- No secrets in code, docs, or commit messages — no API keys,
  tokens, passwords, or credentials of any kind. The project ref
  above is fine; a key is not.
- Never overwrite an existing `continuity.db`.
- No route score grants permission; scores are advisory only.
- No network calls, model calls, or external actions in the core.
- Do not change repo visibility.
- AMACG guardrail: the gateway is the assignment; SIDED/SIDID
  "interphase" is a separate corpus concept, not the gateway.
  Do not repeat the Dec 8 detour.
