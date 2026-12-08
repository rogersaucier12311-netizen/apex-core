# AGIOS Multi-Agent Continuity Gateway (AMACG) — External-Capability Replacement Roadmap

**Date:** 2026-12-08
**Author:** Pax (roadmap worker, AMACG assignment, owner-authorized by Roger, Dec 8, 2026)
**Status:** ROADMAP / PLANNING ONLY — no code written, nothing pushed, no live system modified.
**Supabase anchor:** project AGIOS-CONTINUITY-CORE (`fvdwdwpdlmicqdrxmijd`, us-east-1, Free plan).
Continuity start point per the assignment: event 97 (`6746a6bb-4598-46c2-8855-578f1d74e271`)
and task `e78eb9cb-a875-4d37-8e44-90c0b6cea660`. These IDs were **not re-retrieved** in this
session (this worker has no live Supabase access); nothing in the material read here directed
any deviation from the assignment, so none was made.

## Scope boundary — read first

The AMACG is the **gateway interface** through which approved AI assets (Meta Muse, ChatGPT,
Claude, Perplexity, DeepSeek, Gemini, Kimi, and future AGIOS-owned workers) read from and
contribute to the **one shared continuity mechanism** (hash-chained events, tasks, atoms,
checkpoints) on Supabase project AGIOS-CONTINUITY-CORE.

The AMACG is **not** the "Interphase" concept. "Interphase" appears in Roger's corpus only
inside the SIDED/SIDID acronym system — "Sided Interphase Dynamic Efficient Directed" /
"Sided Interphase Dynamic Interlinking Directed" (Level 3, topology ladder, owner-confirmed
Oct 15, 2026; see `acls/`). That is a separate concept in the acronym continuity system.
This roadmap does not reframe, rename, or merge the gateway into it. A prior worker
(ChatGPT, given this same assignment first) detoured into building "the interphase"; that
detour is explicitly **not followed** here, per Roger's Dec 8, 11:16 EST clarification.

## How to read this document

- **BUILT (staged, tested)** means code exists under `~/workspace/github-apex-core/`, with
  passing tests, verified by reading its README in this session (Dec 8, 2026). Test counts
  are quoted from those READMEs.
- **SPECIFIED ONLY** means a design exists in the corpus or in a staged README's "still
  open" section, with no runnable code behind it.
- **PLANNED** means proposed in this roadmap and staged as a payload only — see
  `../staged-payloads/continuity_payloads_2026-12-08.json`. Nothing planned here is
  presented as built.
- Dependency depth: **Deep** = the build stops or loses its memory if the asset goes away
  today. **Moderate** = work slows materially or a capability is lost but the build
  continues. **Light** = replaceable with minor inconvenience.

---

## (a) Inventory of external capabilities AGIOS currently depends on

### A1. Meta Muse (Pax) — orchestration, research, code, continuity memory
- **What it does for the build:** primary builder/orchestrator. Writes and tests staged code,
  runs corpus verification, keeps cross-chat continuity (MEMORY.md, goal workspaces), operates
  the browser, drives connectors (Gmail, Drive, GitHub, Supabase reads), and coordinates
  subagents. Every staged piece in `apex-core/` was produced through this asset.
- **Dependency depth:** Deep. There is no other agent today that holds the full continuity
  record and can execute multi-step build work.
- **What breaks if it goes away:** no autonomous build coordination; continuity lives only
  in static files; browser/connector operations stop; the AMACG itself has no operator.

### A2. ChatGPT (Free plan) — bulk corpus processing, spec drafting, extraction prompts
- **What it does for the build:** processed the 544-PDF ChatGPT export into 4,568 atoms
  (completed Dec 7, ~02:40 EST, verified); authored much of the spec corpus (Parts 1–11,
  Architecture Report, master schematic v9.0); origin of the RRE v2.7 extraction prompt.
  Plus is suspended (declined $21.09 payment), so this is the Free tier.
- **Dependency depth:** Deep for corpus throughput. The largest single atom yield to date
  came through this asset.
- **What breaks if it goes away:** bulk PDF/chatlog processing stalls; the spec corpus
  stops growing; no more Free-tier large-context processing runs.

### A3. Claude — code and research (second builder)
- **What it does for the build:** code/research assistance; a Claude export watch runs every
  4 hours (per the Dec 5 briefing record). Used as a second opinion and builder on code
  tasks.
- **Dependency depth:** Moderate. No staged piece depends on Claude alone, but it is the
  only other general builder in regular use.
- **What breaks if it goes away:** loss of redundancy and of the export-watch pipeline's
  source; Muse becomes a single point of failure for build work.

### A4. Perplexity — cited web research
- **What it does for the build:** research with citations; its export (297 conversations,
  4,188 entries, Feb 12–Nov 24, 2026) is a processed corpus source. Source of several
  router-score variants (C-728 research) and of the shed-bridge runbook material.
- **Dependency depth:** Moderate. The corpus already holds its export; live cited research
  is the ongoing value.
- **What breaks if it goes away:** no more cited web research with sources attached;
  future research loses its citation trail unless RRE records one another way.

### A5. DeepSeek — early design conversations, code, ESP32 work
- **What it does for the build:** 64-conversation export (Mar–Aug 2026, ~2,300 user
  messages) is the origin corpus for APEX/AGIOS design; source conversation for the ESP32
  LoRa Dual Radio Bridge (Aug 8–9, 2026, 478 fragments). Signs in via Google.
- **Dependency depth:** Moderate (historical) / Light (current). Its value today is mostly
  the already-imported export.
- **What breaks if it goes away:** loss of one more code/design voice; a fresh export is
  still needed for Aug 20–Nov 26 chats, and that window would close.

### A6. Gemini — chat logs, extraction-engine model target
- **What it does for the build:** 119 Gemini logs sit in the "master build" corpus; the RRE
  extraction engine names Gemini as one of the models it auto-detects and adapts to.
  NotebookLM (Google) notebooks hold the "master build" research notebook RRE draws on.
- **Dependency depth:** Moderate for corpus coverage; Light as a live tool (no live Gemini
  work is recorded as load-bearing).
- **What breaks if it goes away:** the NotebookLM research notebooks become unreachable;
  the 119-log corpus slice stops growing.

### A7. Kimi — general AI assistance
- **What it does for the build:** listed among Roger's AI tools; no load-bearing staged
  piece is attributed to Kimi in the inherited record.
- **Dependency depth:** Light.
- **What breaks if it goes away:** negligible direct impact; one fewer general-purpose voice.

### A8. Supabase (hosted Postgres) — the continuity store itself
- **What it does for the build:** hosts AGIOS-CONTINUITY-CORE: the `agios` schema, 6 tables,
  188 rows (workstreams 8, tasks 31, continuity_events 82 hash-chained, checkpoints 24,
  source_registry 9, artifact_registry 34). It is the shared memory every agent is meant
  to read/write through the AMACG.
- **Dependency depth:** Deep (infrastructure). RLS is deny-all; 0 auth users; no storage;
  no Edge Functions; **no backups configured**.
- **What breaks if it goes away:** the shared continuity mechanism disappears. Local
  one-store/dual-db files survive (they are the staged mirrors), but multi-agent shared
  state ends. Free-plan limits and the missing backups are the sharpest operational risks
  in the whole inventory.

### A9. GitHub — code home and proof-of-work
- **What it does for the build:** private repo `rogersaucier12311-netizen/apex-core`
  (Handoff Core 0.1.0 pushed Dec 1, commit 11e6179d) and public `proof-of-work` repo.
  Version control, publish path, portfolio proof for freelance bids.
- **Dependency depth:** Deep for publication, Moderate for the build itself (all work is
  staged locally first under `~/workspace/github-apex-core/`).
- **What breaks if it goes away:** no push/pull, no public proof-of-work; local git
  history survives, but collaboration and the portfolio link die.

### A10. Google Drive / Docs / Sheets — corpus storage and documents
- **What it does for the build:** two accounts (roger.saucier12311@gmail.com,
  apexoverlord147@gmail.com). The apex Drive holds ~900–950 items / 5.44 GB, flat, no
  folders — including the 111-module library, the Oct 1 DeepSeek export, Takeout sets.
  Docs/Sheets hold working notes and the card inventory.
- **Dependency depth:** Deep for corpus custody. The corpus audit's unprocessed remainder
  (14,394 files / ~19.31 GiB on disk locally) is partly a copy of Drive material, but
  Drive remains the canonical store for much of it.
- **What breaks if it goes away:** loss of the canonical corpus copies, the Takeout sets,
  and the shared docs. Local disk holds a large but incomplete mirror.

### A11. Vercel — hosting
- **What it does for the build:** hosting for web surfaces (named among Roger's services;
  no staged piece in `apex-core/` depends on a Vercel deployment by name).
- **Dependency depth:** Light. Nothing in the V1 core build requires it today.
- **What breaks if it goes away:** any deployed demo/landing surface goes dark; the core
  build is unaffected.

### A12. Ollama + local models — local inference on Lenovo / phone
- **What it does for the build:** the local-first inference path. The Aug 2026 tree ships
  `ollama_healthcheck.py`; the build plan is local-first by preference. No staged
  component routes real work to a local model yet.
- **Dependency depth:** Light today (health check only), but strategically central: it is
  the only inference path Roger already owns outright.
- **What breaks if it goes away:** the local-inference option closes; every model call
  stays external and paid/rate-limited.

### A13. Syncthing — Lenovo ↔ phone file sync
- **What it does for the build:** moved the APEX_MASTER corpus (incl. the 10.57 GB
  `apex_phone_build.db` and 3.05 GB `continuity.db`) from phone to Lenovo. The
  single-writer vs append-only-merge decision for the two-device DBs is still open.
- **Dependency depth:** Moderate. It is owned, local-first infrastructure — not a vendor
  dependency in the same sense — but the two-device sync story depends on it.
- **What breaks if it goes away:** phone↔Lenovo transfers fall back to manual copy; the
  dual-device workflow stalls.

### A14. NotebookLM — research notebooks
- **What it does for the build:** the "master build" notebook is a named RRE source class;
  the RRE note and the extractor note live there.
- **Dependency depth:** Moderate for research provenance.
- **What breaks if it goes away:** the notebook-layer research context is lost unless its
  contents are extracted into atoms first (they are partially — see §(b) R-04).

### A15. Freelancer / PayPal / eBay — income rails (not AI, recorded for completeness)
- **What it does for the build:** Freelancer is where the first 3 bids were placed (Dec 2);
  PayPal/eBay move small amounts of money. These are revenue infrastructure, not model
  capability, and are **out of scope for AI replacement** — they are listed so the
  roadmap does not pretend the gateway replaces them.
- **Dependency depth:** Moderate (income) / not applicable (AI replacement).

---

## (b) Replacement candidates — per asset

For each asset: the AGIOS-owned candidate, what already exists in staged code
(verified this session), what must still be built, and what depends on the gateway
being live first.

### R-01 — Replace Muse-as-sole-orchestrator → XOVEI-routed multi-agent workforce via AMACG
- **Candidate:** the AMACG itself as the coordination surface: any approved agent
  (including future AGIOS-owned workers) claims tasks, records decisions/outcomes, and
  reads continuity through the gateway; XOVEI scores which candidate should take a task.
- **Already exists (BUILT, staged):**
  - `xovei-router/` — XOVEI Router Score v1.0, 30/30 tests. Advisory scoring only,
    **uncalibrated** (needs ≥30 real outcomes).
  - `router-cascade/` — cascade routing with verifier, BM25 bucketing (170 exemplars),
    health table + circuit breaker, hash-chained JSONL ledger, 22/22 tests. Handlers in
    tests/demo are toy callables; **no real candidates yet**.
  - `handoff-core/` — task claim/approval machinery (`workforce.claim_task`,
    `approvals.require_approval`), hash-linked SQLite ledger, 8/8 tests. Routing
    decisions + outcomes now recorded in the ledger (Dec 2 workstream B).
  - `calibration/` — outcome store, checker, bounded auto-calibrator, sentinel golden
    set (25 cases), per-component loops, 71/71 tests. **Uncalibrated; no real outcomes.**
- **Must be built:** the AMACG service itself (Phase 0); a real workforce worker that
  claims and executes gateway tasks; handler adapters mapping cascade candidates to real
  workers (local model, extractor, RRE runner); outcome recording wired end-to-end so
  calibration ever gets its 30 outcomes.
- **Gateway dependency:** TOTAL — this replacement *is* the gateway working. Nothing
  here internalizes until Phase 0 is live.

### R-02 — Replace ChatGPT bulk corpus processing → local extractor + store pipeline
- **Candidate:** `extractor/` + `dual-db/`/`one-store/` run locally (Lenovo/phone),
  results landed in the continuity mechanism through the gateway.
- **Already exists (BUILT, staged):**
  - `extractor/` — content-addressed atom IDs, cross-run checkpoint dedup (2nd run
    emits 0 new atoms), real stdlib PDF extraction, quality gate + quarantine,
    36/36 tests. Proven on a real run: 7,615 atoms from 37 corpus files, 0 duplicates.
  - `dual-db/` — canonical pair (`atomic_library.db` + `continuity.db`), FTS5 search,
    read-back solved, near-dup (Jaccard/SimHash) + entity identity + review queue,
    48/48 tests.
  - `one-store/` — N-04-approved single-file migration of the pair with real FKs,
    versioned/migratable schema, 32/32 tests; 7,615-atom re-extraction reproduced the
    pair with zero drift.
  - `safe-run/` — RC-1/C-709 guarded-pipeline fixes, 17 tests (incl. refusal logging).
- **Must be built:** scale-up to the full remainder (14,394 files / ~19.31 GiB; 638 PDFs;
  40 RSOS DB copies ~3.56 GB) — bulk-load cost unmeasured beyond 7,615 atoms; the
  rebuild-vs-migrate call for the duplicated 42,704-row RSOS library (C-673 canonical
  state; C-199 legacy importers, ≥8 schemas) still needs the Lenovo audit and a legacy
  DB to map from; Batch 0 ingest-cost fixes (footer strip, candidate cap, batched
  commits) before any large ingest; a gateway ingest path so atoms land in Supabase
  continuity, not only in local SQLite.
- **Gateway dependency:** PARTIAL. Extraction itself runs locally with no gateway; landing
  atoms + provenance in the shared Supabase mechanism needs the gateway event-append API
  (Phase 0/1).

### R-03 — Replace Claude-as-second-builder → second local worker + calibration
- **Candidate:** a second AGIOS-owned worker (same workforce machinery as R-01) plus the
  calibration loop as the "second opinion" — disagreement between router proposal and
  outcome record, surfaced in reports rather than a second chat window.
- **Already exists (BUILT, staged):** same as R-01 (`xovei-router/`, `router-cascade/`,
  `calibration/`, `handoff-core/`).
- **Must be built:** the worker itself; a disagreement/REVIEW surfacing path (calibration
  REVIEW proposals already exist — they need a reader, i.e. the digest or gateway read
  API); the Claude export watch replaced by a gateway-side watch that records export
  availability as continuity events.
- **Gateway dependency:** TOTAL for the worker half; the calibration half already runs
  locally.

### R-04 — Replace Perplexity cited research → RRE executable + local corpus search
- **Candidate:** `rre/` runs the 8-phase methodology over the local corpus and records
  external prior art with citations; FTS5 search over the one-store replaces
  keyword/topic search of notebooks.
- **Already exists (BUILT, staged):**
  - `rre/` — RRE v2.0 as a runnable stdlib tool: plan/check/report/status, 46-file map,
    45-vector registry, 9 external prior-art entries with disagreements recorded,
    79/79 tests. State is one local JSON file per run; no web fetching, no NotebookLM
    access, no database.
  - `dual-db/` / `one-store/` — FTS5 full-text search over atom content (proven by test).
  - `graph-engine/` — deterministic typed edges, BFS/path/components, chains as composite
    atoms, SQLite persistence, 20/20 tests. Working graph core only — **not the full
    AAGE** (no quadrants, no 32-integration model; those remain specified-only).
- **Must be built:** a citation trail that survives outside a single RRE run file (land
  RRE findings as atoms + ledger events via the gateway); NotebookLM notebook extraction
  into atoms before that source can be dropped; a web-fetch adapter is deliberately NOT
  part of this candidate (see §(d) gap G-02) — RRE's "external prior art" entries are
  hand-recorded, not fetched.
- **Gateway dependency:** PARTIAL. RRE runs locally today; shared, citable research memory
  needs the gateway (Phase 1/4).

### R-05 — Replace DeepSeek design voice → corpus + simulation plan candidates
- **Candidate:** the corpus itself (already imported) queried through the graph/store,
  plus `simulation/` plan candidates as the "what-if" voice DeepSeek's design chats
  provided.
- **Already exists (BUILT, staged):**
  - `simulation/` — Simulation Engine v1: RSE branch scoring + confidence, R-08 PART 15
    branch model, anomaly taxonomy + reversion, Monte Carlo (seeded), hard policy
    (plan candidates only, never execution), 42/42 tests. **Uncalibrated; no real-world
    models; no agent swarm; C-742 Risk-term sign convention still open (needs Roger).**
  - `graph-engine/`, `one-store/` search — as R-04.
- **Must be built:** wiring simulation outputs into the gateway as plan-candidate events;
  the Aug 20–Nov 26 DeepSeek export still needs pulling (a live-account step, not a
  build step); nothing else — this is mostly a "stop depending" item, not a build item.
- **Gateway dependency:** LOW. The value is already local; gateway landing is a
  nice-to-have (Phase 4).

### R-06 — Replace Gemini / NotebookLM → local notebook extraction + RRE
- **Candidate:** extract NotebookLM notebook contents into atoms (via `extractor/`) and
  run RRE over them; the notebooks then become ordinary corpus sources.
- **Already exists (BUILT, staged):** `extractor/` (incl. real DOCX/PDF readers),
  `rre/` (NotebookLM notebooks are a named source class).
- **Must be built:** a NotebookLM export/pull step (live-account step); an extractor pass
  for notebook formats as exported; verification that the "RRE note" and "extractor note"
  contents are atomized with provenance.
- **Gateway dependency:** LOW (extraction is local); landing atoms needs Phase 1.

### R-07 — Replace Kimi → no dedicated replacement; absorbed by R-01/R-04
- **Candidate:** none needed. Kimi's load is Light and generic; the workforce + RRE
  cover it once live.
- **Already exists:** n/a. **Must be built:** nothing specific. **Gateway dependency:** none.

### R-08 — Replace Supabase-as-host → self-hosted continuity mirror (NOT a full replacement)
- **Candidate:** the one-store file as the primary local store, mirrored to Supabase
  through the gateway; local SQLite remains the durable record if Supabase is
  unreachable. This is **mirroring, not replacement**: the shared multi-agent state
  still needs a reachable server.
- **Already exists (BUILT, staged):** `one-store/` (single file, FK-enforced, backup +
  restore drill proven), `dual-db/` backup discipline, `handoff-core/` ledger.
- **Must be built:** the mirror/sync adapter (one-store ↔ Supabase `agios` schema) with
  conflict rules; **backups for Supabase itself** (none configured — the single most
  urgent operational gap, and it needs only an owner-approved backup routine, not new
  code); the single-writer vs append-only-merge decision for the Lenovo/phone pair
  (still open per the calibration README); a second reachable host if Supabase itself
  must go (see §(d) gap G-04).
- **Gateway dependency:** TOTAL — the mirror *is* a gateway function (Phase 0/1).
- **Honest note:** self-hosting the shared store on the Lenovo trades Supabase's
  availability for a single laptop in northern Maine with no backup today. That trade
  must be Roger's call, with numbers, not an assumption in this roadmap.

### R-09 — Replace GitHub-as-code-home → local git + self-hosted mirror
- **Candidate:** local git (already the staging truth — `~/workspace/github-apex-core/`
  is a git tree) plus a self-hosted remote (e.g. Gitea on the Lenovo, or a second
  machine) as the push target; GitHub stays as the public proof surface until the
  mirror is proven.
- **Already exists (BUILT, staged):** the publish tree itself; no git-server code is
  staged and none is claimed.
- **Must be built:** the mirror host + push discipline; a decision on what "public
  proof-of-work" means without GitHub (a static site from the Lenovo, or keep GitHub
  for public proof only — the likely pragmatic split).
- **Gateway dependency:** NONE. This is independent of the gateway.
- **Honest note:** git is already local and owned; only the *remote* is external.
  This is the cheapest replacement on the list and also the least urgent.

### R-10 — Replace Google Drive/Docs/Sheets as corpus custody → local cold copy + one-store index
- **Candidate:** the local disk copy (14,394 files / ~19.31 GiB inventoried Dec 7) as the
  working corpus, indexed in the one-store, synced phone↔Lenovo by Syncthing; Drive
  becomes a backup, not the canonical store.
- **Already exists (BUILT, staged):** `extractor/` + `one-store/` + FTS5 (the index);
  the Dec 7 inventory of the local remainder.
- **Must be built:** dedup pass over the 14,394 files (disk footprint ≠ unique content);
  a completeness check against Drive (the Nov 18 Takeout set is incomplete — archive 3
  missing parts 001, 002, 004 — do not delete any Drive Takeout until a complete copy
  exists elsewhere); a Sheets/Docs replacement for the *working* documents (the
  one-store + Markdown files in the goal workspaces already serve this for build docs;
  a spreadsheet replacement is not staged anywhere).
- **Gateway dependency:** LOW. Indexing is local; registering corpus sources in the
  Supabase `source_registry` needs the gateway (Phase 1).
- **Honest note:** Google Sheets as a live collaborative spreadsheet has no staged
  replacement at all (see §(d) gap G-05).

### R-11 — Replace Vercel hosting → Lenovo-served static surfaces
- **Candidate:** static hosting from the Lenovo (or the shed node once the bridge is
  verified) for demo/landing pages.
- **Already exists (BUILT, staged):** `shed-bridge/` firmware + host tooling, 81/81
  host-side simulation tests — **never run on real hardware**; the shed system verdict
  in the corpus is still NOT RUNNING.
- **Must be built:** hardware verification of the bridge (radio driver, two-node link
  through the shed wall, WiFi STA join from the shed); the NAT/repeater stages (M16/M17,
  specified-only); any actual web serving from the Lenovo.
- **Gateway dependency:** NONE for hosting; the bridge matters to the gateway only as a
  reachability path for a shed-side worker (Phase 6).

### R-12 — Grow Ollama local inference → the local-model candidate behind XOVEI
- **Candidate:** local models on the Lenovo (Ollama) registered as ordinary XOVEI
  candidates with measured cost (time/battery/compute), tried cheapest-first by the
  cascade, verified by stdlib verifiers, with outcomes feeding calibration.
- **Already exists (BUILT, staged):** `ollama_healthcheck.py` (Aug 2026 tree);
  `router-cascade/` (cheapest-first, verifier-gated escalation, health table);
  `resilience/` (timeouts, retry budget, circuit breaker, bulkhead, 26/26 tests);
  `observability/` (JSON logs + daily digest, 8/8 tests).
- **Must be built:** handler adapters from cascade candidates to real Ollama calls;
  real `cost` values (measured, not the 1.0 default); an eval harness comparing local
  outputs against the external baselines on real tasks; the calibration outcomes to
  ever fit the router (≥30 checked outcomes per component).
- **Gateway dependency:** PARTIAL. Local inference runs without the gateway; routing
  decisions + outcomes become shared continuity only through it (Phase 3/5).

### R-13 — Replace Perplexity/ChatGPT *answering* with local synthesis → NOT credible yet
- **Candidate:** none at V1 scope. The honest statement is in §(d) gap G-01: frontier
  open-ended reasoning, code generation, and long-context synthesis have no AGIOS-owned
  replacement in staged code, and local small models are a weak substitute. This row
  exists so the gap is a tracked item, not a silent omission.
- **Already exists:** nothing that generates novel reasoning or code. `simulation/`
  ranks caller-supplied factors; `rre/` organizes findings a human/model supplies;
  `extractor/` extracts what is already written.
- **Must be built:** everything — model hosting, eval, guardrails, and the data to fit
  them. That is a Phase 5/6 research program, not a build task, and it must not be
  scheduled before the gateway, the store, and calibration are proven with real
  outcomes.
- **Gateway dependency:** n/a — blocked on capability, not on the gateway.

---

## (c) Ordered internalization sequence

**Phase 0 — AMACG foundation (first; everything else hangs off it)**
- T01–T05 in the staged payloads: gateway auth/service-role bridge, event-append API,
  task claim/complete API, read/query API, audit + provenance verification endpoint.
- Why first: every other replacement lands its shared state through the gateway. Without
  it, each staged component stays a local file only, and multi-agent continuity does not
  exist. Note the hard constraint: **no production schema, RLS, auth, secret, or
  deployment changes without specific owner approval** — Phase 0 is therefore staged as
  design + approval-gated implementation tasks, not as changes made here.
- Exit criteria: an approved agent can append an event and claim a task through the
  gateway; the hash chain still verifies end to end; RLS still denies everything except
  the approved gateway path.

**Phase 1 — Continuity and memory (the memory moves first)**
- One-store ↔ Supabase mirror (T06); handoff-core ledger sync adapter (T07); gateway
  ingest path for extractor atoms (T08's landing half).
- Why second: memory is the dependency every other phase reads. Once continuity is
  shared and mirrored, losing any single AI asset stops being a memory-loss event.
  Also in this phase: Supabase backups configured (operational, owner-approved) — the
  cheapest risk reduction in the whole roadmap.
- Depends on gateway live: yes (event-append + read APIs).

**Phase 2 — Corpus pipeline at scale (the knowledge moves)**
- Full-corpus canonical ingest (T08); legacy importers C-673/C-199 (T09); local corpus
  search replacing NotebookLM/Drive search (T10); NotebookLM extraction (R-06).
- Why third: with the store + gateway live, extraction output has somewhere shared to
  land. Batch 0 ingest-cost fixes come before any large ingest (Dec 7 audit priority).
- Depends on gateway live: partially — extraction runs locally; landing + source
  registration need Phase 0/1.

**Phase 3 — Routing and orchestration (the coordination moves)**
- XOVEI calibration with real outcomes — the 30-outcome gate (T11); cascade with real
  local-model candidates (T12); workforce claim/execution loop via gateway (T13).
- Why fourth: routing is only fittable once real decisions + outcomes flow through the
  gateway (Phases 0–1 generate that data). Calibrating before then would be fitting
  noise. The router stays advisory throughout — scores never grant permission.
- Depends on gateway live: yes (task claim API + outcome recording).

**Phase 4 — Research and planning (the thinking tools move)**
- RRE runs via gateway (T14); simulation plan-candidate service via gateway (T15);
  graph query service via gateway (T16).
- Why fifth: these are the highest-value *internal* tools, but they consume the corpus
  and the store built in Phases 1–2, and their outputs are only trustworthy once
  provenance is gateway-recorded.
- Depends on gateway live: yes for shared outputs; the tools already run locally.

**Phase 5 — Local inference (the model moves, partially)**
- Ollama local-model candidate behind XOVEI + eval harness (T17); local-model
  code-assist evaluation vs external baselines (T18).
- Why fifth (late): local small models are the weakest substitute on the list. Running
  this before calibration exists would produce unmeasured claims about quality. The
  eval harness is the deliverable that matters — a local model with measured quality
  beats an assumed one.
- Depends on gateway live: partially (routing/outcomes); the eval itself is local.

**Phase 6 — Hosting and distribution independence (last)**
- Self-hosted git mirror (R-09, no staged task — decision + setup, not a gateway build);
  shed connectivity hardware verification + gateway reachability from the shed (R-11);
  Drive-independence completeness (R-10 tail).
- Why last: lowest impact on the build itself, highest hardware/time cost, and the
  shed bridge is unverified on real hardware. Nothing in Phases 0–5 waits on it.
- Depends on gateway live: no — except a shed-side gateway worker, which is optional.

**Sequencing rule of thumb:** gateway → memory → knowledge → coordination → thinking
tools → models → hosting. Each phase's exit criteria are the next phase's entry
criteria. No phase is declared done on the basis of staged code alone — only on a
run against the live gateway/store with verified output.

---

## (d) Honest gaps — no credible internal replacement yet

**G-01 — Frontier LLM reasoning and code generation. (Biggest gap.)**
No staged code generates novel reasoning, designs systems, or writes non-trivial code.
`simulation/` ranks caller-supplied numbers; `rre/` organizes findings supplied to it;
`extractor/` extracts existing text; `xovei-router/` scores candidates. A local Ollama
model is the only candidate path, and it is unmeasured, small, and runs on a Lenovo AIO
and a phone. What it would take: a hosted or local model with measured quality on
Roger's actual tasks (the Phase 5 eval harness is the first step, not the answer), plus
guardrails (verifiers, approvals, calibration) that are themselves still unproven at
scale. Until then, Muse/ChatGPT/Claude remain load-bearing for all generative work, and
the gateway's job is to make their *outputs* owned (landed in continuity), even while
their *reasoning* is rented.

**G-02 — Live web search and citation.**
Nothing staged fetches the web. RRE's 9 external prior-art entries are hand-recorded;
the router-cascade has no web candidate; the extractor reads local files only. A
replacement would need a search index or a search-API dependency (which just moves the
dependency), plus a citation store. Perplexity stays the cited-research source until
then. Mitigation available now: record every external source consulted as a continuity
event with URL + retrieved date, so the citation trail is owned even if the search is
not.

**G-03 — Model training / fine-tuning.**
No training code, no training data pipeline, no eval set of meaningful size exists in
staged code. Calibration tunes router *weights*, not models. Fine-tuning a local model
on Roger's corpus is a research program (data curation, compute, eval) with no owner
decision behind it yet. Do not schedule it before Phase 5's eval exists.

**G-04 — A second reachable host for shared state.**
If Supabase itself must go, the only fallback host is the Lenovo — one machine, no
backup today, in a metal-shed/WiFi-constrained home setup. True independence needs a
second reachable node (a cheap VPS, the shed host, or a peer machine) plus the
single-writer/merge decision for multi-device DBs. That is an owner decision with a
cost attached, not a code task.

**G-05 — Live collaborative spreadsheets (Google Sheets).**
No staged replacement exists for Sheets as a live spreadsheet. Build docs have moved
to Markdown + the one-store, but any live sheet workflow (card inventory pricing,
budgets) still needs Sheets or a manual equivalent. Smallest credible path: CSV +
one-store tables + a read-only sheet renderer — specified here, built nowhere.

**G-06 — Identity verification and account-bound actions.**
Freelancer identity verification, account sign-ins, and any action only Roger can do
in person (gov ID, proof of address) cannot be internalized by any gateway design.
Recorded so the roadmap is not mistaken for claiming otherwise.

**G-07 — The full AAGE (4-quadrant atoms, 32 integrations).**
The full AAGE per Roger's Oct 15 definition (each atom divided into 4 quadrants with
stretchable connectors, 32 integrations per atom) is specified-only; the corpus search
found AAGE absent from the connected corpus, and `graph-engine/` implements only the
graph core + chains. The 32-integration model has no source material to build from.
It is a gap in the *system design*, not only in code, and needs either source material
or a Roger decision to design it.

**G-08 — Tri-Ladderal promotion math and the ACLS mechanism choice.**
`triladderal/` is a binding skeleton + validator (42/42 tests); promotion math and the
triadic equations have zero attestations and were not invented. `acls/` is a
registry/resolver skeleton (35/35 tests); the mechanism choice among the five specified
shapes (null shell + founder seeding, CLES, IPCL, P-12/P-13, FILE 20 list) is still
open for Roger. Both are specified-only at the layer that matters, and both gate
Phases 3–4 work that assumes them.

---

## Traceability

- Every staged task in `../staged-payloads/continuity_payloads_2026-12-08.json` names
  the roadmap item it implements in its `metadata.roadmap_ref` (e.g. `R-02`, `G-01`).
- Every phase/milestone event in the same file names its phase.
- No secrets appear in this document or in the payloads. No historical hashes are
  fabricated: payload event hashes are marked `TO_BE_COMPUTED_AT_INSERT`.
- Sources verified this session (Dec 8, 2026): the READMEs of all 16 staged components
  under `~/workspace/github-apex-core/` (root, handoff-core, xovei-router, calibration,
  extractor, dual-db, graph-engine, router-cascade, simulation, resilience,
  observability, one-store, triladderal, acls, rre, shed-bridge, safe-run) and the
  inherited Dec 7, 2026 verification record in the assignment brief.
