# AMACG Gateway — Security Review

- **Date:** 2026-12-08
- **Reviewer:** WF-03 (gateway security / RLS review), AGIOS workforce, Class B
- **Owner:** Roger Saucier
- **Scope:** staged local build only — `amacg/gateway/registry.py`,
  `amacg/gateway/audit.py`, `amacg/gateway/service.py`,
  `amacg/gateway/operations.py` (read for context), design §2, and the
  reconciliation criterion 2 section. No live Supabase access, no
  production change, no secrets in this document.
- **Status:** REVIEW ONLY. Findings are about the staged code as it
  stands. Nothing here is wired, deployed, or pushed.

## 0. Verdict in one paragraph

The staged gateway's *permission logic* is sound: default deny,
fail-closed checks, sticky revocation, no permission cache, and an
audit entry per call. Two structural gaps remain, both already known
as handoff blockers: **per-workstream scope is not enforced in the
live dispatch path** (blocker 4 — a staged fix now exists as
`gateway/scope_enforcement.py`, NOT wired in) and **the audit log is
a separate transaction from the operation it records** (blocker 5).
The largest finding is one the reconciliation does not name as a
blocker: **the built code has no authentication at all** — the
design's scrypt API-key scheme (§2.2) exists only on paper, and
`dispatch()` trusts whatever `agent_id` the caller supplies. That
is contained today only because there is no transport: `dispatch`
is in-process, the mirror is local SQLite, and no live Supabase
write path exists. It becomes the first Critical on the day any
network adapter is bound, and it must be built before that day, not
after. RLS deny-all on the live project is preserved in this wave
trivially — the build touches nothing live — but the design moves
all enforcement into gateway code behind a service-role-equivalent
credential, so the gateway itself becomes the single point of trust.

## 1. What was reviewed, and how

| Item | Evidence |
|---|---|
| `gateway/registry.py` | Read in full (240 lines) |
| `gateway/audit.py` | Read in full (181 lines) |
| `gateway/service.py` | Read in full (232 lines) |
| `gateway/operations.py` | Read in full (header + deviation list; spot-checked permission/validation paths) |
| `docs/DESIGN_2026-12-08.md` §2 (and §0.3, §1.4, §3) | Read |
| `AMACG_RECONCILIATION_2026-12-08.md`, criterion 2 | Read |
| New staged module + tests | Written by this reviewer, run locally |
| Live Supabase | **Not accessed** (per assignment); live facts below are quoted from the Dec 8 re-review in the reconciliation report, not re-verified here |

Test baseline before this review: 145/145 pass. After adding the
staged scope module: **176/176 pass** (145 pre-existing + 31 new),
`python3 -m unittest discover -s tests`, amacg module, 2026-12-08.

## 2. Registry permission model — review

### 2.1 What is right

- **Default deny, correctly implemented.** `check_permission`
  returns True only when the agent exists, status is `active`, and
  an `allowed = 1` row exists for the exact operation. Unknown
  agent, revoked agent, unknown operation, and missing table all
  deny. Verified by reading the code and by the existing test
  suite (`test_registry.py`).
- **Fails closed on schema problems.** `check_permission` catches
  `sqlite3.OperationalError` and returns False. A broken or
  missing table cannot accidentally authorise anything.
- **Revocation is sticky and immediate.** `revoke_agent` sets
  status; `check_permission` re-reads the live table on every
  call. There is no permission cache, deliberately, so revocation
  cannot go stale (design §2.4). Permission rows are kept as an
  audit trail, not deleted.
- **No inheritance.** Grants are per (agent, operation); nothing
  in the code implies one operation from another. `capabilities`
  is stored but grants nothing (design §1.4: informational only).
- **Injection-safe by construction.** Every query is
  parameterised; no string-built SQL anywhere in the three files
  reviewed. There is no generic-SQL path: dispatch routes only to
  the 12 named operations (reconciliation criterion 3, verified).
- **Dispatch checks permission before the operation runs**, and
  re-checks inside the operation (defence in depth). Denials are
  audited. Idempotent replays are still permission-checked, so a
  revoked agent cannot replay a stored success
  (`test_service.py`: `test_replay_after_revocation_is_denied`).
- **Separation of duties** is enforced in op 6
  (`task.update.apply` refuses the proposal's own author), with
  the owner exemption recorded in the audit row.

### 2.2 Weaknesses in the model as built

- **No authentication exists in the built code (see H1, §5).**
  The registry stores no API-key hash, no `api_key_prefix`, no
  `kind` column — all of which the design (§1.4, §2.1–2.2)
  specifies. `dispatch(conn, agent_id, ...)` takes `agent_id`
  as a plain argument. Any caller of `dispatch` can claim to be
  any registered agent, including the owner agent.
- **Owner identity is a hard-coded string.** `operations.py`
  deviation 4: the owner is identified by agent id
  `"owner-operator"`, because the registry stores no agent kind.
  Combined with H1, the separation-of-duties owner exemption is
  currently claimable by any dispatch caller. This is a staging
  artefact, not a design flaw — but it must be resolved (agent
  `kind` column + real authentication) before any transport
  exists, and production owner identification is already a
  staging-gate item (design Q7/Q8).
- **`check_permission` catches only `OperationalError`.** Any
  other `sqlite3.Error` (e.g. a corrupt database) propagates out
  of `dispatch` — the permission check sits *outside* the
  `try/except` that wraps the operation call in `service.py`.
  A corrupt registry DB would crash the dispatch call instead of
  denying it. Low severity, one-line fix (catch `sqlite3.Error`,
  or move the check inside the guarded block), but it is a
  fail-open-shaped edge in otherwise fail-closed code.
- **Write grants have no expiry in the built registry.** The
  design (§2.3) recommends short `expires_at` values for write
  operations (7 days for `task.update.apply` /
  `checkpoint.create`). The `amacg_agent_permissions` table has
  no `expires_at` or `status` column. Grants are therefore
  indefinite until explicitly revoked. Revocation works and is
  immediate, so this is a hygiene gap, not an enforcement hole —
  but it should be added with the scope-column schema change,
  since both touch the same table.

## 3. Per-workstream scope gap (handoff blocker 4)

### 3.1 The gap, precisely

The design (§2.3) grants permissions per **(agent, operation,
scope)**, where scope is a workstream ID or `*`. The built
registry stores only **(agent, operation)** — no scope column —
and `check_permission` takes no scope argument. Consequences in
the live dispatch path today:

- An agent granted `continuity.retrieve` can read **all eight**
  workstreams (`AGIOS_CORE`, `BUSINESS_OPS`, `CONTINUITY`,
  `INTERNAL_ASSETS`, `MONETIZATION`, `MOSA`, `REVENUE`,
  `WORKFORCE`), not just the ones it was meant to see.
- An agent granted `event.append` can append events to **any**
  workstream, and `task.update.apply` can apply proposals in any
  workstream (subject only to separation of duties).
- Operations record the requested `workstream_id` in the audit
  detail, but nothing enforces it (`operations.py` deviation 1
  states this explicitly — it is labelled, not silent).
- The exposure is bounded in this wave only by the absence of a
  transport and by the small, owner-seeded agent set. It is not
  bounded by any code.

### 3.2 Staged fix (NOT wired in)

New standalone module `amacg/gateway/scope_enforcement.py`
(stdlib only) plus `amacg/tests/test_scope_enforcement.py`
(31 tests, all passing). It adds:

- `amacg_agent_scopes` table — (agent_id, operation,
  workstream_id) PK, `allowed` 0/1, `granted_by`, `granted_at`,
  FK to `amacg_agents` ON DELETE CASCADE. Same conventions as
  the registry: rows are never deleted (revocation sets
  `allowed = 0`), no cache, explicit connection, UTC timestamps.
- `grant_scope` / `revoke_scope` / `list_scopes` — owner-side
  administration; unknown agent or empty operation/workstream
  raises `ValueError`.
- `check_scope(conn, agent_id, operation, workstream_id)` —
  default deny with wildcard matching: a stored operation `"*"`
  covers every operation, a stored workstream `"*"` covers every
  workstream. Unknown/revoked agent, no matching row, or missing
  table all deny. A named-workstream grant never authorises a
  global call (`workstream_id=None` requires a `"*"` workstream
  row — this is the `integrity.verify` case, which the design
  allows globally for the owner only).
- `authorize(conn, agent_id, operation, workstream_id)` — the
  combined dispatch gate: operation permission AND scope,
  returning `(allowed, deny_reason)` with reasons
  `"no_permission"` / `"scope_denied"`. Scope is checked only
  after the permission check passes. The caller-facing response
  should stay a bare 403 (design §3: never reveal which
  permissions an agent does have); the distinct reason is for
  the audit log only.

**Explicitly not done:** the module is imported by nothing. No
existing gateway file was modified. Wiring it into
`service.dispatch` (after the existing `check_permission` call,
extracting `workstream_id` from `params`, auditing the denial
with the distinct reason) is a separate step that touches
`service.py` and needs its own review. Do not present this module
as enforced until that wiring lands and its tests pass.

### 3.3 Design questions the wiring step must settle

1. **Scope column vs scope table.** This module uses a separate
   table, so the existing registry schema is untouched. The
   design's `amacg.agent_permissions` (§1.4) instead carries a
   `scope` column on the permission row itself. At the staging
   gate, pick one: either migrate the registry to the design's
   shape (scope column + expiry + status) and retire this
   module's table, or adopt this module's table as the
   implementation and amend the design. Two sources of truth for
   scope must not coexist.
2. **`source.retrieve` scoping is ambiguous in the design.**
   `source_registry` has no `workstream_id`; the design (§3.3,
   assumption A3) resolves scope through the requesting agent's
   `workstream_id` parameter and the `source_refs` of the citing
   event/artifact. The scope check as staged uses the request's
   `workstream_id` parameter verbatim. That is the design's
   answer, but it means a source is reachable through any
   workstream the agent holds scope for, not only the workstream
   that cited it. Flag for the staging gate; do not silently
   tighten or loosen it.
3. **`integrity.verify` global scope.** As staged, a global call
   requires a `"*"` workstream row. The design allows it globally
   "for the owner only" (§3). The wiring step must ensure a
   researcher agent cannot obtain global verify by holding a
   `"*"` scope for a different operation — the staged
   `check_scope` already prevents that (wildcards are per
   operation), but the grant procedure must not hand out
   `("*", "*")` casually.

## 4. Audit-atomicity gap (handoff blocker 5)

### 4.1 The gap, precisely

`audit.log_action` owns its own transaction (`BEGIN IMMEDIATE` …
commit). Operations commit their own writes first, then call
`log_action` as a separate transaction; `service.dispatch` adds
a fallback audit entry when an operation returns no `audit_ref`.
Consequences:

- **Crash window.** A crash (or a killed process, or an
  exception in `log_action` itself) between the operation commit
  and the audit commit leaves an operation with no audit row.
  The operation happened; the record that it happened did not.
  The window is small — the audit call follows the commit
  immediately — but it is real, and it is exactly the failure
  mode an audit log exists to exclude.
- **The reverse direction is also un-atomic.** If the operation
  commit succeeds but the process dies before the audit, the
  audit is missing; if the audit commit succeeds, the operation
  is already durable. There is no state in which the audit
  exists but the operation does not (operations audit after
  committing), so the failure mode is *missing* audit, not
  phantom audit. That is the better direction to fail in, and
  it is worth recording: a missing audit row is detectable by
  reconciliation (operation result with no matching audit row),
  a phantom audit would not be.
- **The audit chain itself is sound as designed.** Hash-chained
  (`GENESIS` head, `previous_audit_hash` linkage, canonical-JSON
  hashing via `amacg.canonical`), `verify_audit_chain`
  recomputes every link, and the module exposes no update/delete
  function. Tampering with a stored entry is detectable by the
  verifier — *if* the verifier is run against an independent
  copy. See M2.

### 4.2 Fix options (proposed, not implemented)

1. **Single transaction (preferred for the mirror).** Pass the
   audit entry through the same connection/transaction as the
   operation: the operation builds its writes and its audit row,
   then commits once. Requires `audit.py` to expose an
   append-without-commit variant (the foundation worker owns
   `audit.py` — `operations.py` deviation 3 already flags this).
   One commit, no window.
2. **Outbox pattern (preferred if the audit ever leaves the
   mirror).** Write the audit row into an outbox table in the
   same transaction as the operation, then relay outbox rows to
   the audit log asynchronously. Survives a crash, but adds a
   relay component and a second failure mode (relay lag).
3. **Reconciliation sweep (compensating control, not a fix).**
   A periodic job that compares operation results
   (idempotency-key store, event sequence numbers) against audit
   rows and flags gaps. Detects the failure after the fact; does
   not prevent it. Worth having regardless of option 1 or 2,
   because it also catches a compromised or buggy audit path.

Until one of these lands, the honest statement is: *the audit
log is complete on the normal path and on every tested path, but
is not atomic with the operation, so a crash in the commit-to-
audit window can leave an unaudited operation.*

## 5. RLS deny-all preservation

### 5.1 Live state (quoted from the Dec 8 re-review, not re-verified here)

- RLS is **deny-all on all 6 `agios` tables** (anon +
  authenticated denied everything; only `service_role` /
  `postgres` can read/write). 211 rows total (workstreams 8,
  tasks 34, events 95, checkpoints 24, sources 9, artifacts 41).
- Append-only **is** enforced at DB level:
  `reject_immutable_mutation()` trigger guards UPDATE/DELETE on
  events, checkpoints, sources, artifacts; `touch_updated_at()`
  on tasks/workstreams; 5 FKs.
- No backups configured. Auth 0 users. No storage buckets, no
  Edge Functions. Hash chain declared but not implemented
  (`event_hash` / `previous_event_hash` NULL in every event
  examined; sequence gaps at 20, 34, 64). Every gateway write
  calls `_require_chain_ok`, which refuses writes while the live
  chain does not verify — so **no gateway write can reach the
  live project until the hash-chain policy is decided**. That
  gate is currently the strongest live-data protection in the
  build, and it is a *refusal*, not a repair: it blocks writes
  rather than fixing history, which is the correct posture.

### 5.2 Preservation assessment

- **This wave preserves RLS trivially and completely.** The
  staged build touches only the local SQLite mirror. Zero live
  writes were made, no live schema/RLS/auth change was proposed
  in code, and no credential is present in the repo. There is
  nothing in the staged code that could alter a live policy.
- **The design moves all enforcement into gateway code.**
  `service_role` bypasses RLS by design, so once the gateway
  holds the service-role key, RLS no longer constrains the
  gateway at all — it constrains *everyone else*. That is the
  intended architecture (one credential, one holder, design
  §1.1), but it means a gateway bug is a full bypass: a scope
  error, a permission-check omission, or an operation that
  writes outside its declared set would reach the live tables
  unimpeded. RLS cannot be the backstop for the gateway's own
  mistakes. The backstops are: the permission/scope checks, the
  audit log, the `_require_chain_ok` write gate, and the
  append-only trigger (which does still bind even
  `service_role` — a genuine second layer for history
  mutation, though not for unauthorised reads or inserts).
- **The proposed `amacg` schema has no RLS specified.**
  The design (§1.4) proposes four new tables
  (`agents`, `agent_permissions`, `gateway_audit_log`,
  `proposals`, `handoffs`) in a separate `amacg` schema, but
  gives them no RLS policy. If they are created in production,
  they must be created with deny-all for anon/authenticated and
  service-role-only access — the same posture as `agios.*` —
  and the `agents` table deserves special attention: it will
  hold scrypt password hashes, and a readable hash column is an
  offline brute-force target. **Do not create the `amacg`
  schema without an explicit RLS statement for each table.**
  This is a staging-gate checklist item, not a code change.
- **No backups is a live risk the gateway inherits.** With no
  backup configured on AGIOS-CONTINUITY-CORE, a gateway bug
  that writes bad data (an event with a wrong linkage, a task
  update applied to the wrong row) has no restore point. The
  append-only trigger limits the damage to *additive* bad data,
  not destruction — but additive bad data in a hash chain is
  still a chain-integrity incident. A backup (or at minimum a
  tested export) should exist before the first live write, and
  the first live write should be a single, reviewed, reversible
  event, not a batch.

## 6. Threat list

Severity is judged against the staged code as it stands today
(no transport, local mirror only). "Exposure today" is therefore
low for most items; the severity reflects what the flaw *is*,
and the notes say when it becomes live.

### High

| # | Threat | Detail | Exposure today / when it becomes live |
|---|---|---|---|
| H1 | **No authentication in the built code** — `agent_id` is caller-asserted | Design §2.2 specifies scrypt API keys (`api_key_hash`, `api_key_prefix`, `hmac.compare_digest`, constant-time verify). None of it is built: the registry has no key columns, no auth module exists, and `dispatch(conn, agent_id, ...)` trusts its argument. Any caller of `dispatch` can act as any agent, including `owner-operator`, and thereby claim the separation-of-duties owner exemption. | Contained today: `dispatch` is in-process only, no HTTP server exists. **Critical the moment any network adapter is bound.** Auth must be built and tested *before* the transport, not after. |
| H2 | **Per-workstream scope not enforced in the dispatch path** | §3.1. Any operation grant is effectively a `*`-scope grant. A read agent sees all 8 workstreams; a write agent can write to any of them. Staged fix exists (`scope_enforcement.py`, 31 tests) but is **not wired in**. | Live in the staged code today (in-process only). Becomes a real cross-workstream exposure as soon as a second agent with a narrow intended scope is registered — even before any transport. Wire the module or migrate the registry before registering a second agent. |
| H3 | **Gateway is a single point of trust behind a service-role-equivalent credential** | RLS bypasses for `service_role` by design. A permission-check omission, a scope error, or an operation writing outside its declared set reaches live tables unimpeded. The append-only trigger still binds `service_role` for history mutation, but not for unauthorised reads or inserts. | Not live today (no live credential in the staged build; mirror only). Live from the first staging deployment that holds the real key. Mitigations: the permission/scope checks, the audit log, `_require_chain_ok`, the trigger, and — before first live write — a backup/export. |

### Medium

| # | Threat | Detail |
|---|---|---|
| M1 | **Audit is a separate transaction from the operation** (§4) | Crash between op commit and audit commit leaves an unaudited operation. Small window, real failure mode. Fix: single-transaction audit (needs an `audit.py` change by the foundation worker) or an outbox; add a reconciliation sweep as a compensating control either way. |
| M2 | **Audit append-only by discipline only (mirror); no external anchor** | `audit.py` exposes no update/delete function, and the hash chain detects tampering — but in the SQLite mirror there is no DB trigger enforcing append-only (unlike the live `reject_immutable_mutation()` trigger), and the audit log lives in the same file as the data it audits. A compromised gateway process can rewrite both the data and the chain consistently. Detection requires running `verify_audit_chain` against an independent copy. In production the audit log should live where the gateway's own process cannot rewrite history unobserved (separate store, or periodic hash anchoring into `continuity_events` — which design §1.1 rule 5 already requires for security-relevant decisions; verify that rule is implemented, not just stated). |
| M3 | **No rate limiting** | Design §2.2 specifies 60 requests/minute per agent, burst 10, `429` + audit on exceed. Not implemented anywhere in the built code. A runaway or compromised agent can flood the gateway (and, once a live backend exists, the Supabase project) without a gateway-local brake. In-process only today, so the blast radius is local CPU/SQLite; becomes live with any transport. |
| M4 | **Owner identity is a hard-coded agent id** | §2.2. `operations.py` deviation 4: `"owner-operator"` is the owner by string comparison. Anyone who can call `dispatch` as that id (see H1) bypasses separation of duties. Fix with H1: a real `kind` column on the agent table plus authenticated identity. |
| M5 | **Proposed `amacg` schema tables have no RLS specified** | §5.2. Four new production tables are proposed with no RLS policy. If created without deny-all + service-role-only, they may be readable/writable by anon/authenticated roles — and `agents` would expose scrypt hashes to offline brute force. Staging-gate item. |
| M6 | **Live project has no backups; hash chain unimplemented** | Quoted from the Dec 8 re-review. No restore point before the first live write; `event_hash` NULL everywhere and sequence gaps at 20/34/64 mean the live chain currently fails verification on contiguity alone. `_require_chain_ok` blocks gateway writes until this is resolved — the correct posture, and the reason no live write has happened. Do not weaken that gate to "get writes flowing". |

### Low

| # | Threat | Detail |
|---|---|---|
| L1 | **Error text may leak internals once a transport exists** | `service.dispatch` returns `"unexpected %s: %s" % (type(exc).__name__, exc)` in the 500 envelope, and audit detail records the same string. Fine for local debugging; a transport adapter must strip exception detail from caller-facing responses (design §1.5 already requires that transport errors never leak stack traces — extend the rule to operation errors). |
| L2 | **Idempotency store is unbounded, no expiry** | `amacg_idempotency_keys` stores the full result JSON per key with no TTL or pruning. Growth is bounded by write volume, which is low, but a long-lived gateway accumulates stale replayable results indefinitely. Add a retention rule at the staging gate. Note in its favour: replays are permission-checked and audited. |
| L3 | **`check_permission` can propagate non-`OperationalError` sqlite errors out of `dispatch`** | §2.2. A corrupt registry DB crashes the call instead of denying it. One-line fix; fail-closed shape is otherwise correct. |
| L4 | **`continuity.retrieve` accepts any `event_type` filter** | Documented deviation (`operations.py` deviation 9): reading pre-gateway event types is unrestricted by the gateway vocabulary, by design (§3.7). Read-only exposure; noted for completeness, not a finding against the implementation. |

### Explicitly checked and NOT a finding

- **No generic SQL / no unrestricted table writes.** Dispatch routes
  only to named operations; every write path is a named operation
  with permission + validation + audit (reconciliation criterion 3).
- **No secret material in the staged code or this review.** No API
  key, token, password, or credential appears anywhere in the
  gateway source, the new module, the tests, or this document.
  The Supabase project ref (`fvdwdwpdlmicqdrxmijd`) is public
  infrastructure naming, per repo rules.
- **No history mutation path.** No UPDATE/DELETE on
  `continuity_events` in code; checkpoints are insert-only;
  task rows change only through an approved proposal (op 6).
- **Input validation is strict.** Unknown fields rejected,
  typed validators, size caps (1 MiB body, 64 KiB payload),
  unresolvable references rejected — verified in
  `operations.py` and its tests.
- **No fabricated hashes in the staged build.** Mirror hashes are
  labelled TEST-ONLY; no backfill exists anywhere; the live
  hash-chain question is a proposal, not a fait accompli
  (reconciliation criterion 4).

## 7. Recommendations (ordered)

1. **Build authentication before any transport (H1).** Implement
   design §2.2 (scrypt key hash + prefix + `hmac.compare_digest`,
   `kind` column, `active`-only auth) and a test proving that a
   caller cannot act as another agent. Do not bind an HTTP
   adapter — even loopback — until this exists. This is the
   single highest-leverage item in this review.
2. **Wire per-workstream scope before registering a second agent
   (H2).** Either wire `scope_enforcement.authorize` into
   `dispatch` (proposed integration point in the module
   docstring) or migrate the registry to the design's scope-column
   shape — but pick one source of truth for scope (§3.3 Q1) and
   record the decision in the design. Seed scope rows for the
   existing agents at the same time; an agent with an operation
   grant and no scope row must be denied, not grandfathered.
3. **Make audit atomic with the operation (M1).** Single-transaction
   audit via an `audit.py` append-without-commit variant, owned
   by the foundation worker; add a reconciliation sweep as a
   compensating control regardless.
4. **Specify RLS for the `amacg` schema before creating it (M5),
   and confirm a backup/export exists before the first live write
   (M6).** Both are staging-gate checklist items; neither is a
   code change, and both are easy to forget.
5. **Add rate limiting (M3) with the transport adapter**, and
   strip exception detail from caller-facing error responses
   (L1) in the same pass.
6. **Add `expires_at` to permission grants (and scope grants)**
   when the registry schema is next touched (§2.2), so write
   grants are short-lived by default as the design recommends.
7. **Do not weaken `_require_chain_ok`.** The live hash-chain
   policy (going-forward chain, no backfill) must be decided and
   a verified starting point established before any gateway write
   reaches the live project (design §0.3; reconciliation §4).

## 8. Open items (not resolved by this review)

- Live Supabase was not accessed; the live facts in §5.1 are
  quoted from the Dec 8 re-review and were not re-verified here.
- The scope-table-vs-scope-column decision (§3.3 Q1) is open.
- `source.retrieve` scoping through `workstream_id` (§3.3 Q2) is
  the design's answer but is broader than per-source scoping;
  needs a staging-gate call.
- Whether security-relevant audit decisions are also emitted as
  `continuity_events` rows (design §1.1 rule 5) was not verified
  in code during this review — the audit log is gateway-local in
  the staged build; confirm at the staging gate (relates to M2).
- The LMArena human-mediated workflow, the HTTP transport, and
  the MCP/Edge Functions upgrade path are out of scope for this
  review (criteria 5–6, reconciliation §4–§5).
- The `amacg` schema, agent registration, and key issuance are
  all still proposed/gated — nothing in this review authorises
  creating them in production.

## 9. Files delivered by this review

- `amacg/docs/SECURITY_REVIEW_2026-12-08.md` — this document.
- `amacg/gateway/scope_enforcement.py` — staged per-workstream
  scope module (stdlib only; **not wired into the gateway**).
- `amacg/tests/test_scope_enforcement.py` — 31 tests for the
  staged module; full suite **176/176 pass** (145 pre-existing
  + 31 new).
- No existing gateway file was modified. No push, no Supabase
  write, no production change, no secrets.
