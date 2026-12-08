# AGIOS Workforce — Standing Specification (v1.0, 2026-12-08)

Owner: Roger Saucier. Coordinator: Pax (Meta Muse, main agent).
Status: WORKING SPEC — Batches 1–2 complete Dec 8, 2026 (staged; Pax final
check pending). Staged only; no production change is authorized by this
document.

## 0. Why this exists

Roger directed Dec 8, 2026: build/generate 10–20 worker agents that work
simultaneously on different aspects of the AGIOS build and the Apex
Strategies business plan, collaborating when necessary, with all completed
work triple-checked by independent workers and finally by Pax, and
everything logged into the continuity mechanism and the backups. This
applies to all current and future work. This spec is the standing rule
that governs every batch spawned under it.

Standing owner direction behind it (chatlog):
- "work as many different build aspects as you can at once with different
  workers, research, code writers, testers, etc..." (Dec 2, 2026)
- "spawn more bots duplicates if necessary to expedite the work progress"
  (Dec 2, 2026)

## 1. Grounding — where the roles come from

Roles are NOT invented from scratch. They are grounded in Roger's own
sources, in this precedence order:

1. `APEX_AGIOS_COMPLETE_SYSTEM_BUILD_AND_AGENT_WORKFORCE_SPEC-4.md`
   (corpus, drv-b007) — §9 Agent Registry (machine-readable registry of
   every AI worker, tool worker, workflow platform, human/manual
   endpoint; fields: agent_id, agent_name, agent_class, runtime,
   provider, location, model, capabilities, tools, mcp_servers,
   input_types, output_types, data_classes, filesystem_scope,
   network_scope, git_scope, execution_scope, cost_model, rate_limit,
   latency_class, human_approval, sandbox, parallelism, health_check,
   fallback_agents, provenance) and §10 Agent Classification:
   - Class A — Local AI workers (LOCAL_REASONER, LOCAL_RESEARCHER,
     LOCAL_EXTRACTOR, LOCAL_CLASSIFIER, LOCAL_DOCUMENT_AGENT,
     LOCAL_CODE_ANALYST, LOCAL_ROUTER; Ollama/local runtime; data
     class A / PRIVATE-LOCAL)
   - Class B — Coding agents (GitHub Copilot CLI, Aider, Codex,
     OpenHands; operate only on explicitly assigned repositories)
   - Class C — MCP / tool workers (GitHub, Figma, Chrome, Databases,
     Terraform, Slack, Stripe, etc.; capabilities exposed through
     controlled interfaces only)
   - Class D — Workflow engines (n8n and similar)
2. Handoff Core 0.1.0 workforce discipline
   (`~/workspace/github-apex-core/handoff-core/`, `agios/workforce.py`,
   `agios/approvals.py`): task claims go through `claim_task(db_path,
   task_id, role, role_capabilities)`; approvals go through
   `approvals.require_approval`; scores never grant permission; the
   hash-linked event ledger is the sole event authority; no network
   calls, model calls, cloud services, external actions, or file
   deletion in the core.
3. The AMACG design (`amacg/docs/DESIGN_2026-12-08.md`): 10 operations,
   agent identity & permissions (§2), staging gate (§6.4).
4. The AMACG reconciliation
   (`AMACG_RECONCILIATION_2026-12-08.md`): criterion gaps that are
   work items, not decisions (bootstrap mode, rollback plan,
   per-workstream scope, audit atomicity, MCP-on-Edge-Functions vs
   local service, hash-chain policy proposal "genesis at 99").
5. The V1 build plan (`V1_BUILD_PLAN_2026-12-01.md`): steps 0–6 and the
   owner-decisions table (§5).
6. The replacement roadmap (`amacg/docs/REPLACEMENT_ROADMAP_2026-12-08.md`):
   phases 0–6, R-01..R-13, gaps G-01..G-08.
7. IP-001 v0.4 and MONEY_ROUTES_2026-12-01.md (business plan).

Governing doctrine from the spec (verbatim in spirit): AGIOS owns state,
policy, routing, task decomposition, provenance, and approval. AI agents
perform bounded work. MCP/tool integrations expose bounded capabilities.
Git records reviewed source. The human controls irreversible external
effects.

## 2. Roles (14 — within Roger's 10–20 range)

Each role has: an ID, a spec class (§1.1), a lane, inputs, outputs, and
what it must NOT touch. Roles are stable; individual workers are
spawned per batch under a role.

| ID | Role | Class | Lane | Must NOT touch |
|----|------|-------|------|----------------|
| W-GW-HTTP | Gateway HTTP adapter engineering | B | gateway | Existing gateway files; any service_role key; anything beyond localhost |
| W-GW-MCP | MCP-on-Edge-Functions design | A | gateway | Any deployment; production DDL; any assumed MCP endpoint |
| W-GW-SEC | Gateway security / RLS review | B | gateway | Existing gateway files (new files only); live Supabase |
| W-ROUTER | Router / XOVEI calibration harness | B | routing | Calibration weights/thresholds; auto-apply; any un-checked outcome |
| W-TRI | Tri-Ladderal research (options draft) | A | research | The definition decision (Roger's); Q2/Q6/E6 adoption as decided |
| W-ACLS | ACLS research (mechanism options draft) | A | research | The mechanism decision (Roger's); any invented expansion |
| W-DEDUP | Batch 3 content-hash dedup | B | corpus | Any corpus file content (read-only); the full ~19 GiB remainder in one run |
| W-OCR | OCR options research (11 failed PDFs) | A | corpus | Bulk OCR; any install; any corpus file or run DB |
| W-FOOTER | Footer-strip cleanup pass | B | corpus | The stored ChatGPT run DB / stored atoms (copies only) |
| W-CUTOVER | One-store cutover readiness | A | store | Cutover execution; agios_store.db; CANONICAL_STORE.json |
| W-BOOT | Bootstrap / assets integration | B | continuity | Existing bootstrap/ or assets/ files; the human approval gate; the ledger (no forged events) |
| W-LMARENA | LMArena workflow validation | A | research | Any sign-in, scrape, automation, or reverse-engineered endpoint |
| W-IP | IP / business-plan bump | A | business | v0.4 register (new file only); P07 (stays open); any invented valuation |
| W-LOG | Continuity logging | A | continuity | Live Supabase (staged payloads only); any production write |

## 3. Lanes

- **gateway** — AMACG gateway code, design, security.
- **routing** — XOVEI router, cascade, calibration.
- **research** — Tri-Ladderal, ACLS, LMArena, OCR options (drafts for
  owner rulings, never decisions).
- **corpus** — extraction, dedup, cleanup, ingest readiness.
- **store** — one-store, cutover readiness, dual-db.
- **continuity** — bootstrap, assets, logging, handoffs.
- **business** — IP-001, MONEY_ROUTES, Apex Strategies plan.

A worker owns one lane per batch. Cross-lane collaboration happens
through the coordinator (Pax or a batch coordinator), never by one
worker editing another lane's files.

## 4. Triple-check protocol (standing rule)

Every worker deliverable is checked by TWO independent workers who did
not produce it (different agents, checking the actual files/tests,
re-running the tests themselves), and only then reported to Pax for the
final check. A deliverable is NOT "done" until both independent checks
pass AND Pax verifies it.

- Checker A and checker B are assigned per deliverable by the batch
  coordinator; a checker never checks its own work.
- Checkers re-run the tests themselves; they do not take the producer's
  word for test results. For docs, they verify every cited file/section
  exists and every quoted number against its source.
- If a check fails, the work goes back to the producer with the failure
  written down — never silently fixed by the checker.
- Per-deliverable record (kept in the batch report): producer, checker A,
  checker B, check results, what failed and was fixed.
- Pax's final check is the third check: Pax re-runs or spot-verifies and
  only then marks the item verified.

## 5. Continuity-logging rule (standing rule)

Every completed-and-verified item gets a staged continuity payload in
the style of
`~/workspace/github-apex-core/amacg/staged-payloads/continuity_payloads_2026-12-08.json`
(tasks + events with explicit UUIDs, provenance, and
`TO_BE_COMPUTED_AT_INSERT` hashes where applicable) in a new staged
payloads file per batch, plus a backup note (what was backed up, where,
verified how).

- NO live Supabase writes, NO GitHub pushes, NO production changes of
  any kind — staged only. Pax handles uploads and pushes with owner
  approval.
- Staged payloads reference live rows only by IDs actually read; never
  claim a staged task is live.
- The hash chain is NULL in stored Supabase data (declared, not
  implemented). Never backfill hashes. New integrity metadata only
  after verified design + explicit owner approval.

## 6. Standing constraints (all workers, all batches)

- Stdlib-only Python for code; every code change has tests and the
  tests are run by the producer AND re-run by both checkers.
- No secrets anywhere (no API keys, tokens, passwords, credentials).
- No interface detour: "interphase" is a misspelling of "interface"
  (owner ruling Dec 8, 2026 — see §9.7). There are two distinct
  interfaces: (a) the SIDED/SIDID interface, part of the Tri-Ladderal
  system; (b) the gateway/continuity interface, how assets access the
  mechanisms and storage locations. The gateway is the gateway; never
  route through (a) to reach (b), and never treat (b) as a Tri-Ladderal
  item.
- Planned vs completed and specified vs implemented kept strictly
  distinct. Never claim to have inspected something not actually read.
  Never present V1 as working end-to-end (it is not).
- Owner decisions are NEVER assigned to workers: Tri-Ladderal family
  pick, ACLS mechanism, C-742 Risk-term sign, hash-chain policy,
  cutover execution, any production change, P07 identity. Researchers
  draft options for Roger; nobody decides them.
- Do not duplicate already-built work: the AMACG gateway (145/145
  tests), the 6 build lanes (Dec 8), the corpus review (Dec 8). Build
  on them.

## 7. How future batches are spawned

1. The coordinator (Pax or a delegated batch coordinator) picks the
   next items from: the continuity tasks (live Supabase + staged
   payloads), the V1 build plan's remaining steps/open follow-ons, the
   reconciliation gaps, and the roadmap phases.
2. Each item is assigned to one role (or split across roles by lane).
   One worker per assignment; duplicate workers only to expedite, per
   Roger's direction.
3. Workers run simultaneously; the coordinator collects results,
   assigns checkers (two per deliverable), and only then reports to
   Pax.
4. W-LOG assembles the staged payloads file for the verified items.
5. The batch report records: roles used, worker → assignment → result,
   triple-check record per deliverable, what is blocked on owner
   decisions, and the next batch.

## 8. Batch 1 record — 2026-12-08 (first batch under this spec)

All 13 producers completed by 18:48 UTC. Every deliverable received
two independent checks. All 13 passed both checks (WF-12 passed after
one PARTIAL FAIL and a fix-up — see below). Fix-ups WF-12b, WF-02b/c,
WF-13b re-verified PASS by CK-R; WF-02d re-verified PASS by CK-R2
(after WF-LOG wrote the payloads file, which records WF-02d as
"pending re-check" — that entry is superseded by CK-R2 PASS here).
W-LOG assembled the staged payloads file (24 tasks, 5 events) +
backup note. Pax final check still pending at the time this record
was written.

### Producers

| Worker | Role | Assignment | Result |
|--------|------|-----------|--------|
| WF-01 | W-GW-HTTP | HTTP adapter for local gateway | Done: `amacg/http_adapter.py` + 40 tests; amacg suite 216/216; localhost-only, Bearer scrypt TokenStore; no existing gateway file modified, no service_role key held |
| WF-02 | W-GW-MCP | MCP-on-Edge-Functions design | Done: `amacg/docs/MCP_EDGE_DESIGN_2026-12-08.md` (471 lines); 11 tools named exactly as event 97's capabilities; bootstrap tool closes criterion-3 gap; auth carried over (scrypt keys, no Supabase Auth); approval checklist A1–A9; staging gate extended G1–G12; nothing deployed; rollback plan still unwritten |
| WF-03 | W-GW-SEC | Gateway security / RLS review + scope module | Done: `amacg/docs/SECURITY_REVIEW_2026-12-08.md` + `amacg/gateway/scope_enforcement.py` (31 tests, NOT wired in); findings H1–H3/M1–M6/L1–L4; H1 no auth in built code; H2 scope not enforced; M1 audit atomicity gap |
| WF-04 | W-ROUTER | Outcome-collection harness | Done: `router-cascade/outcome_collection.py` + 19 tests; cascade suite 52/52; gate 0/30 UNCALIBRATED; no live calibration DB; no weights changed |
| WF-05 | W-TRI | Tri-Ladderal definition options | Done: `hidden_files/TRILADDERAL_DEFINITION_OPTIONS_2026-12-08.md` (~54 KB, 12 families F-1–F-12); draft recommendations only (1D, 2A, 3C, 4B, 5A); new findings: F-1 now has content; triadic arity-3 attested (141055); SIDED/SIDID wording conflict (Oct 15 "Interphase/Directed" = 0 PDF hits vs Architecture Report "Interface/Distributor"); P-4 one-sided (Transcendental 5 files, Transitional 0) |
| WF-06 | W-ACLS | ACLS mechanism options | Done: `hidden_files/ACLS_MECHANISM_OPTIONS_2026-12-08.md` (220 lines); six options (null shell, CLES, IPCL, P-12/P-13, FILE 20, composed); seed list SIDED/SIDID/TRIAD Oct 15; draft recommendation Option 1 now + Option 3 retrieval in parallel; no new ACLS evidence in Dec 8 review |
| WF-07 | W-DEDUP | Batch 3 content-hash dedup tool | Done: `dual-db/dedup.py` + 29 tests; dual-db suite 105/105; read-only by construction; sample `work/drv_b006/text`: 95 unique / 10 duplicate pairs, 4.8%; also updated `dual-db/README.md` (76/76 → 105/105) |
| WF-08 | W-OCR | OCR options for 11 failed PDFs | Done: `hidden_files/OCR_OPTIONS_2026-12-08.md` (21 KB); 11 failed PDFs are 7 distinct docs; 5 recoverable via pdftotext now; 364.pdf blank; 534.pdf handwriting (Tesseract garbage); Tesseract 5.3.4 installed; extractor filter-gap root cause (ASCII85) |
| WF-09 | W-FOOTER | Footer-strip tool + sample measurement | Done: `extractor/footer_strip.py` + 31 tests; extractor suite 67/67; sample 491/500 atoms with footer, 0 remaining, 8 damage-flagged; the 4,568 stored atoms NOT cleaned |
| WF-10 | W-CUTOVER | Cutover-readiness report (read-only) | Done: `one-store/CUTOVER_READINESS_2026-12-08.md` (387 lines); C-1..C-10 ALL PASS in both states; store sha256 `6c06d055…ad4f` unchanged; F2 divergence pinned (82/84/56/1); mutual merge cycle found (`atom_0dfa6bd8078bc026` / `atom_a574280c4666b587`); Batch 0 never ported to `one-store/near_dup.py`; `NEAR_DUP_RULE_VERSION` lives in `one_store.py:151`; cutover NOT executed |
| WF-11 | W-BOOT | Bootstrap/assets integration loop | Done: `bootstrap/asset_loop.py` + 16 tests; bootstrap 34/34, assets 40/40; human gate enforced; outcomes to `bootstrap_runs.jsonl`, not the ledger |
| WF-12 | W-LMARENA | LMArena workflow validation | Done: `amacg/docs/LMARENA_VALIDATION_2026-12-08.md`; no official public LMArena MCP/webhook/embedding; official API outbound-only (4 endpoints); rebrand LMArena → Arena (`arena.ai`, `platform.arena.ai`, `api.arena.ai`); Agent Mode connectors (Oct 27, 2026) are inbound, not an integration path; Muse remote-MCP capability partially answered via third-party guides (AnythingMCP, CData), not Meta official docs; draft workflow stands |
| WF-13 | W-IP | IP-001 v0.5 draft + MONEY_ROUTES addendum | Done: `files/IP-001_MASTER_IP_INVENTORY_DRAFT_2026-12-08-v05.md` + `files/MONEY_ROUTES_STATUS_2026-12-08.md`; P06/M14 label correction applied (M14 is OMCAS `AuditProvenancePort` `atom_c7759ab955972f7e`); v0.4 untouched; P07 still open; no invented valuations; 18 tasks NOT claimed live (stated as in-progress/unconfirmed as of 12:52 EST — superseded by the completed upload, see §5 note: 52 tasks / 229 rows live) |

### Triple-check record

| Deliverable | Producer | Checker A | Checker B | Outcome |
|-------------|----------|-----------|-----------|---------|
| HTTP adapter | WF-01 | CK-A PASS (5 findings recorded: TokenStore outside design schema; scope still not wired; empty-store guarantee CLI-only; auth-failure indistinguishability status+code only; L1 error stripping not fully satisfied) | CK-B PASS | PASS |
| MCP Edge design | WF-02 | CK-C PASS | CK-D PASS (stale-row caveat: §7 test count 145/145 vs suite 216/216) | PASS (after fix-ups WF-02b/c/d, re-checked PASS by CK-R / CK-R2) |
| Security review + scope module | WF-03 | CK-C PASS | CK-E PASS (H1/H2/H3/M1 confirmed against code; scope module confirmed not wired) | PASS |
| Outcome-collection harness | WF-04 | CK-D PASS | CK-F PASS (52/52 re-run by both; gate imported; CLI verified on scratch DB) | PASS |
| Tri-Ladderal options | WF-05 | CK-A PASS | CK-E PASS (citations verified incl. Q2 table verbatim via pdftotext of v9.0 PDF) | PASS |
| ACLS options | WF-06 | CK-B PASS | CK-F PASS (220 lines; ACLS/CLES/IPCL 0 hits in Dec 8 review confirmed by grep) | PASS |
| Dedup tool | WF-07 | CK-C PASS | CK-F PASS (105/105; fixture exact; sample 95/10/4.79% reproduced; hashes+mtimes unchanged) | PASS |
| OCR options | WF-08 | CK-D PASS | CK-F PASS (md5s, Tesseract 5.3.4, pdftotext counts 2458/0/322, filter-gap lines confirmed) | PASS |
| Footer-strip tool | WF-09 | CK-A PASS (mtime caveat: `-shm` sidecars show Dec 8 times but predate WF-09; data files untouched) | CK-E PASS (sample reproduced exactly 491/500) | PASS |
| Cutover readiness | WF-10 | CK-G PASS (hash re-confirmed `6c06d055fdab4201de2ca4796e8b60c793b1d6f526871264d262c9f7ed85ad4f`; cutover tests 12/12 re-run; cycle confirmed real in micro2.db; drift claim confirmed; nit: JSONL line numbers 0-based vs grep 1-based) | CK-H PASS (C-1..C-10 re-run in both states on scratch copies, all pass; F2 classification independently recomputed — identical 98/82/84/56/1; union 321 reconciles; store untouched; pin confirmed not implemented) | PASS |
| Bootstrap/assets loop | WF-11 | CK-B PASS | CK-D PASS (34/34 + 40/40 re-run; refusal, no-ledger-event, advisory-only XOVEI confirmed) | PASS |
| LMArena validation | WF-12 | CK-B PASS | CK-E PARTIAL FAIL (substance passed, but the curl\|bash embedded-instruction incident was disclosed in WF-12's handoff, not in the document — grep found zero matches in `amacg/docs/`) | PASS after fix-up WF-12b (incident disclosure added, lines 229–231, grep verified; re-checked PASS by CK-R) |
| IP v0.5 + MONEY_ROUTES status | WF-13 | CK-A PASS (staleness note: v0.5 says 145/145 + "HTTP service not built" — stale since WF-01 landed same hour) | CK-C PASS (M14 claim verified against IP-004 grounded §7 item 7; v0.4 untouched) | PASS (after fix-up WF-13b dated post-draft notes, re-checked PASS by CK-R) |

### Fix-ups applied in this batch (all re-checked PASS)

- WF-12b: LMArena incident-disclosure paragraph added; re-checked PASS by CK-R.
- WF-02b: MCP Edge §7 Test state row → 216/216; WF-02c: §7 intro sentence line 398 → 216/216; re-checked PASS by CK-R (suite re-run 216/216).
- WF-02d: MCP Edge §7 "Client compatibility" and "Deployment state" rows updated to record the HTTP adapter as existing in staged form while keeping compatibility unvalidated and nothing deployed; only remaining "not built" is the `SupabaseBackend` row (line 408, different component); re-checked PASS by CK-R2 (exact text match, grep confirms one hit).
- WF-13b: dated "Post-draft update — Dec 8, 18:04 EST" notes in both v0.5 files, originals left verbatim; re-checked PASS by CK-R.

### Continuity logging for this batch

- Staged payloads: `~/workspace/github-apex-core/amacg/staged-payloads/workforce_batch1_2026-12-08.json` (24 tasks: 13 deliverable records + 11 follow-ons; 5 events: 1 `workforce_batch_completed` + 4 `workforce_fixup_applied`). Validated by W-LOG and re-verified by the coordinator (JSON parses; 24 + 5 unique UUIDs, zero collisions with the 18 tasks / 7 events in `continuity_payloads_2026-12-08.json`; priorities integers in {100, 50, 25}; all statuses `planned`; all `build_level` null; flat `acceptance_criteria` arrays; `evidence` `[]`; topological `depends_on` order; hashes `TO_BE_COMPUTED_AT_INSERT`). NOTE: the payloads file records WF-02d as "pending re-check" — that entry is superseded by CK-R2 PASS recorded above.
- Backup note: `~/workspace/goals/agios-v1-core-build/hidden_files/WORKFORCE_BATCH1_BACKUP_2026-12-08.md`; backup copy at `~/workspace/goals/agios-v1-core-build/hidden_files/backup/workforce_batch1_2026-12-08.json`, sha256 match verified (`15f19d408472483f7420bbe5739fbe5dbddb7dcb8e4e98e1cbdd3af98e3ce142`); manifest of all 13 deliverables (21 files) with sha256 hashes.
- NO live Supabase writes, NO GitHub pushes, NO production changes in this batch. The 18 AMACG roadmap tasks were uploaded live Dec 8 ~13:08 EST by a separate browser task (52 tasks / 229 rows) — not by this workforce.

### Cross-cutting notes from checkers (recorded, not failures)

- Workspace copy of apex-core has no `.git` directory, so "existing files unmodified" rests on mtimes + grep, not diffs.
- Dec 8 `-shm` opens of the ChatGPT run DBs predate WF-09; opener unidentified.
- WF-01's TokenStore is adapter-owned JSON; registry still has no key columns; owner identity still hard-coded `"owner-operator"`.
- WF-01 findings 1, 2, 5 and the §7 "Sequencing" paragraph wording ("finish the local service (HTTP adapter, …)") are recorded follow-ups, not failures.
- CK-H took, not re-ran: `test_cutover.py` 12/12; the 33-minute ingest simulation itself (output file verified, classification re-derived); W4's run head `73d2bb15…` comparison; the 44/194 provenance in `test_migration.py`.
- CK-R2 caveat: full-file "nothing else changed" verified by spot-check of §7 and neighbors, not by a diff against a pre-fix baseline (none supplied).
- WF-LOG did not re-run any test suite; payloads counts are phrased "at the time of the batch (re-run before relying on the count)".

### Blocked on owner decisions

- Tri-Ladderal definition pick (12 families drafted, recommendations 1D/2A/3C/4B/5A — Roger's call); ACLS mechanism (6 options drafted — Roger's call); C-742; hash-chain policy (genesis-at-99 proposal awaits Roger); cutover execution; P07 identity; OCR decision for the 11 failed PDFs (now narrowed: recover 5 via pdftotext, close 364.pdf blank, decide 534.pdf handwriting); footer-strip cleanup run on the 4,568 stored atoms (tool built + measured, needs Roger's approval); architecture route (local service v0.1 vs MCP-on-Edge-Functions production); service_role key custody; apex-core revert-to-private timing (tracked `goal_91ebb0276aae`).

### Next batch (proposed)

- Batch 2: MCP-on-Edge-Functions staging-gate items that survive Roger's decisions; Batch 3 ingest (dedup first with the new tool, `.md` before `.txt`); footer-strip cleanup run (only on approval); one-store cutover execution (only on Roger's call); Tri-Ladderal binding + ACLS implementation (only after Roger's rulings); auth build (H1) + scope wiring (H2) + audit atomicity (M1) before any transport is bound beyond localhost; F2 pin implementation (P1 index-only visibility, P2 canonical total order, P3 keep both orders, f2-1.0 → f2-2.0) + re-measure; Batch 0 port to one-store/near_dup.py (drift); README count fixes (router-cascade 52/52, extractor 67/67, amacg README refresh).

## 9. Worker rules and compartmentalization

Source: extracted from the Perplexity export (conversations 2026-04-27, 2026-08-08, 2026-08-12, 2026-08-19, 2026-09-09/10, 2026-10-15, 2026-10-16), the corpus workforce spec `APEX_AGIOS_COMPLETE_SYSTEM_BUILD_AND_AGENT_WORKFORCE_SPEC-4.md` (§§8–10, 15, 17, 19), and the Dec 1 processing-run atoms. Full citations in `hidden_files/WORKER_RULES_COMPARTMENTALIZATION_2026-12-08.md`. There is no single local "master" file containing these rules; they were extracted from the sources above. Where a rule is Perplexity-assistant-authored rather than Roger's verbatim words, that is recorded in the extraction file — do not present assistant-authored rules as owner orders.

### 9.1 Doctrine

- [C] Cloud services are temporary, compartmentalized remote workers — a remote cluster for small bounded tasks — never a host for the system. The Lenovo is the control plane (XOVEI root router, task ledger, secrets, source-of-truth, validation, reassembly); the Moto G is the command and approval node; cloud workers are execution lanes only.
- [C] The cloud never receives the whole system: no full archive, master prompts, secrets, complete task graph, or identity mapping. It receives one opaque work packet (task ID, minimum input slice, deadline, resource limit, expected output schema).
- [C] AGIOS owns state, policy, routing, task decomposition, provenance, and approval. AI agents perform bounded work. The human controls irreversible external effects.
- [C] Workers are composed from registered atoms only after the atom library exists. Every atom has one input, one bounded transformation, one output, one test, one rollback/retry path, one log record. No component connects to another except through a registered, versioned, policy-approved connection contract (AICCP); atoms connect through the universal plug shape (AUAI).

### 9.2 Classification and routing

- [C] Classify before routing. Every task and artifact carries a data class before any routing decision: A / LOCAL_ONLY (private/local only — local workers only), B / CONTROLLED_EXTERNAL (sanitized, with secret scan, policy check, human approval when required), C / PUBLIC (releasable per repository/publication policy). `LOCAL_ONLY` never leaves the Lenovo/Moto G boundary.
- [C] Policy gate: `LOCAL_ONLY` → local Ollama only; `CONTROLLED_EXTERNAL` → sanitized packet + approved provider + receipt; `PUBLIC` → permitted external worker or public API; `EXTERNAL_WRITE` → block until human approval.
- [C] Send minimal task packets: atomic problem statement, sanitized extracts, explicit output schema, no unrelated corpus context.
- [C] Dependency-aware parallelism, not uncontrolled: build the dependency graph, run independent tasks concurrently, hold dependent tasks, collect evidence, validate outputs, continue the graph.

### 9.3 Worker declaration and registry

- [C] Every worker declares, before activation: purpose; capability; input contract; output contract; data classes allowed; filesystem scope; network scope; cost model; approval requirements; health check; fallback; evidence obligation. These 12 fields are a subset of the 26 registry fields in §1.1 (spec-4 §9) — the registry is the authoritative record; the declaration is its minimum.
- [C] Registry (§1.1) and classes A–E (§1.2) apply as written. Class B coding agents operate only on explicitly assigned repositories/workspaces. Class C capabilities are exposed through controlled interfaces only.
- [C] Least privilege: a worker receives only the data and permissions it needs — a capability (e.g. "run a research request using `ai-standard` up to a defined limit"), not a raw provider credential. High-impact tools are unavailable by default. Define allowed tools per workflow and validate arguments.

### 9.4 Execution boundaries

- [C] No autonomous external effects. A worker may draft, score, classify, propose, summarize, or generate code in a sandbox. It may not publish, message, apply, buy, deploy, change DNS, push secrets, or access funds without a distinct human approval gate.
- [C] Approval is required for: sending a client message; submitting a proposal; GitHub push; creating an account; purchasing; payment movement; publishing; deploying publicly; sharing data; deleting source files; running unreviewed external code; installing a high-risk package; using client credentials; modifying production systems. (Merges the §4.6 Approval Law list with the spec-4 §15 list.)
- [C] MCP is a capability boundary, never a universal grant. Never `MCP = ALL`. Every capability request passes a policy engine: ALLOW / DENY / APPROVAL REQUIRED.
- [C] External-write capability must be flagged: any asset that *can* perform an external write when enabled (send, post, submit, create/update cloud records, trigger payments, push, deploy, modify a third-party account/system or a database outside local AGIOS) is marked `"external_write_capability": true` and `"approval_required": true`, even while disabled.
- [C] Trust bands: assign exactly one to every record — PRODUCTION_SAFE, PROTOTYPE, RESEARCH, SPECULATIVE, QUARANTINE. QUARANTINE covers unknown scripts, unreviewed repositories, unclear permissions or data exposure, unknown licenses, old/broken or previously problematic automation, unexplained external-write tools, and anything requiring audit before use.
- [C] Sandbox imported code: new repositories, deployment scripts, and automation packages go first to Quarantine — read, scan, test, and containerize before they touch the AGIOS root. Never execute a big deployment script before auditing it. (The concrete sandbox mechanism is unspecified in the corpus — see gap G3 in the extraction file; do not assume a technology.)
- [C] Burst cloud workers are disposable: encrypted package in, encrypted result out, hash verified on return, instance terminated, volumes/snapshots deleted. No persistent volume unless specifically needed; no public ports; access only via SSH keys, Tailscale, or a private tunnel; API keys only as one-time environment variables or short-lived secrets, never saved in project files. Record which files went out, why, where, when, and what was returned.
- [C] Free-first, $0 ceiling by default: existing local code/models first; self-hosted/free workflow tools second; platform free tiers third; trials only after the task queue is prepared (Roger's direction: use free accounts first, then free trials — even very short ones — as burst capacity for small, compartmentalized, generic sub-atoms, and burn them off); paid APIs only with a cost ceiling and explicit approval. Record every external dependency in a MakeMine replacement file and build an APEX-owned local replacement path for any dependency that proves valuable.

### 9.5 Evidence, validation, and promotion

- [C] Return evidence, not authority. An external answer is a candidate artifact. It must pass schema validation, provenance recording, policy checks, and where material an independent local or second-worker review.
- [C] Keep an immutable receipt for every request: task ID, provider/model/tool, capability ID, policy decision, input manifest/hash, output hash, cost/token estimate, timestamp, test result, operator approval reference.
- [C] Every external or irreversible operation passes: REQUEST → DATA CLASSIFICATION → SECRET SCAN → POLICY CHECK → CAPABILITY CHECK → APPROVAL CHECK (DENY / ALLOW / HUMAN APPROVAL) → EXECUTE → EVIDENCE → REGISTRY. Record who, what, when, why, agent, tool, scope, inputs, outputs, approval, result, rollback/reference.
- [C] No provider integration may bypass: task schema → policy check → sanitizer → capability check → budget check → execution → validator → artifact registry → approval gate. No system module directly depends on one vendor SDK; providers sit behind adapters.
- [C] SVE promotion gate: before an artifact moves from `Work/` to `AtomicLibrary/` — schema valid; source/provenance present; license status recorded; hash recorded; test or review result present; human approval if external action is implied.
- [C] Preserve-all: do not delete raw source material because extraction/classification succeeded. Only clean/delete after verified receipt, redundancy confirmed, policy allows, and human approval where required.
- [C] Run-squared: for material tasks, PASS 1 (build/extract/draft/normalize/implement) then PASS 2 (audit/validate/compare/improve/flag weaknesses); Pass 2 produces a review artifact and never silently overwrites Pass 1. (Corpus ancestor of the §4 triple-check; it does not replace it.)
- [S] Triple-check (§4) is the standing verification rule and goes beyond the corpus: the corpus triple-check engine (Apr 27, 2026) was risk-triggered ("activate only when needed"); the standing rule applies two independent checkers plus Pax to every deliverable. Do not cite §4 as a corpus rule.

### 9.6 Isolation

- [C] Every client project is isolated from other clients, personal data, internal core system data, secrets, and unrelated research archives. (Mechanism unspecified in the corpus — see gap G8 in the extraction file.)
- [C] Lane separation: maintain clean lane separation and prevent architectural contamination between experimental, operational, and analytical work. Lane A (architecture authority) must not modify Lane B prompts, generate content/listing drafts, evaluate opportunities, score live items, track performance, act as revenue operator, absorb experimental brainstorming without review, or rewrite revenue logic. Route by topic type per the Lane A/B routing rules.
- [C] Gig-hunter rule: the gig hunter is an AGIOS worker, not a standalone project — it writes standardized lead task packets into the revenue lane, proposal drafts enter the approval queue, and the user approves/rejects/edits before any external sending. `AUTO_DELIVER = False`, `MANUAL_APPROVAL = True`. Do not auto-apply, auto-message, or auto-deliver. Audit and compartmentalize it first (copy to quarantine; inspect dependencies and network behavior); its completion check is "produces reviewable internal lead records only".
- [C] Human-in-the-loop: manual execution stays valid wherever it is cheaper or more practical than API automation. Automation replaces manual work only when it materially improves speed, consistency, scale, or profit.

### 9.7 Interfaces — two distinct concepts (owner ruling Dec 8, 2026)

- [S] "Interphase" is a misspelling of "interface" (owner ruling, Roger, Dec 8, 2026). Wherever the corpus spells it "Interphase" — notably inside the SIDED/SIDID acronym expansions — read it as "interface". Do not treat the misspelling as a separate term.
- [S] There are two distinct interfaces; do not merge them:
  - (a) The **SIDED/SIDID interface**, part of the Tri-Ladderal system. It is a Tri-Ladderal acronym item. It is not a connector or job interface, and it is not the gateway.
  - (b) The **gateway/continuity interface**, the way Roger's various assets (the AI tools he uses) access and work with the mechanisms and the backup/storage locations. It is not a Tri-Ladderal acronym item.
- [S] The gateway is the gateway: no detour through the SIDED/SIDID interface to reach the gateway, and no treatment of the gateway/continuity interface as a Tri-Ladderal item. Worker rules that touch continuity access (receipts §9.5, the §19 pipeline, AGIOS-owns-state §9.1) operate across interface (b), never across interface (a).
- [S] Storage locations are not limited to the original four (Supabase + 3 others) — expand them. Data in each location is structured/formatted per the methods, locations, or other assets identified and approved to be used. Design goal: maximize access paths so any asset can keep working from whichever location it can access, work from, and update/upload into.
- [S] The persistent-workers research Q4 finding (the two interfaces are distinct) stands, now as an owner ruling rather than a research inference.

## 10. Batch 2 record — 2026-12-08 (second batch under this spec)

All 6 producers completed Dec 8. Every deliverable received two
independent checks. Four passed both checks outright; two failed first
pass (WF2-03, WF2-06) and passed after fix-ups re-checked by
independent re-checkers. W-LOG assembled the staged payloads file
(14 tasks, 4 events) + backup note. Pax final check still pending at
the time this record was written.

Owner ruling applied across the batch (Roger, Dec 8 ~14:00 EST):
"interphase" is a typo for "interface"; there are TWO distinct
interfaces — (a) the SIDED/SIDID interface, part of the Tri-Ladderal
system; (b) the gateway/continuity interface, how Roger's various
assets (the AI tools he uses) access and work with the mechanisms and
the backup/storage locations. Storage locations/assets are NOT limited
to the original four (Supabase + 3 others) — expandable registry,
maximum access paths. Recorded in §9.7; §6 corrected accordingly.
WF2-01, WF2-04, WF2-05, WF2-06 received the ruling as follow-up input
while running; WF2-02 and WF2-03 had already completed, so their docs
predate the ruling — check their wording for pre-ruling "interphase"
usage in Batch 3 (open item, below).

### Producers

| Worker | Role | Assignment | Result |
|--------|------|-----------|--------|
| WF2-01 | storage adapters | Done: `amacg/storage/` (12 files, 3,012 lines) + 5 test files + `amacg/docs/STORAGE_ADAPTERS_2026-12-08.md`; amacg suite 302/302 (216 baseline + 86 new); 3-location determination from worker-B inventory (local SQLite/one-store B3+B5, Dropbox B9, Google Drive B10+B11; Supabase B1 primary, no adapter); expandable registry of 9 locations (4 in-assignment + 5 proposed: github, staged_payloads, takeout, phone_lenovo, second_supabase unknown/no adapter); no live writes, no secrets, `delete()` raises `delete_refused` |
| WF2-02 | worker generation + scaling | Done: `workforce/` package (roles.py, templates.py, registry.py, capacity.py, generator.py, README.md); 38/38 tests; 14 role templates match spec §2; capacity gate refuses on absent/stale (>7 days)/malformed hardware profile, at-capacity, over-cost; gate consumes `hardware_profile.json` with `source` = `"hardware_audit"`; no profile exists yet, so the gate currently denies every generation (correct behaviour) |
| WF2-03 | hardware audit + optimizer | Done: `hardware/` package (audit.py, optimizer.py, research_hook.py, README.md, RUNBOOK_2026-12-08.md); read-only audit; optimizer proposes only; workers_max rule = max(0, min(floor((memory_gb−2.0)/0.5), floor(cpu_cores/0.25), 16)); suite 41/41 at production, 46/46 after fix-up |
| WF2-04 | hardware-change review | Done: `review/` package (design note, README, proposal.py, clearance.py, workspace.py, sandbox.py, checks.py, approval.py, triple_check.py, 7 test files); 91/91 tests; recommendation HYBRID ((a) existing review spine, (b) scoped to workspace + sandbox only, no secondary worker set); no apply path anywhere; hardware changes stay PROPOSED |
| WF2-05 | workspace factory | Done: `workspaces/` package (factory.py, roles.py, workers.py, registry.py, clearance.py, membership.py, sandbox.py, handoff.py, README.md); 47/47 tests; default-deny clearance with 7-day write-expiry, sticky revocation, no inheritance; canonical T1 sandbox (fresh scratch dir, inputs only, fresh mirror DB, scrubbed env, no network by design, 300s timeout, 1 MiB cap, JSONL run log) |
| WF2-06 | rules + compartmentalization | Done: `hidden_files/WORKER_RULES_COMPARTMENTALIZATION_2026-12-08.md` (331 lines); 44 stated rules (R1–R44) + 4 inferred (I1–I4) + I5 as non-corpus note; 26-field registry; NO single local file literally named "master" contains the worker rules; only two items are Roger's verbatim words (R1 and the Sept 10 voice message in R29; R2 is a cleaned paraphrase); draft §9 inserted as spec §9 above |

### Triple-check record

| Deliverable | Producer | Checker A | Checker B | Outcome |
|-------------|----------|-----------|-----------|---------|
| Storage adapters | WF2-01 | CK-2A PASS (302/302 re-run; no pre-existing gateway file modified; 3-location determination verified vs worker-B; 9 locations; interface spelling verified) | CK-2B PASS (302/302 re-run; core dispatch 12 ops unchanged; expansion contracts verified; delete() raises) | PASS |
| Worker generation | WF2-02 | CK-2C PASS (38/38; gate rules verified live incl. 7-day boundary; roles match §2; amacg 302/302 noted as stale-baseline explanation, not a regression) | CK-2D PASS (38/38; refusal-before-creation; audit ordering; no secrets/network) | PASS |
| Hardware audit | WF2-03 | CK-2E FAIL (2 demonstrated defects: runbook script-form commands fail ModuleNotFoundError; Termux CPU-model degradation claim contradicted by code) | CK-2F PASS (41/41 re-run twice; rules verified with boundary probes; optimizer determinism verified) | PASS after fix-up WF2-03b → re-check CK-2R PASS (46/46; both defects reproduced fixed; Windows runbook form untested on Windows) |
| Hardware-change review | WF2-04 | CK-2G PASS (91/91; no-apply by grep + AST; sandbox Q7 verified live; observation: revocation is scope-scoped but docstring says sticky) | CK-2H PASS (91/91; separation-of-duties verified; optimizer-compatibility unconfirmed; C6 track record not implemented) | PASS |
| Workspace factory | WF2-05 | CK-2I PASS (47/47 ×3; sandbox contract verified live; observations: dead `_CREDENTIAL_RE`; re-grant erases revocation evidence; T1 no-network is API refusal, not an enforced boundary) | CK-2J PASS (47/47; roles 14/14 verbatim vs spec §2; membership verified live) | PASS |
| Rules extraction | WF2-06 | CK-2K FAIL (line 70 "34 stated rules" wrong, actual 44; minors: atom grep 11 lines → 10 case-sensitive; "Create Your Own.md" 3 hits, not 0–1) | CK-2L FAIL (same count error; "25 fields" wrong in 4 places, actual 26; §2.9 header framing wrong for I5) | PASS after fix-up WF2-06b → re-check CK-2S PASS (tally 44 + 4 + I5 note; 26 fields; R2 de-quoted to cleaned paraphrase; minors fixed) |

### Fix-ups applied in this batch (all re-checked PASS)

- WF2-03b: `optimizer.py` sys.path guard now inserts the repo-root parent; `audit.py` CPU model non-required with `"unavailable"` placeholder + note; +5 tests, 1 adjusted; suite 41/41 → 46/46; re-checked PASS by CK-2R (suite re-run 46/46; Linux script form + `-m` form verified; Windows form remains untested on Windows).
- WF2-06b: line 70 tally → "44 stated rules (R1–R44), 4 inferred (I1–I4), plus I5, a non-corpus note"; all four "25 fields" → "26 fields"; §2.9 header reframed; R2 quote marks removed (cleaned paraphrase); §1.4 "two verbatim words"; atom grep + NotebookLM counts corrected; re-checked PASS by CK-2S (all 8 claims re-counted independently).

### Continuity logging for this batch

- Staged payloads: `~/workspace/github-apex-core/amacg/staged-payloads/workforce_batch2_2026-12-08.json` (14 tasks, 4 continuity_events; 0 UUID collisions against the 29 Batch-1 + 25 AMACG + 20 persistent-workers payload IDs — verified by W-LOG and re-verified by the coordinator; priorities integers in {100, 50, 25}; all statuses `planned`; all `build_level` null; flat `acceptance_criteria` arrays; `evidence` `[]`; hashes `TO_BE_COMPUTED_AT_INSERT`; genesis-at-99 policy NOT approved, events held). Both FAILs preserved in the payloads with their fix-ups and re-checks, not erased.
- Backup note: `~/workspace/goals/agios-v1-core-build/hidden_files/WORKFORCE_BATCH2_BACKUP_2026-12-08.md`; backup copy at `~/workspace/goals/agios-v1-core-build/hidden_files/workforce-batch2-backup-2026-12-08/` (70 files: 69 deliverables + payloads file copy); 70/70 sha256 match; payloads file sha256 `5fb3e1da0e613a174484b13ac10a193427f6b5731c9817f145da3a42a57f537f`.
- NO live Supabase writes, NO GitHub pushes, NO production changes in this batch.

### Cross-cutting notes from checkers (recorded, not failures)

- Staged apex-core tree has no `.git` directory, so "existing files unmodified" rests on mtimes + content, not diffs (same caveat as Batch 1).
- WF2-03's 0.5 GB / 0.25 core per-worker cost is an unmeasured estimate.
- WF2-04/WF2-05 sandbox unification is Batch 3 work (swap the factory sandbox behind the same call shape, delete the adapter).
- CK-2G observation: `review/clearance.py` docstring says revocation is sticky, but revocation is scope-scoped — revoking scope `*` leaves narrower scope grants live; tighten the docstring or add a revoke-all-scopes path (Batch 3).
- CK-2I observations: dead `_CREDENTIAL_RE` in `workspaces/`; `grant_clearance` upsert erases revocation evidence on re-grant; T1 "no network by design" is API refusal, not an enforced boundary (Batch 3).
- W-LOG did not re-run any test suite; payloads counts are phrased "at the time of the batch (re-run before relying on the count)".

### Blocked on owner decisions

- Standing list carried from Batch 1: Tri-Ladderal definition pick; ACLS mechanism; C-742; hash-chain policy (genesis-at-99 proposal awaits Roger); cutover execution; P07 identity; OCR decision for the 11 failed PDFs; footer-strip cleanup run on the 4,568 stored atoms; architecture route (local service vs MCP-on-Edge-Functions); service_role key custody; apex-core revert-to-private timing (tracked `goal_91ebb0276aae`).
- New in Batch 2: storage-expansion approvals — github / staged_payloads / takeout / phone_lenovo are PROPOSED, not approved; second_supabase unknown until reviewed, never a target until then.
- I1–I4 inferred rules need owner confirmation (not normative until then).
- §4 Laws / 7 Mandatory Compartment Rules approval status — did Roger ever approve them as a set? Awaits ChatGPT's review of its converted chatlog copy and Roger's Perplexity chatlog name (pending Dec 8 ~14:10 EST); cross-check against WF2-06's local extraction when it arrives.
- Concrete sandbox mechanism (gap G3) — unspecified in the corpus; needs a decision before any sandbox is treated as enforcement rather than design.
- Real hardware numbers: no `hardware_profile.json` exists yet; run the WF2-03 audit on the Lenovo + Termux to produce the first profile (unblocks worker generation, which the capacity gate currently denies).

### Next batch (proposed)

- Batch 3: MCP-on-Edge-Functions staging-gate items that survive Roger's decisions; Batch 3 ingest (dedup first with the WF-07 tool, `.md` before `.txt`); footer-strip cleanup run (only on approval); one-store cutover execution (only on Roger's call); Tri-Ladderal binding + ACLS implementation (only after Roger's rulings); auth build (H1) + scope wiring (H2) + audit atomicity (M1) before any transport is bound beyond localhost; F2 pin implementation (P1 index-only visibility, P2 canonical total order, P3 keep both orders, f2-1.0 → f2-2.0) + re-measure; Batch 0 port to `one-store/near_dup.py`; README count fixes (router-cascade 52/52, extractor 67/67, amacg 302/302, workforce 38/38, hardware 46/46, review 91/91, workspaces 47/47); sandbox unification (WF2-04/WF2-05); WF2-02/WF2-03 pre-ruling wording check; clearance revocation tightening; run the hardware audit on Lenovo + Termux to produce the first `hardware_profile.json`; storage-expansion adapter builds only after owner approval of each location; ChatGPT Perplexity-chatlog cross-check (master.txt existence, §4 Laws approval, concrete sandbox) when Roger's chatlog arrives.
