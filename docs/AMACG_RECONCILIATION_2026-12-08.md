# AMACG Reconciliation — gateway vs event 97, task e78eb9cb, and the Dec 8 re-review

- **Date:** 2026-12-08
- **Reconciler:** Pax (reconciliation coordinator)
- **Status:** READ-ONLY reconciliation. No live Supabase writes, no GitHub pushes,
  no production changes. Staged files only.
- **Sources:** `IMPLEMENTATION_HANDOFF_AMACG_2026-12-08.md`; `amacg/` code, docs,
  tests (145/145 re-run by the reconciler, 0.537s); staged payloads
  `amacg/staged-payloads/continuity_payloads_2026-12-08.json` (updated in place —
  see §2); event 97 + task `e78eb9cb` retrieved in full Dec 8, 11:45 EST snapshot;
  Dec 8 re-review headline findings.

## 0. The records, verified against the build

**Event 97** — `6746a6bb-4598-46c2-8855-578f1d74e271`, seq 97, `OWNER_IMPLEMENTATION_HANDOFF`,
workstream CONTINUITY, occurred = recorded 2026-12-08 16:12:23.711513+00.
Title: "Owner authorizes Muse-led implementation of shared continuity access and
LMArena workflow assessment". Summary confirms the target is the LMArena consumer
website and that the plan be recorded in Supabase so Meta Muse can continue the work.
`previous_event_hash` NULL, `event_hash` NULL. `implementation_state`:
`"not_implemented"`. Owner approval boundary (verbatim substance): the record
authorizes **recording the requirement and creating the task only** — it does **not**
authorize schema changes, auth/RLS changes, secrets, production deployment, or
unrestricted writes. Proposed architecture: AMACG, "preferably a narrowly scoped MCP
service on Supabase Edge Functions after authentication and client compatibility
validation". Proposed capabilities (11): `agios_bootstrap`, `agios_get_state`,
`agios_discover_tasks`, `agios_get_sources`, `agios_register_findings`,
`agios_propose_update`, `agios_update_task`, `agios_append_event`,
`agios_create_checkpoint`, `agios_verify_integrity`, `agios_handoff`. Controls:
separate revocable identity per agent/client; least-privilege read and
append/proposal operations; no generic SQL or unrestricted table writes; owner
approval for schema, RLS, auth, secrets, deployment, sensitive live mutations;
append-only history and correction events; idempotency keys and optimistic
concurrency; source references and actor provenance on every write; independent
verification and explicit failure reporting. `integrity_warning`: "Historical event
and checkpoint hashes are absent; do not backfill or claim historical hash-chain
integrity." `checkpoint_freshness_warning`: "Latest known checkpoint predates events
94-96." `lmarena_research_finding`: no official public LMArena developer API or MCP
endpoint was verified; Muse must verify current official pathways; no
reverse-engineered endpoints or unauthorized scraping; if no supported integration
exists, use a human-mediated/browser-assisted evidence handoff. Provenance: actor
`"owner_instruction_via_chatgpt"`, recorded by "ChatGPT Supabase connector",
`verified_implementation: false`.

**Task `e78eb9cb-a875-4d37-8e44-90c0b6cea660`** — workstream CONTINUITY, parent NULL,
title "Build shared AGIOS continuity access for Meta Muse and assess LMArena website
workflow", status `ready`, priority **100**, execution_lane `parallel`, build_level
`"service"`, `depends_on` [], evidence [] (empty). Created 2026-12-08
16:12:16.995269+00 — **7 seconds BEFORE event 97**, so the link is event → task
only; the task does not back-reference the event. `metadata.implementation_state`:
`"handoff_requested_not_implemented"`; `intended_executor`: "Meta Muse";
`security_posture`: `"read_only_until_specific_owner_approval"`. Nine acceptance
criteria — checked item by item in §1.

**Scope check (§7 Q1):** nothing in event 97 or the task directs a deviation from
the gateway spec. No "interphase" direction exists in either record. The Dec 8,
11:16 EST scope clarification stands: the gateway is the assignment.

**Handoff blocker 1 — RESOLVED.** Event 97 and the task have now been retrieved in
full and are quoted above. The build's assumption that it was working from the
assignment brief only is closed.

## 1. Criterion-by-criterion check (task's 9 acceptance criteria)

**Tally: SATISFIED 3 · PARTIAL 5 · MISSING 1 (criterion 6 — drafted in this
reconciliation, §5).**

### Criterion 1 — Inspect schema, RLS, append-only triggers, event/checkpoint freshness, existing task contracts before changes — PARTIAL
- Done at build time: schema + RLS from the Dec 7 snapshot (6 tables, 188 rows,
  deny-all). Mirror `schema.sql` + seed built from values actually read.
- **Not known at build time, now established by the re-review:** the
  `reject_immutable_mutation()` append-only trigger (UPDATE/DELETE guard on events,
  checkpoints, sources, artifacts) and `touch_updated_at()` on tasks/workstreams;
  5 FKs; checkpoint versions v1.5–v1.7 (the Dec 7 review recorded v1.0–v1.4 only —
  v1.5–v1.7 were created Dec 7 04:45–05:05 UTC, *before* that review, and were missed);
  events to seq 98 (build knew 82); the 2 new P0 tasks + 1 further unnamed task;
  sequence gaps at 20, 34, 64. Task contracts: only 3 of the original 31 task titles
  were known at build time; 28 titles remain unread locally.
- Reconciled now: DESIGN §0 updated with a §0.3 deltas block (§6). Remaining gap:
  the 3rd new live task's title and 28 older task titles still need a live read
  (pre-upload check, §7).

### Criterion 2 — Narrow shared MCP gateway: distinct caller identity, revocable credentials/OAuth, least privilege, input validation, audit provenance, idempotency, optimistic concurrency — PARTIAL
- Satisfied in the built local service: per-agent registry (`registry.py`,
  default deny, unknown/revoked denied, fails closed); revocable grants;
  least-privilege permission checks first in `dispatch()`; strict input validation
  (`_check_unknown`, typed `_as_*` validators, size caps); gateway-set provenance on
  every write; idempotency keys with replay returning the original result and
  writing nothing twice; audit entry per call including denials.
- **Gaps (honest):**
  - **Transport is not MCP and not Edge Functions.** The proposed architecture
    prefers "a narrowly scoped MCP service on Supabase Edge Functions". The build
    chose a local Python-stdlib service as the dev path and ranks Edge MCP as a
    future upgrade. See §4 for the full gap assessment.
  - **Optimistic concurrency is not implemented as named.** The build uses
    single-writer serialization (design §4.2: one lock, recompute-from-head on
    retry) — stronger than optimistic for a low-concurrency append chain, and it
    achieves the same end (no hash computed against a stale head, no lost update),
    but the mechanism is pessimistic locking, not expected-version checks. The
    criterion's *intent* is met; the *named mechanism* is not.
  - **Per-workstream scope not enforced** (handoff blocker 4): registry stores
    (agent, operation) only — no scope column. Design grants per (operation, scope)
    but the registry cannot express it.
  - **Audit is a separate transaction from the operation** (handoff blocker 5): a
    crash between the op commit and the audit commit could leave an op unaudited.
  - **HTTP service itself not built** (dispatch layer only) — handoff §7 step 4.

### Criterion 3 — Expose read/bootstrap/discovery/source lookup, finding registration, proposed updates, approved task updates, append-only event creation, checkpoint proposal/capture, integrity verification, handoff; no generic SQL or unrestricted table writes — PARTIAL
- The 11 proposed capabilities map to the 10 built operations as follows:
  `agios_bootstrap` + `agios_get_state` → op 1 `continuity_retrieve` (see gap
  below); `agios_discover_tasks` → op 2 `task_discover`; `agios_get_sources` →
  op 3 `source_retrieve`; `agios_register_findings` → op 4 `finding_register`;
  `agios_propose_update` → op 5 `task_update_propose`; `agios_update_task` → op 6
  `task_update_apply` (SoD enforced); `agios_append_event` → op 7 `event_append`;
  `agios_create_checkpoint` → op 8 `checkpoint_create`; `agios_verify_integrity` →
  op 9 `integrity_verify`; `agios_handoff` → op 10 `handoff_create/accept/complete`.
- **Gap — bootstrap / get_state incomplete.** Op 1 as implemented selects from
  `continuity_events` and `continuity_checkpoints` only (verified by reading
  `gateway/operations.py` `continuity_retrieve`). It does **not** return the
  workstream list, task/source lists, or chain-head counts. The design's §1.4
  read/write map claims op 1 reads all six tables — the implementation does not.
  A bootstrap mode (workstreams + chain head seq/hash + row counts + checkpoint
  head) is needed before `agios_bootstrap` / `agios_get_state` are truly served.
- No generic SQL exists anywhere in the gateway (operation-based only, verified by
  reading `operations.py` / `service.py`). No unrestricted table writes: every
  write path is a named operation with permission + validation + audit.

### Criterion 4 — Preserve historical records; do not backfill historical hashes or overwrite checkpoints; new integrity metadata only after verified design + explicit approval — SATISFIED
- The build made zero live writes and contains no backfill anywhere; the mirror
  seed labels locally computed hashes TEST-ONLY; checkpoints are insert-only in
  the design and the code (no update/delete op). The going-forward hash question
  is resolved as a *proposal* in §3 of this report — not a fait accompli.

### Criterion 5 — Research official LMArena pathways; do not assume a public API exists — SATISFIED
- Research doc fetched the official docs (`platform.arena.ai/docs/quickstart`,
  `/docs/api`, Dec 8): an outbound model-calling API (Developer Preview) exists;
  no MCP server, webhooks, or embedding path exists; "Arena MCP server" search
  hits are unrelated products. Verdict recorded honestly: LMArena is not a gateway
  dependency and not a replacement target — at most a future outbound model
  provider. No API was assumed.

### Criterion 6 — If no supported LMArena interface exists, define a safe human-mediated/browser-assisted workflow — MISSING → DRAFTED IN THIS RECONCILIATION
- The workflow was defined **nowhere** in the AMACG docs: grep for
  "human-mediated" / "browser-assisted" returns zero hits in `DESIGN_2026-12-08.md`,
  `RESEARCH_2026-12-08.md`, and `REPLACEMENT_ROADMAP_2026-12-08.md`. The design
  (§1.5, Q6) deferred the connection choice to "the parallel research" and the
  research concluded LMArena is not a gateway component — but neither wrote the
  workflow criterion 6 requires.
- **Drafted now:** `amacg/docs/LMARENA_HUMAN_MEDIATED_WORKFLOW_2026-12-08.md`
  (see §5). Status: drafted, not approved, not tested end to end.

### Criterion 7 — Complete implementation handoff (architecture, files/code plan, exact Supabase scope, security model, tests, deployment steps, rollback plan, verification checklist) — PARTIAL
- Present: architecture (design), files/code plan (handoff §1), exact Supabase
  scope (project ref, 6 tables, RLS deny-all), security model (design §2 + registry),
  tests (145/145, re-verified by the reconciler), deployment steps (gated sequence
  in design §6.4: create `amacg` schema → register agents → grant minimal
  permissions → run op 9 → first write only after verification), verification
  checklist (staging gate G1–G10).
- **Missing as a written artifact: the rollback plan.** It exists only as gate
  item G10 ("Rollback plan written") — the plan itself has not been written. That
  is the one handoff element still open.

### Criterion 8 — Do not deploy, change schema/RLS/auth, create secrets, or mutate existing records without owner approval for the specific live change — SATISFIED
- Nothing was deployed; no live writes of any kind; no secrets in code, tests, or
  docs (verified by grep at build time; the payloads file carries no secrets).
  Event 97's approval boundary is honored throughout: recording + task creation
  only.

### Criterion 9 — Verify implemented behavior with tests and read-back evidence; label planned, implemented, verified states separately — PARTIAL
- Tests: **145/145 re-run and passing by the reconciler** (0.537s). States are
  labelled separately in the handoff (§1 built, §6 blockers, §7 next steps) and in
  the payloads (`status: "planned"`, milestone events marked "record only when
  exit criteria are met").
- **Live read-back evidence is still open:** all verification ran against the
  seeded local mirror, never against the live project (no `service_role` key in
  hand — handoff blocker 2, still open). First keyed connection must re-verify
  against live before any write path is enabled.

## 2. Staged payloads — diff vs live state, and what changed

**Overlap check against the 3 new live tasks (34 total, was 31):**
- The 2 named new P0 tasks — "Implement self-orienting continuity bootstrap and
  autonomous review-to-execution loop" and "Implement continuity-triggered asset
  activation, capability profiling, and per-task best-fit asset research" — have
  **no exact duplicate** among the 18 staged tasks. Partial thematic overlaps
  (not duplicates): staged "Workforce claim and execution loop via the gateway"
  (Phase 3) shares the "execution loop" theme with new P0 #1, but the live P0 is
  about self-orientation + autonomous review-to-execution, the staged task is
  about a worker claiming gateway tasks; staged "Ollama local-model candidate"
  and "XOVEI calibration" are adjacent to new P0 #2's capability-profiling theme
  but cover different work. Recommendation: when the staged tasks are uploaded,
  add cross-references in their `metadata` to the two live P0s (or a dependency)
  instead of treating them as independent — a uploader decision, recorded here.
- The **3rd new live task is unnamed** in the re-review summary — overlap cannot
  be ruled out for it. Pre-upload check (§7).
- Of the original 31 live tasks, only 3 titles are known locally ("P0 — Register
  continuity source corpus", "P0 — Implement checkpoint capture and restore
  contract", "Define atomic module and interface contract") — none match a staged
  title. The other 28 titles are unknown locally; the pre-upload title read (§7)
  is the only way to rule out duplication fully.

**Sequence assumptions:** the staged events carry no `sequence_no` (assigned at
insert) — good. But their README's "read the live chain head" step is now
**impossible as written**: the live head (seq 98) has `event_hash` NULL, so there
is no head hash to chain from. This is covered by the hash policy (§3): events
cannot be uploaded until the policy is approved.

**Changes applied to `continuity_payloads_2026-12-08.json` in this reconciliation
(script `/tmp/fix_payloads.py`, re-validated after the edit: 18 tasks, 7 events,
all references resolve, all workstreams valid):**

| Field | Before | After | Why (evidence) |
|---|---|---|---|
| `tasks.priority` | `"high"` / `"medium"` / `"low"` (strings) | `100` / `50` / `25` (integers) | Live anchor: task `e78eb9cb` has priority **100** (integer). The staged strings would fail an integer column at insert. Scale 100/50/25 is **ASSUMED** — pre-upload check must confirm it against live distinct priorities. |
| `tasks.build_level` | integer phase `0`–`5` | `null` | Live anchor: `e78eb9cb` has build_level **`"service"`** (text). The staged integers were phase numbers — a different semantic. NULL until the uploader reads live distinct `build_level` values and fills them from the live vocabulary. |
| `tasks.acceptance_criteria` | object `{done_when: [...], verifies: "..."}` | flat array of strings | Matches the live convention (`e78eb9cb`'s criteria are an array of 9 strings). No information lost: `done_when` items verbatim + `"Verifies: …"`. |
| `tasks.evidence` | `null` | `[]` | Matches the live convention (`e78eb9cb` evidence is `[]`). |
| `assignment_anchor` | "NOT re-retrieved in this session" | Retrieval confirmed Dec 8, 11:45 EST; live head seq 98; live counts 8/34/95/24/9/41 (211) | Event 97 + task now retrieved in full (§0). |
| (new) `reconciliation_2026-12-08` | — | Change log, pre-upload checks, verdict | Audit trail for this reconciliation. |

**Not changed:** task titles, objectives, ids, dependencies, workstream ids,
event payloads, event hashes (`TO_BE_COMPUTED_AT_INSERT` retained). File order is
a valid topological order (verified: every `parent_task_id` / `depends_on` entry
precedes its user).

**Other payload notes:**
- `status: "planned"` is a valid live value (Dec 7 sample: "Define atomic module
  and interface contract" was `planned`).
- `execution_lane` values (`gateway`, `continuity`, `corpus`, `routing`,
  `research`, `local_inference`) are invented vocabulary vs live `"parallel"` —
  they insert fine if the column is free text; if a CHECK constraint exists they
  fail. Pre-upload check (§7).
- `created_at` / `updated_at` are absent from staged tasks — they insert only if
  the columns have defaults. Pre-upload check (§7).

## 3. Hash-chain policy proposal (resolves handoff blocker 3)

**Finding:** there are **no stored hashes to reproduce**. `event_hash` /
`previous_event_hash` are NULL in every event examined; `integrity_hash` NULL in
all 24 checkpoints; `content_hash` NULL in 35/40 artifacts. Event 85 records
`hash_chain_state: "unverified_null_hash_fields"`; event 3 records
`integrity_hashes_created: false`. The handoff's blocker 3 ("production hash
construction unconfirmed — recompute ≥3 consecutive production hashes") is
therefore **unresolvable as stated: there is nothing to recompute against.** The
correct position is the one event 97 already warns: **do not backfill, do not claim
historical hash-chain integrity.**

**Proposal — "genesis at 99" (for Roger's decision, not a fait accompli):**
1. **Never backfill.** Events 1–98 keep NULL hashes forever. Gaps at seq 20, 34, 64
   stand as historical facts.
2. **Chain-start event at seq 99** (the next event after the current head, 98),
   recorded only after Roger's explicit approval, whose payload states: the hash
   construction, the fact that events 1–98 are historical and unhashed, the three
   sequence gaps, and the owner approval reference for starting the chain.
3. **Construction (candidate, already implemented in `amacg.canonical`):**
   `event_hash = SHA-256(canonical_json(content + previous_event_hash))` where
   content is `{sequence_no, occurred_at, recorded_at, event_type, workstream_id,
   title, summary, payload, source_refs, provenance}` with JSON columns parsed to
   values (not stored spellings), canonical JSON = sorted keys, `,`/`:` separators,
   UTF-8. Checkpoint `integrity_hash` = SHA-256 over the canonical checkpoint
   content per design §3 op 8. This matches the `handoff-core` convention already
   in the repo — it is a candidate, not a proven production construction, because
   no production hash exists to check it against.
4. **Restart marker:** seq 99's `previous_event_hash` = the literal `"GENESIS-99"`
   (not NULL, not a fabricated hash of history). It marks the restart point
   explicitly and is distinguishable from the historical NULLs.
5. **Verifier change (build + test on the mirror first):** `verify_event_chain`
   gains a restart rule — a row whose `previous_event_hash` is `"GENESIS-99"`
   restarts verification there (contiguity required only from 99 onward); rows
   1–98 are reported as one summary item, `historical_unverified`, instead of
   ~190 per-row false failures. The classifier gains a `historical_unverified`
   kind. No verifier change is applied to production before the policy is approved.
6. **Checkpoints:** historical `integrity_hash` stays NULL. New checkpoints get
   computed hashes per (3) from the first checkpoint created after the policy is
   approved. The supersede fork (two roots, one fork) means the "chain head" for a
   new checkpoint must be chosen explicitly — recommend the newest, v1.7, as the
   canonical head, decided by Roger before any new checkpoint is created.
7. **Gate:** no hashed production write of any kind happens before Roger's explicit
   approval of this policy (construction + restart marker + verifier change). The
   staged milestone events cannot be uploaded until then — their hashes cannot be
   computed from a NULL head.

**Consequence the build must absorb:** `_require_chain_ok` (called by all 9 write
ops) refuses writes while the live chain does not verify. Against the live chain
today it refuses **everything** — the gateway cannot write to the live project at
all until this policy is approved and the chain-start event exists. That is the
design working as intended, not a bug: the gate is the protection. But it makes
the hash-chain policy decision the single hard precondition for any production
write, including the staged payload events.

## 4. Architecture gap — MCP on Edge Functions (proposed) vs local Python service (built)

Event 97 proposes AMACG "preferably a narrowly scoped MCP service on Supabase Edge
Functions after authentication and client compatibility validation". The build chose
(d) a local Python-stdlib service holding the `service_role` key server-side, with
Edge MCP ranked as a future upgrade. Honest assessment:

- **What the local service gets right:** it satisfies all 10 operations and the
  full security model with **zero production changes** — no RLS/auth/schema/secret
  change, which is exactly what criterion 7 (safe dev workflow first) and event
  97's approval boundary require. It is the correct *dev* order, and the design is
  transport-agnostic (§1.5) so the operation contracts, permission model, and audit
  rules survive a transport change.
- **What it is not:** it is not what event 97 proposed as the preferred production
  shape; the HTTP service itself is not built (dispatch layer only); and the Muse
  client's compatibility with a remote MCP server has not been validated (research
  verdict: the exact Muse client capabilities still need validation against the
  real client — task metadata says the same).
- **What closing the gap needs, in order:** (a) build the HTTP adapter on
  `service.dispatch` (stdlib `http.server`, TLS via Tailscale/local network per
  design A6) + gateway-issued API keys (scrypt-hashed, design §2) + the registry
  scope-column fix (handoff blocker 4) + atomic audit transaction (blocker 5);
  (b) validate the Meta Muse client against an MCP endpoint (does the client speak
  MCP to a remote server, and with what auth?); (c) Roger's **specific** approval
  for Edge Functions + Auth changes + the Edge secret holding `service_role`;
  (d) implement the MCP transport adapter and deploy to Edge Functions; (e) re-run
  staging gate G1–G10 against the deployed service. None of (c)–(e) may start
  without the approval in (c).
- **Verdict on the gap:** real but correctly sequenced. The local service is the
  right v0.1; presenting it as the finished production gateway would be wrong.
  The handoff's §7 already sequences it this way — this reconciliation confirms
  that sequencing rather than changing it.

## 5. LMArena human-mediated workflow — drafted

**File:** `amacg/docs/LMARENA_HUMAN_MEDIATED_WORKFLOW_2026-12-08.md` (new, drafted
in this reconciliation; not approved, not tested end to end).

Summary: since no supported LMArena API/MCP exists, the only supported path is
human-mediated. Roger performs all lmarena.ai interaction in his own browser and
hands an evidence bundle (URL, timestamp, screenshots, exports, observations) to
the agent; the agent registers evidence as `source_registry` rows and findings via
`agios_register_findings` with `mediation: "human_browser_assisted"` provenance;
proposals and task updates go through ops 5–6 (SoD); completion is an append-only
event with the evidence refs; handoff names the operator's contribution. Hard
prohibitions: no reverse-engineered endpoints, no session-cookie extraction, no
scraping, no automation of the Arena website. Failure modes defined (incomplete
evidence → `unverified_evidence_incomplete`; credential pasted by mistake →
refuse, rotate, never store the value). Open items for Roger: long-term home for
evidence files (Drive vs workspace vs Supabase Storage — Storage has no buckets;
creating one needs approval); brief template form; whether a distinct
`processing_state` value is needed for this workflow's sources.

## 6. Other reconciliation updates made

- **DESIGN §0 updated:** header marked superseded; new **§0.3 "Dec 8, 2026 re-review
  deltas"** records the 211-row snapshot, v1.0–v1.7 (with the correction that the
  Dec 7 version range was incomplete), NULL hashes everywhere, gaps 20/34/64, the
  append-only trigger enforcement, the new P0s/events 94–98, the event-97/task
  retrieval, the op-1 bootstrap gap, and the `_require_chain_ok` consequence.
- **Tests re-verified by the reconciler:** `python3 -m unittest discover -s
  amacg/tests` → **145 tests, OK** (0.537s). No code was changed in this
  reconciliation, so the count is unchanged — it is a re-verification, not a new
  result.
- **Open discrepancies carried (not resolved by guessing):**
  - The browser's first checkpoint listing showed different names — unreproduced,
    thrice-verified otherwise. Open.
  - The 3rd new live task (34 total − 31 − 2 named P0s) is unnamed in the
    re-review summary. Open until a live task-title read.
  - Checkpoint supersede graph is a DAG with a fork, not the linear chain the
    design assumes (§3 op 8 validation and §4.4): the design needs a branch-aware
    amendment before any new checkpoint is created; the verifier does not flag
    forks (it checks cycles/self-links/missing targets only).
  - v1.0/v1.1 share a name; all 24 checkpoints state `"active"`; newest
    checkpoint v1.7 predates events 94–98 (stale head).
  - `jsmsnrhumbpiqfklnvih` still not accessible from this account.
  - Handoff blockers still open after this reconciliation: 2 (no `service_role`
    key), 4 (registry scope column), 5 (audit atomicity), 6 (seed gap: events
    seq 1–5 NULL title/event_type/summary), 7 (owner identity is the literal
    agent id `"owner-operator"`), 9 (apex-core temporarily public — revert
    commitment tracked separately, goal_91ebb0276aae). Blocker 1 resolved (§0).
    Blocker 3 resolved as a policy proposal (§3), not as an implemented fact.
    Blocker 8 (re-review not folded in) resolved by this report.

## 7. Upload-readiness verdict

### TASKS (18 staged rows) — **READY-WITH-CHANGES**
The changes in §2 have been applied to the staged file. Uploadable **only after**
these preconditions, in order:
1. Read `information_schema` for `agios.tasks`: confirm `priority` is integer,
   `build_level` is text, `created_at`/`updated_at` have defaults (or set them at
   insert), `execution_lane` is free text (or map staged values to live values).
2. Read all 34 live task titles: confirm no staged title duplicates a live one
   (covers the unnamed 3rd new task and the 28 unknown older titles).
3. Read live distinct `tasks.priority` values: confirm the 100/50/25 scale or
   remap before insert.
4. Read live distinct `tasks.build_level` values: fill `build_level` from the
   live vocabulary (known value: `"service"`) or confirm NULL is accepted.
5. Confirm staged task UUIDs do not collide with live task UUIDs.
6. Insert in file order (verified topological). Do not apply any production
   schema, RLS, auth, secret, or deployment change as part of this upload.
7. Add cross-references from the staged tasks to the two live P0 tasks where
   themes overlap (workforce loop ↔ P0 #1; capability profiling ↔ P0 #2), as
   `metadata` notes at insert time.

### EVENTS (7 staged phase milestones) — **NOT-READY**
- All seven are conditional by design ("record only when exit criteria are met");
  no phase's exit criteria are met — Phase 0 is not live.
- Their hashes cannot be computed: the live head hash is NULL and the hash-chain
  policy (§3) is undecided. The payload README's "read the live chain head" step
  is impossible as written until the policy is approved.
- They reference staged task UUIDs that do not exist live yet — they can only be
  inserted after the tasks land.
- Do not upload any of the seven now. Revisit after the hash policy is approved
  and Phase 0's exit criteria are actually met.

### OVERALL — **READY-WITH-CHANGES (tasks only; events deferred)**
Owner decisions still needed before upload: (a) confirm the 100/50/25 priority
scale and the `build_level` vocabulary from a live read (or delegate the read);
(b) approve the hash-chain policy in §3 before any event upload (not needed for
the task upload); (c) the upload itself is a production data write — it proceeds
under the existing owner authorization for findings/tasks into the continuity
mechanism, with the preconditions above completed first. No schema, RLS, auth,
secret, or deployment change is part of this upload.
