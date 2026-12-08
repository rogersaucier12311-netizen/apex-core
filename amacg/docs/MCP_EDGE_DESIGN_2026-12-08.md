# AMACG on Supabase Edge Functions — MCP Service Design (Preferred Production Shape)

- **Date:** 2026-12-08
- **Status:** DESIGN ONLY — no code written, nothing deployed, no Supabase write, no GitHub push, no secrets created or used.
- **Author:** WF-02 (MCP-on-Edge-Functions design), Class A local researcher, AGIOS workforce.
- **Owner:** Roger Saucier.
- **Assignment source:** continuity event 97 (`6746a6bb-4598-46c2-8855-578f1d74e271`, `OWNER_IMPLEMENTATION_HANDOFF`, seq 97) and task `e78eb9cb-a875-4d37-8e44-90c0b6cea660` ("Build shared AGIOS continuity access for Meta Muse and assess LMArena website workflow"), which propose AMACG "preferably a narrowly scoped MCP service on Supabase Edge Functions after authentication and client compatibility validation".
- **Target project:** Supabase **AGIOS-CONTINUITY-CORE**, ref `fvdwdwpdlmicqdrxmijd`, region `us-east-1`, Free plan. Data lives only in the `agios` schema (6 tables, 211 rows as of the Dec 8, 11:45 EST re-review: workstreams 8, tasks 34, continuity_events 95, continuity_checkpoints 24, source_registry 9, artifact_registry 41). RLS is deny-all on all 6 tables; 0 auth users; no Edge Functions; no backups configured.
- **Base design this document builds on:** `amacg/docs/DESIGN_2026-12-08.md` (the local Python service, v0.1 dev path) and `AMACG_RECONCILIATION_2026-12-08.md` (criterion 2 gap assessment, criterion 3 bootstrap gap, §4 architecture gap). Operation numbers (§3) and section references (§n) below refer to that base design unless stated otherwise.
- **Scope guardrail:** this is the AMACG **gateway** exactly as specified in event 97 and the base design. It is **not** the "Interphase" concept from the SIDED/SIDID acronym system. Nothing in this document reframes the gateway as an interphase or merges it into one.
- **No secrets in this document.** No credential values, no hash values invented anywhere in it.

> **Explicit statement — nothing is deployed.** This document is a design only. No Edge Function has been created or deployed, no `amacg` schema or table exists in production, no RLS policy or auth setting has been changed, no secret has been set, no production row has been read or written by this worker, and no MCP endpoint exists anywhere for this gateway. Every production step named here is a *proposed* step that requires Roger's specific approval first (§6). The only running gateway that exists is the staged local Python service described in the base design.

---

## 0. What "preferred production shape" means — and what it does not change

Event 97's proposed architecture is a **narrowly scoped MCP service on Supabase Edge Functions**. That preference fixes three things about production shape and nothing else:

1. **Where the gateway runs:** as Deno/TypeScript Edge Functions on Supabase's infrastructure, reached over HTTPS at the project's function URL — instead of as a local Python process on the owner's machine reachable over loopback/Tailscale.
2. **What wire protocol agents speak:** the Model Context Protocol (MCP) over Streamable HTTP — instead of the local service's bespoke JSON-over-HTTP envelope.
3. **Where the server-side credential lives:** as a Supabase-managed Edge Function secret, read at runtime from the function environment — instead of a local environment variable / secrets file on the owner's machine.

Everything else is carried over unchanged from the base design, because the base design was deliberately written transport-agnostic (§1.5):

- The **10 operation contracts** (§3 of the base design) — their permissions, validation rules, read/write sets, size caps, and idempotency semantics.
- The **permission model** (§2) — per-agent, per-operation, per-workstream grants in `amacg.agent_permissions`; deny by default; no inheritance; separation of duties on op 6.
- The **integrity rules** (§4) — append-only events, gateway-computed hashes, `_require_chain_ok` refusing writes while the chain does not verify, no backfill, no auto-repair.
- The **audit rules** (§1.1 rule 5, §1.4) — every request audited, security-relevant decisions also recorded as `continuity_events` rows.
- The **event payload shape** (§3.7) — including the controlled event-type vocabulary and gateway-set `provenance`.
- The **handoff record format** (§5).

The design question this document answers is therefore narrow: *how do the 10 operations, the auth model, and the audit/integrity rules map onto an MCP server running as Supabase Edge Functions, what still has to be validated before that is real, and what needs Roger's approval before any of it happens?*

### 0.1 Why Edge Functions is the preferred shape (and its limits)

- **No always-on host to maintain.** The gateway runs only when called. The owner does not need a machine awake, a Tailscale node up, or a port open for an agent to reach it.
- **Credential handling is Supabase-managed.** The `service_role` key the gateway needs is already injected into the Edge Function environment by Supabase (see §2.2); it does not have to be copied onto a laptop, emailed, or stored in a local file. Setting *custom* secrets still requires Owner/Administrator role (see §2.2 sources).
- **One public URL, standard protocol.** Any MCP-capable client that can reach HTTPS can connect, instead of needing a Tailscale membership or a local network path.
- **Limits that shape the design:**
  - Edge Functions are **stateless per invocation** (Deno runtime). Anything that must persist across calls — agent registry, permissions, audit log, idempotency keys, the write lock — must live in Postgres (`amacg` schema), not in function memory. The local service's in-memory rate limiter (§2.2 of the base design) cannot be carried over as-is; §2.5 gives the replacement.
  - Edge Functions are **Deno/TypeScript**, not stdlib Python. The staged local service is Python; the Edge implementation is a **port** of the transport-independent core, not a reuse of it. The operation contracts are the same; the code is not. (See §7.)
  - The project is on the **Free plan, Nano**. Edge Function invocation limits, concurrent-execution behaviour, and any per-project quotas on the Free plan are a deployment-time check, not a design assumption. This document does not assert any quota number.
  - **The gateway still cannot write to the live project today.** The hash-chain policy is undecided (reconciliation §3: "genesis at 99" is a proposal for Roger's decision, not an approved fact), the live chain head (seq 98) has a NULL `event_hash`, and `_require_chain_ok` refuses every write while the chain does not verify. Moving the transport to Edge Functions changes none of that. The Edge service, if ever deployed, would start **read-only until the hash-chain policy is approved and the chain-start event exists** — exactly like the local service.

---

## 1. Service layout on Edge Functions

### 1.1 One function, one MCP endpoint

The MCP specification's Streamable HTTP transport requires the server to provide **a single HTTP endpoint path** (the "MCP endpoint") that supports POST (and, in the 2025-03-26 revision, GET for an SSE stream). Source: MCP specification, Transports, protocol revision 2025-03-26 — https://modelcontextprotocol.info/specification/2025-03-26/basic/transports/.

AMACG-on-Edge therefore deploys **one** Edge Function, e.g. named `amacg-mcp`, exposing exactly one route:

```
POST https://fvdwdwpdlmicqdrxmijd.supabase.co/functions/v1/amacg-mcp
```

(One function, not one function per operation. A per-operation function layout would be ten public URLs, ten auth surfaces, and ten places to get the permission check wrong. The narrow scope is enforced *inside* the one function by the tool router — §3 — not by the URL space.)

The function's handler is a thin shell:

```
HTTP request
  → CORS / Origin validation (§2.4)
  → MCP framing: parse JSON-RPC 2.0 envelope, protocol version, method
  → authentication (§2.1) — before any tool dispatch
  → MCP lifecycle methods (initialize, tools/list) — no DB access
  → tools/call → tool router (§3) → permission check → validation
      → operation handler (ported core logic) → Postgres via the
        service-role client → audit write (same transaction where possible, §4.3)
  → MCP-framed JSON-RPC response (or SSE stream, §1.3)
```

No other route exists on the function. Unknown paths and non-JSON-RPC bodies are rejected with a JSON-RPC error, not with a stack trace and not with any credential material.

### 1.2 What runs inside the function

| Layer | Implementation | Notes |
|---|---|---|
| MCP framing | TypeScript, per the pinned spec revision (§1.4) | JSON-RPC 2.0 parse/serialise, `tools/list`, `tools/call`, lifecycle methods. No MCP SDK is assumed; whether to use the official TypeScript SDK or a hand-rolled minimal framing is an implementation decision at build time, recorded then. |
| Auth | Gateway-issued API keys verified against `amacg.agents` (§2.1) | **Not** Supabase Auth JWTs by default — see §2.1 for the decision and its alternative. |
| Permission check | Read `amacg.agent_permissions` per request | No permission cache in v1; revocation must take effect immediately (§2.4 of the base design). |
| Operation handlers | Port of the base design's §3 contracts | Same inputs, outputs, validation, size caps, error codes. The port must pass the same behavioural tests as the Python core (ported test suite, §5.2). |
| Storage | Supabase JS client with the injected `service_role` key, or direct Postgres via the injected `SUPABASE_DB_URL` | The choice is an implementation decision; either way the key never leaves the function environment and never appears in a response. See §2.2. |
| Audit | `amacg.gateway_audit_log` INSERT in the same transaction as the operation where the database allows it | Fixes reconciliation handoff blocker 5 (audit in a separate transaction from the operation). See §4.3. |
| Write serialisation | Postgres advisory lock (`pg_advisory_xact_lock`) or `SELECT … FOR UPDATE` on a gateway lock row | Replaces the local service's in-process lock (§4.2 of the base design). Required because Edge invocations are concurrent and stateless. |

### 1.3 Transport details (Streamable HTTP)

Per the MCP specification (2025-03-26 revision, cited above):

- Every client JSON-RPC message is its own **HTTP POST** to the single endpoint.
- The client **MUST** send `Accept: application/json, text/event-stream`.
- The server replies with either a single JSON object (`Content-Type: application/json`) or an SSE stream (`Content-Type: text/event-stream`) scoped to that request; a notification POST that is accepted gets `202 Accepted` with no body.
- The server **MAY** assign a session ID at initialisation via the `Mcp-Session-Id` response header (2025-03-26 revision). Sessions are a transport concern only: AMACG keeps **no session state** in the function. Agent identity comes from the API key on every request (§2.1), and idempotency keys (§4.2) are the replay protection, not sessions.
- The server **MUST validate the `Origin` header** on all incoming connections to prevent DNS-rebinding attacks, and **SHOULD implement proper authentication for all connections**. AMACG does both (§2.4, §2.1).
- **The deprecated HTTP+SSE transport (two endpoints, from protocol version 2024-11-05) must not be built on.** The 2025-03-26 revision replaced it with Streamable HTTP.

**Design decision — no SSE streaming in v1.** AMACG's tools are short request/response calls (a retrieve, an append, a verify). The function answers every `tools/call` with a single JSON object, never an SSE stream. The endpoint still accepts the `Accept: application/json, text/event-stream` header (the client is required to send it) and still handles the `notifications/initialized` notification with `202`. Streaming is not needed for any of the 10 operations, and not streaming keeps the function stateless and simple. If a future operation genuinely needs progress streaming, that is a design amendment, not a silent change. A client that *requires* an SSE response for `tools/call` is a client-compatibility failure to record in validation (§5.1), not a reason to add streaming silently.

### 1.4 Spec-revision pinning — a known moving target

**The MCP specification has moved materially between revisions, and this is a validation risk, not a detail.** The sources consulted for this design disagree on the current contract:

- The 2025-03-26 revision (modelcontextprotocol.info, cited above): Streamable HTTP with `initialize` handshake, `Mcp-Session-Id` sessions, GET SSE stream.
- Secondary sources describing a **2026-07-28 revision** (e.g. https://software-design.avetavos.com/mcp/en/transports/streamable-http/ and https://agentcat.com/guides/building-streamablehttp-mcp-server/) claim that revision removed the `initialize` handshake and protocol-level sessions, made the endpoint POST-only, and added a `server/discover` RPC plus per-request header mirroring (`MCP-Protocol-Version`, `Mcp-Method`, `Mcp-Name`).

This design **does not pick between them from secondary sources**. The build-time rule is:

1. At implementation start, the implementer reads the **current official MCP specification** (modelcontextprotocol.io) and records the exact revision (e.g. `2025-03-26` or later) in the implementation and in a design amendment.
2. The implementation targets **exactly one** pinned revision. It does not try to support two revisions at once.
3. Client-compatibility validation (§5.1) is run against that pinned revision with the actual Muse client. If the client speaks a different revision, that is a recorded incompatibility to resolve by re-pinning (and re-validating), not by adding a second protocol path.

This is the same discipline as the base design's Q2 (hash construction): do not ship a guessed wire format.

---

## 2. Authentication and authorisation on Edge Functions

### 2.1 Agent identity — gateway-issued API keys (carried over, with one Edge-specific change)

The base design (§2.1–§2.2) authenticates agents with **gateway-issued API keys**, stored as `scrypt` hashes in `amacg.agents`, presented as `Authorization: Bearer <key>`. Supabase Auth is **not** used (0 auth users in the project; this design creates none).

That decision is **carried over unchanged** to the Edge shape, for the same reasons:

- The agents are AI assets and service identities, not human users with passwords and sessions. Supabase Auth is a user-auth system; the gateway needs an agent registry with per-operation, per-workstream grants, which Supabase Auth does not provide.
- The permission model (§2.3 of the base design) is enforced by the gateway reading `amacg.agent_permissions`, not by RLS policies or JWT claims. Changing the identity system would mean re-deriving the permission model from JWTs, which is a different design.
- **No OAuth flow is built in v1.** Event 97 names "revocable credentials/OAuth" as a control family; the implemented control is revocable credentials (API keys, revocation by status change, §2.4 of the base design). OAuth 2.1 as a Resource Server is what the MCP spec's remote-transport guidance points at for remote servers in general, and it is a possible later step — but it requires an Authorization Server, which does not exist for this project, and building one is out of scope for v1. If a future validation finds the Muse client *requires* OAuth to connect to a remote MCP server (some clients do), that finding is recorded under §5.1 and the OAuth question is re-opened as a design amendment with its own approval — it is not assumed away here.

**The one Edge-specific change: where the key hash check happens.** In the local service the check is in-process against the SQLite mirror. On Edge it is a Postgres read of `amacg.agents` by `api_key_prefix`, followed by a `scrypt` verification inside the function (Deno has no stdlib `scrypt` in the Python sense — the implementation must use a WebCrypto-compatible KDF or a vetted Deno library, and the exact construction must be recorded at build time; the stored hash format `scrypt$<salt hex>$<hash hex>$<n,r,p>` from the base design is the contract the Edge implementation must verify against, or the format is changed by amendment with a migration of the seed agents). **The plaintext key is never stored, never logged, never returned.** Verification is constant-time on the hash comparison; a missing prefix and a wrong key are indistinguishable to the caller (same `401`, same audit code `auth.failed`).

**Key transport on the wire:** the API key travels as the `Authorization: Bearer` header on every MCP POST, over HTTPS (Supabase terminates TLS at the edge). The key is *not* placed in the JSON-RPC body, not in a query string, and not in any MCP `_meta` field. A request with no key, a malformed key, or a key for a suspended/revoked agent fails authentication before any tool dispatch, and is audited as `auth.failed`.

### 2.2 How the function reaches Postgres — and where the service-role key lives

This is the single most sensitive part of the design, because the whole gateway's security rests on one fact: **only the gateway holds the `service_role` key, and agents never see it.**

Public Supabase documentation establishes the following (sources: Supabase Docs, "Environment variables" — https://supabase.com/docs/guides/functions/secrets):

- Edge Functions are Deno TypeScript functions, one folder under `supabase/functions/`, deployed with `supabase functions deploy <name>`, reachable at `https://<project-ref>.supabase.co/functions/v1/<name>`.
- **Supabase injects `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY` (legacy) / `SUPABASE_SECRET_KEYS` (newer) into every Edge Function's environment automatically.** The docs state the secret keys "bypass Row Level Security, so use them in Edge Functions and never in a browser".
- Custom secrets are set in the Dashboard (Edge Function Secrets) or with `supabase secrets set`, read with `Deno.env.get(...)`. **Creating or deleting a production secret requires the Owner or Administrator role.**
- Local secrets live in `supabase/functions/.env`, which must be git-ignored.

Design consequences:

1. **The gateway uses the injected `SUPABASE_SERVICE_ROLE_KEY`** (or the equivalent entry in `SUPABASE_SECRET_KEYS` for newer projects — the implementation reads whichever the project actually injects, and records which one). No custom secret needs to be created for the database credential itself. This is a deliberate narrowing: the fewer secrets Roger has to set by hand, the fewer chances to leak one.
2. **The function must be written so the key can never leak into a response, a log, or an error message.** Rules: the key is read once at handler start into a local variable; it is never interpolated into any string that leaves the function; error paths return the generic JSON-RPC error codes from the base design (§3 common rules), never a caught exception's message if that message could contain environment data; Edge Function logs (visible in the Supabase Dashboard) are treated as untrusted output — nothing secret is ever written to them.
3. **The deny-all RLS on `agios.*` is bypassed by the service-role key — by design, and only inside the function.** That is exactly why the function, and not the client, holds the key. The permission model that replaces RLS for agents is the gateway's own `amacg.agent_permissions` table (§2.3 of the base design). **No RLS change to `agios.*` is proposed or needed.** The `amacg` schema tables get their own RLS posture at implementation time (see §6.1, item A3) — they are new tables, so their policy is a new decision, not a change to existing policy.
4. **Local development never uses the injected key.** Local Edge development (`supabase functions serve`) reads local secrets from `supabase/functions/.env`. The AMACG local `.env` must contain **no production key** — the local dev path for the Edge shape is the same SQLite mirror the Python service uses (§6 of the base design), or a local Supabase stack with its own local keys. A dev run must be incapable of reaching production, by the same rule as base design §6.1.
5. **Key rotation for the service-role key is a Supabase-level act, not a gateway act.** If the project's service-role key is ever rotated (Dashboard / API keys), the injected value changes automatically and the function picks it up without redeployment. If the gateway's *agent* API keys are compromised, the procedure is the base design's §2.1 step 5 / §2.2 (suspend the agent, investigate via the audit log, revoke and re-issue).

### 2.3 Permission enforcement on Edge (same model, different failure modes)

The permission model is unchanged (§2.3 of the base design), but the Edge runtime changes two failure modes, and the design must name them:

- **No in-process permission cache.** Every request reads `amacg.agent_permissions` live from Postgres. This is a deliberate performance cost: it is what makes revocation immediate across all concurrent invocations. (A cache shared across stateless invocations would need an external store and an invalidation protocol; v1 does not have one.)
- **Per-workstream scope is enforced — this closes reconciliation handoff blocker 4.** The Python registry stores (agent, operation) only, with no scope column. The Edge implementation's permission table **must** carry the scope column from the base design's §1.4 (`scope` = workstream ID or `*`) from the start, because the Edge service has no local-service history to be compatible with. A permission check is (agent, operation, scope); a grant on `AGIOS_CORE` never authorises `CONTINUITY`.
- **The `*` scope rule stands:** granted only by the owner, with the justification recorded on the grant row. The owner agent is the only agent expected to hold `*` at launch.
- **Separation of duties (op 6)** is enforced in the function exactly as in the base design: the applying agent must not be the proposal's author; the owner is exempt and the exemption is recorded in the audit row.

### 2.4 Origin validation, CORS, and abuse controls

Per the MCP specification's Streamable HTTP security warning (cited in §1.3), the server **MUST validate the `Origin` header** on all incoming connections to prevent DNS-rebinding attacks.

- **Origin allow-list:** the function accepts requests only from origins the owner has explicitly listed. The initial list is **empty except the owner's own tooling origin(s)** — i.e. by default, non-browser clients (which send no `Origin`, or a non-browser `Origin`) are evaluated on their API key alone, while browser-origin requests from an origin *not* on the list are rejected. The exact rule is written at implementation time and recorded; the principle is deny-by-default. (MCP clients are generally not browsers, so `Origin` validation is mostly a defence against a malicious website tricking a browser into calling the endpoint — but the check must still be present, because the endpoint is public.)
- **CORS:** the function handles `OPTIONS` preflight and returns CORS headers. The `Access-Control-Allow-Origin` value is the same allow-list, never `*`. Supabase's own docs note Edge Functions require manual CORS handling (unlike the auto-generated REST API).
- **Rate limiting (Edge replacement for the local in-memory limiter):** the local service's 60 req/min per agent, burst 10, in-memory limiter cannot work across stateless invocations. The Edge replacement is a **Postgres-backed token bucket** in the `amacg` schema (one row per agent: `tokens`, `last_refill_at`), updated in the same transaction as the permission check where feasible, or a best-effort advisory-lock-guarded update. The limits stay 60/min, burst 10, per agent, until the owner changes them. Exceeding the limit returns `429` and is audited as `denied / rate_limited`. This table is part of the gated production DDL (§6.1, item A3), not a silent addition.
- **Body size cap:** 1 MiB per request, same as the base design. The function rejects larger bodies before parsing.
- **Timeout:** the function enforces the base design's 30 s handler timeout as its own internal budget; Supabase's platform execution limits are a deployment-time check, not a design assumption.

### 2.5 What authentication is NOT

- Not Supabase Auth (no users are created, no JWTs are minted, no Auth settings change).
- Not the Supabase anon key as an agent credential. The anon key is public by design and is **not** an agent identity. A request carrying only the anon key is unauthenticated for AMACG purposes.
- Not OAuth in v1 (§2.1). If client validation (§5.1) proves the Muse client requires OAuth, that is a design amendment with its own approval.
- Not mutual TLS in v1. TLS is terminated by Supabase at the edge; client authentication is the API key.

---

## 3. Operation → MCP tool mapping

### 3.1 Mapping table (11 proposed capabilities → 10 operations → 11 MCP tools)

The 11 proposed capabilities from event 97 map to the 10 operations of the base design as established by the reconciliation (criterion 3). The Edge shape exposes them as **11 MCP tools** — one per capability, because `agios_bootstrap` and `agios_get_state` are distinct client-facing capabilities even though they share operation 1's read path, and because a bootstrap tool that returns a state summary is a different contract from a paged event retrieval.

| # | MCP tool name | Capability (event 97) | Base-design operation | Read / Write | Permission required |
|---|---|---|---|---|---|
| 1 | `agios_bootstrap` | `agios_bootstrap` | Op 1 `continuity.retrieve` + bootstrap mode (§3.2) | Read | `continuity.retrieve` |
| 2 | `agios_get_state` | `agios_get_state` | Op 1 `continuity.retrieve` (head/counts) | Read | `continuity.retrieve` |
| 3 | `agios_discover_tasks` | `agios_discover_tasks` | Op 2 `task.discover` | Read | `task.discover` |
| 4 | `agios_get_sources` | `agios_get_sources` | Op 3 `source.retrieve` | Read | `source.retrieve` |
| 5 | `agios_register_findings` | `agios_register_findings` | Op 4 `finding.register` | Write | `finding.register` |
| 6 | `agios_propose_update` | `agios_propose_update` | Op 5 `task.update.propose` | Write | `task.update.propose` |
| 7 | `agios_update_task` | `agios_update_task` | Op 6 `task.update.apply` | Write | `task.update.apply` |
| 8 | `agios_append_event` | `agios_append_event` | Op 7 `event.append` | Write | `event.append` |
| 9 | `agios_create_checkpoint` | `agios_create_checkpoint` | Op 8 `checkpoint.create` | Write | `checkpoint.create` |
| 10 | `agios_verify_integrity` | `agios_verify_integrity` | Op 9 `integrity.verify` | Read (+1 verification event) | `integrity.verify` |
| 11 | `agios_handoff` | `agios_handoff` | Op 10 `handoff.create/accept/complete` | Write | `handoff.create` / `handoff.accept` |

Tool names are exactly the capability names from event 97 (`agios_*`). No new names are invented. The tools are the **only** tools the server advertises in `tools/list`. There is no generic SQL tool, no `agios_query` tool, no `agios_admin` tool, and no tool that exposes a table directly. An agent that asks for anything outside these 11 tools gets a `tools/call` error for an unknown tool, audited as `unknown_operation`.

### 3.2 Tool-by-tool contract (what changes vs the base design, and what does not)

Common MCP mapping rules for all 11 tools:

- **Input:** the MCP `tools/call` `arguments` object is exactly the base design's `params` object for that operation (§3 common rules). No extra MCP-only fields are added to the operation contract. The base design's request envelope (`operation`, `agent_id`, `params`, `idempotency_key`) maps as: `operation` → the tool name; `agent_id` → resolved from the API key, **never** taken from the arguments (an `agent_id` field in `arguments`, if present, is rejected as an unknown field); `params` → `arguments`; `idempotency_key` → an `arguments.idempotency_key` field on write tools (see §4.2).
- **Output:** the tool result's `content` is a single `{"type": "text", "text": "<JSON string>"}` block carrying the base design's `result` object, plus the MCP `structuredContent` field carrying the same object when the pinned spec revision supports it. The base design's response envelope fields (`ok`, `operation`, `result`, `error`, `audit_id`) are preserved inside that JSON: `audit_id` is always present so any result can be traced to its audit entry. `isError: true` is set on the MCP result exactly when `ok` is `false`.
- **Errors:** the base design's error codes are preserved verbatim (`validation_failed` 400, `no_permission` 403, `auth.failed` 401, `integrity_failed` 503, `not_found` 404, `rate_limited` 429, `separation_of_duties` 403, `proposal_not_open` / `task_changed_since_proposal` 409, `duplicate_proposal` / `duplicate_artifact` / `duplicate_checkpoint_version` as validation failures). At the MCP layer these surface as a tool result with `isError: true` and the error object in the JSON text — **not** as a JSON-RPC error, except for malformed JSON-RPC framing itself. This keeps the error contract identical between the local service and the Edge service.
- **Size caps:** the base design's caps apply unchanged (1 MiB request body; event `payload` 64 KiB; `checkpoint_payload` 256 KiB; `context_bundle` 64 KiB; list operations cap 100 rows with `limit`/`cursor` pagination).

#### Tool 1 — `agios_bootstrap` (NEW vs the base design's op 1 as implemented)

This tool **closes the reconciliation's criterion-3 gap**: op 1 as implemented in the Python service selects from `continuity_events` and `continuity_checkpoints` only — it does not return the workstream list, task/source lists, or chain-head counts, so `agios_bootstrap` / `agios_get_state` were not truly served. The Edge implementation must include the bootstrap mode from the start, not repeat the gap.

- **Permission:** `continuity.retrieve` on the requested workstream(s).
- **Arguments:** `{ "workstream_id": "<id>" | null, "include": ["workstreams", "chain_head", "counts", "checkpoint_head", "tasks", "sources"] | null (default: all), "task_limit": <1–100, default 20>, "source_limit": <1–100, default 20> }`.
- **Returns:** `{ "workstreams": [ {workstream_id, name, status, …} ], "chain_head": { "sequence_no": <int>, "event_hash": "<hash>" | null }, "counts": { "workstreams": <n>, "tasks": <n>, "continuity_events": <n>, "continuity_checkpoints": <n>, "source_registry": <n>, "artifact_registry": <n> }, "checkpoint_head": { "checkpoint_id", "version", "created_at", "state" } | null, "tasks": [ <task rows, same shape as op 2, capped> ], "sources": [ <source_registry rows, capped> ], "hash_chain_state": "verified" | "unverified_null_hash_fields" | "unknown", "notes": ["<human-readable caveats, e.g. chain head hash is NULL; see reconciliation §3>"] }`.
- **Honesty rule:** `chain_head.event_hash` is returned verbatim as stored — `null` today (the live head, seq 98, has a NULL `event_hash`). The tool **never** fabricates a hash, never reports the chain as verified when it is not, and carries the `hash_chain_state` field so a client can see the unhashed-history fact without having to infer it. The `notes` array states the standing caveats in plain language (hashes absent for events 1–98; sequence gaps at 20, 34, 64; newest checkpoint v1.7 predates events 94–98).
- **Writes:** audit row only.

#### Tool 2 — `agios_get_state`

- **Permission:** `continuity.retrieve`.
- **Arguments:** `{ "workstream_id": "<id>" | null }`.
- **Returns:** the same `chain_head`, `counts`, `checkpoint_head`, and `hash_chain_state` as `agios_bootstrap`, without the task/source lists. This is the cheap "what has changed since I last looked" call; a client polls this, not the full bootstrap.
- **Writes:** audit row only.

#### Tool 3 — `agios_discover_tasks` (op 2)

- Identical to base design §3.2, with the `ready_only` computation done live from `tasks` rows (the gateway never trusts a caller's claim that a task is ready). `blocked_by` is returned as in the base design.
- **Vocabulary note (base design Q3):** the `status`/`priority`/`execution_lane` vocabularies are whatever the live task rows use. The Edge implementation must read the live distinct values at build time (staging gate G4) and accept exactly those. Unknown filter values return an empty list, not an error.

#### Tool 4 — `agios_get_sources` (op 3)

- Identical to base design §3.3. The gateway returns the **stored** `sha256` and `byte_size` only; it does not fetch the object at `storage_uri` and does not verify content in v1. `linked_artifacts` and `citing_events` are capped at 20 each.
- Scope resolution follows base design assumption A3 (via the requesting agent's `workstream_id` and citation links), because `source_registry` has no `workstream_id` column.

#### Tool 5 — `agios_register_findings` (op 4)

- Identical to base design §3.4. All four writes (event INSERT, optional artifact INSERT with `status = proposed`, optional proposal INSERT, audit row) are **one transaction**; any failure rolls all of them back.
- The `finding.registered` event, the artifact row, and the proposal (if any) carry the gateway-set `provenance` and the acting `agent_id`. The artifact is never created `active` — activation is an owner act.
- **Integrity gate:** this write calls the Edge equivalent of `_require_chain_ok` (§4.1). While the live chain does not verify, the tool refuses with `503 / integrity_failed` — which, until the hash-chain policy is approved, means **this tool refuses every write**.

#### Tool 6 — `agios_propose_update` (op 5)

- Identical to base design §3.5. `proposed_change` may touch only `status`, `evidence`, `metadata`, `acceptance_criteria`. Attempts to touch `task_id`, `workstream_id`, `parent_task_id`, `depends_on`, `title`, `objective`, `created_at` are rejected. Duplicate open proposals (canonical-JSON equality) are rejected as `duplicate_proposal`.

#### Tool 7 — `agios_update_task` (op 6)

- Identical to base design §3.6, including **separation of duties** (the applying agent must not be the proposal's author; owner exempt, exemption recorded in the audit row) and the `409 / task_changed_since_proposal` refusal that marks the proposal `superseded` instead of silently applying a stale change.
- This is the only tool that UPDATEs a row in `agios.*` (the single `tasks` row, only the proposed fields plus `updated_at`). No other tool UPDATEs or DELETEs anything in `agios.*`.

#### Tool 8 — `agios_append_event` (op 7)

- Identical to base design §3.7, including the exact `continuity_events` row shape and the controlled event-type vocabulary. Caller-supplied `sequence_no` / `previous_event_hash` / `event_hash` / `recorded_at` are rejected. `sequence_no` and `previous_event_hash` are computed at insert time from the live head inside the transaction, under the advisory lock (§1.2).
- **The `gateway.note` type** is the generic event type for operator notes that fit no other type.

#### Tool 9 — `agios_create_checkpoint` (op 8)

- Identical to base design §3.8, **with one amendment forced by the Dec 8 re-review**: the checkpoint supersede graph is a DAG with a fork (two roots, v1.1 `supersedes` NULL; v1.0/v1.1 share a name; all 24 state `"active"`), not the linear chain the base design assumes. The Edge implementation's op-8 validation must therefore be **branch-aware**: `supersedes_checkpoint_id`, if given, must exist, and the caller must name the head explicitly — the gateway does not guess which fork is canonical. The recommended canonical head is the newest, v1.7 (reconciliation §3, item 6), but that choice is **Roger's decision before any new checkpoint is created**, not a default in code. Until that decision, `agios_create_checkpoint` should refuse a checkpoint whose `supersedes_checkpoint_id` is absent, with an error naming the fork and asking for an explicit head.
- `integrity_hash` is computed by the gateway at insert time under the construction recorded at build time (base design Q5 — the production checkpoint-hash construction is unconfirmed; see §4.1). Checkpoints are insert-only.

#### Tool 10 — `agios_verify_integrity` (op 9)

- Identical to base design §3.9 and §4.3. On success it writes a `gateway.integrity_verified` event; on failure a `gateway.integrity_failed` event (only if the failure is in a part of the chain that does not prevent appending — if the event chain itself is broken, the failure is recorded in `gateway_audit_log` only). Verification never mutates the data it checks.
- **Partial verification labelling (base design §4.3 step 3):** while the hash construction is unconfirmed, hash recomputation is skipped and reported as such, and verification is labelled *partial* — linkage + sequence only. A partial verification never reports `"valid": true` without the qualifier.
- **Restart rule (reconciliation §3, item 5):** once the "genesis at 99" policy is approved, the verifier gains the restart rule — a row whose `previous_event_hash` is `"GENESIS-99"` restarts verification there; rows 1–98 are reported as one summary item, `historical_unverified`, instead of per-row false failures. Until the policy is approved, the verifier reports the live chain as it is: gaps at 20, 34, 64 and NULL hashes, i.e. **not valid**, with the first failure and the total failure count.

#### Tool 11 — `agios_handoff` (op 10)

- Identical to base design §3.10 and §5. One MCP tool with an `action` argument: `{ "action": "create" | "accept" | "complete", … }`. The `context_bundle` shape (§5.2) is unchanged, including the 64 KiB cap and the rejection of secret-like field names (`*key*`, `*token*`, `*secret*`, `*password*`, case-insensitive substring match on keys).
- Each transition writes one `continuity_events` row (`handoff.created` / `handoff.accepted` / `handoff.completed`) plus the `amacg.handoffs` row transition plus the audit row, in one transaction.
- Expiry is handled by a gateway-internal sweep, not an agent operation. On Edge, the sweep is a **second, separate Edge Function** (e.g. `amacg-sweep`) invoked on a Supabase cron schedule — or, in v1, no sweep at all and expiry is evaluated lazily on first sight of the handoff (the base design's §3.10 already allows the lazy transition). The lazy rule is the v1 choice: no second function, no cron, no extra approval surface. A scheduled sweep is a later amendment if handoff volume ever justifies it.

### 3.3 What MCP does not add

- **No MCP Resources.** The gateway exposes tools only. Continuity data is not published as MCP resources (no `continuity://events/...` URIs), because resources would be a second read surface outside the permission model — every read must go through a tool with a permission check. If a future client needs resources, that is a design amendment.
- **No MCP Prompts.** No prompt templates are served. The gateway is a data broker, not a prompt library.
- **No sampling, no elicitation.** The server never asks the client model for a completion and never asks the user for input mid-call. A tool call either succeeds, fails with a named error, or is denied — synchronously.
- **No notifications pushed to the client.** The server does not push `notifications/` messages. A client that wants fresh state calls `agios_get_state`.

---

## 4. Integrity, idempotency, and audit on Edge

### 4.1 Hash-chain position (unchanged — and still the hard precondition)

Nothing in the Edge shape changes the hash-chain facts established by the reconciliation:

- **No stored hashes to reproduce.** `event_hash` / `previous_event_hash` are NULL in every event examined; `integrity_hash` NULL in all 24 checkpoints; `content_hash` NULL in 35/40 artifacts. The base design's §4.1 gating step ("recompute ≥3 consecutive production hashes") is **unresolvable as stated — there is nothing to recompute against.**
- **Do not backfill. Do not claim historical hash-chain integrity.** Event 97's `integrity_warning` says so, and the reconciliation's §3 proposal ("genesis at 99") is the candidate resolution: a chain-start event at seq 99, after Roger's explicit approval, whose payload states the construction, the unhashed history, the three gaps, and the approval reference; `previous_event_hash = "GENESIS-99"` as an explicit restart marker.
- **Consequence for the Edge service:** until that policy is approved and the chain-start event exists, `_require_chain_ok` refuses every write — on Edge exactly as on the local service. The Edge service, if deployed before the policy decision, is **read-only by construction**: tools 5–9 and 11 refuse writes with `503 / integrity_failed`, tools 1–4 and 10's read-equivalent behaviour continue to work. That is the design working as intended, not a bug.
- **Hash construction (candidate, unchanged):** `event_hash = SHA-256(canonical_json(content + previous_event_hash))`, canonical JSON = sorted keys, `,`/`:` separators, UTF-8 — the `handoff-core` convention, already implemented in the local `amacg.canonical` module. It is a candidate, not a proven production construction, because no production hash exists to check it against. The Edge implementation must implement the same canonicalisation in TypeScript (byte-identical output for the same input — verified by a cross-implementation test vector at build time, §5.2) and must record the construction as a named constant with a regression test, once approved.

### 4.2 Idempotency and optimistic concurrency on Edge

Event 97's controls require "idempotency keys and optimistic concurrency". The base design implements idempotency keys and *single-writer serialisation* (pessimistic locking), noting honestly that the named mechanism (optimistic concurrency) is not implemented as named. The Edge shape keeps that honest position and implements both mechanisms explicitly:

- **Idempotency keys (unchanged semantics):** every write tool accepts `arguments.idempotency_key` (UUID). The key, agent, tool, and result are stored in `amacg.idempotency_keys` (base design §3). Replaying a key returns the original result with `"replayed": true` and writes nothing twice. On Edge the idempotency lookup and the operation INSERT happen in the **same transaction**, which is what makes the replay guarantee hold under concurrent invocations (the local service could rely on its in-process lock; Edge cannot).
- **Optimistic concurrency (now implemented as named):** every write tool that targets an existing row accepts an optional `arguments.expected_updated_at` (for task updates) or, for appends, relies on the advisory-lock serialisation. For op 6 specifically, the base design's existing rule already *is* an optimistic-concurrency check in substance: the apply is refused with `409 / task_changed_since_proposal` if the task row's `updated_at` is newer than the proposal's `created_at` and any proposed field differs. The Edge implementation exposes this as an explicit `expected_updated_at` argument: if the caller supplies it and the row's `updated_at` differs, the apply is refused with `409`. If the caller does not supply it, the base-design rule still applies. Either way, no lost update.
- **Single-writer serialisation for appends:** the advisory lock (`pg_advisory_xact_lock` on a fixed gateway key, or `SELECT … FOR UPDATE` on a gateway lock row) is taken inside the transaction before the head read (§4.2 of the base design, step 1). Concurrent appends serialise; there is exactly one chain head at any instant. The lock is transaction-scoped so a crashed invocation releases it automatically.

### 4.3 Audit atomicity on Edge (closes reconciliation handoff blocker 5)

The Python service writes the audit row in a **separate transaction** from the operation — a crash between the two could leave an operation unaudited. The Edge implementation must not repeat this:

- **Rule:** the `amacg.gateway_audit_log` INSERT for a request is part of the **same database transaction** as the operation's writes, whenever the operation writes anything. For read-only tools, the audit INSERT is its own single-statement transaction (it is the only write). A transaction that rolls back rolls back its audit row too — and a *failed* operation (validation failure, denial, integrity refusal) still gets its audit row, because the audit INSERT for a failed attempt is itself a committed single statement recording the denial.
- **The audit hash chain** (`previous_audit_hash` / `audit_hash`, base design §1.4) needs the previous audit row's hash. Under concurrent invocations, two transactions reading the same "previous hash" would fork the audit chain. The Edge design handles this the same way as the event chain: the audit INSERT happens under the same advisory lock as the operation for write tools, and under a short advisory lock for read tools — or, alternatively, the audit chain's `seq` is assigned by a Postgres sequence and the hash linkage is computed from the *committed* predecessor at read/verify time rather than at insert time. The exact mechanism is an implementation decision recorded at build time; the invariant is: **the audit log is append-only, hash-linked, and every request — allowed or denied — produces exactly one audit row.** The local service's audit tests (§6.3 item 10 of the base design) are ported and must pass against the Edge implementation's audit behaviour, including a concurrency test (two simultaneous calls produce two audit rows with distinct, correctly linked hashes).

---

## 5. Validation plan

### 5.1 Client-compatibility validation — against the exact Muse client

This is the validation event 97 explicitly requires ("after authentication and client compatibility validation"), and it is **the least-known part of this design**. The reconciliation states it plainly: "the Muse client's compatibility with a remote MCP server has not been validated (research verdict: the exact Muse client capabilities still need validation against the real client — task metadata says the same)."

**What "the exact Muse client" means here:** the Meta Muse client that Roger actually uses — the client that would connect to this gateway in production. Not "an MCP client in general", not the TypeScript SDK's test client, not Claude Desktop, not any other vendor's client. The validation must be run with the real client, in Roger's hands or in a session he controls, because only that client has the exact transport, auth, and tool-calling behaviour that matters.

**Validation procedure (to be executed, in order, before any production deployment is proposed):**

1. **V1 — Local MCP stub, no Supabase.** Stand up the MCP framing (the pinned spec revision, §1.4) against a stub that answers `tools/list` and one read-only tool (`agios_get_state`) from canned data — no database, no secrets. Connect the exact Muse client to it. Record: does the client connect at all? Which transport does it use (Streamable HTTP? stdio only?)? Does it send the required `Accept` header? Does it complete the lifecycle (`initialize` / `notifications/initialized` or the pinned revision's equivalent)? Does it list tools? Does it call a tool and render the result? **Pass criterion:** the client lists all 11 tools and successfully calls `agios_get_state` against the stub, and the result renders correctly.
2. **V2 — Auth behaviour.** Same stub, now requiring the `Authorization: Bearer` header. Record: can the client be configured to send a bearer token to a remote MCP server? Where is the token configured (per-server config? environment? UI?)? Is the token sent on every POST? What does the client do on a `401` — does it surface the error, retry, or fail silently? **Pass criterion:** the client sends the configured key on every request and surfaces a `401` as a visible error, not a silent hang.
3. **V3 — Error surfacing.** Stub returns each of the base design's error codes in turn (`no_permission` 403, `validation_failed` 400, `integrity_failed` 503, `rate_limited` 429). Record: does the client show the error text to the user/agent, or swallow it? Does a `503` cause a retry storm (which would hammer the rate limiter)? **Pass criterion:** errors are visible and a `503` does not trigger automatic retries.
4. **V4 — Full tool surface, local.** Stub implements all 11 tools against the local SQLite mirror (the same mirror the Python service uses). The client performs a scripted sequence: bootstrap → discover tasks → get sources → register a finding → propose an update → verify integrity → create a handoff. Record every divergence from the expected request/response shapes. **Pass criterion:** the full sequence completes with no framing errors and every response's `audit_id` traces to an audit row.
5. **V5 — Edge deployment, staging project (only after §6 approvals).** The same sequence against the deployed Edge Function on the real project, read-only first (tools 1–4, 10), then — only after the hash-chain policy is approved — one write. **Pass criterion:** identical behaviour to V4, plus the Supabase Dashboard shows the expected invocation logs and no secret material in them.

**What still needs validation (open, recorded honestly):**

- Whether the exact Muse client supports **remote (Streamable HTTP) MCP servers at all**, or only local stdio servers. If it supports only stdio, the Edge shape is not reachable from that client and the fallback is the local service (or a local stdio adapter that speaks MCP on stdin/stdout to the same core — a different adapter, §7).
- Whether it supports **bearer-token auth** to a remote MCP server, or **requires OAuth 2.1**. If it requires OAuth, §2.1's "no OAuth in v1" decision must be revisited as a design amendment (§2.1).
- Which **MCP spec revision** the client speaks (§1.4). A revision mismatch is a compatibility failure, not a configuration tweak.
- Whether the client handles **single-JSON-object responses** (no SSE) for `tools/call` (§1.3), or requires an SSE stream.
- Whether the client imposes its own **tool-count, argument-size, or timeout limits** that the 11-tool surface or the 64 KiB caps would violate.
- How the client behaves on **long-running or failing calls** (retry? timeout? silent drop?).

**None of these questions is answered in this document, because none of them can be answered without the real client.** Any claim that the Muse client supports a particular transport or auth method, made before V1–V5 run, would be an assumption presented as a fact. This document does not make it.

### 5.2 Implementation verification (what the builder must prove)

Before the Edge service is proposed for deployment (staging gate, §6.3 of the base design, items G1–G10 as amended in §6.2 below):

- **Ported test suite:** the base design's §6.3 suites (auth, permissions, validation, append-only, idempotency, integrity, checkpoints, handoffs, proposals, audit, mirror-fidelity) are ported to the TypeScript implementation and pass with no network and no production credentials, against a local Postgres (or a local Supabase stack) seeded from the same §6.2 values.
- **Cross-implementation test vectors:** the canonical-JSON hash construction (§4.1) is verified byte-identical between the Python `amacg.canonical` module and the TypeScript implementation for a fixed set of inputs, including the `GENESIS-99` restart marker case once the policy is approved.
- **Concurrency test:** simultaneous appends from two agents produce consecutive `sequence_no` values with correct linkage and no lost update; simultaneous calls produce a correctly linked audit log (§4.3).
- **No-secret grep:** the Edge source (and any `.env` example) contains no credential value; `supabase/functions/.env*` is git-ignored; the `service_role` key appears nowhere in the repo (it is injected, not stored).
- **Client-compatibility evidence:** the V1–V4 results (§5.1) are recorded in a validation log file (proposed: `amacg/docs/MCP_CLIENT_VALIDATION_2026-12-08.md`, created when validation runs), with the exact client version, the pinned spec revision, and every divergence found.

---

## 6. What requires Roger's specific approval before any deployment

Event 97's approval boundary is explicit: the record authorizes **recording the requirement and creating the task only** — it does **not** authorize schema changes, auth/RLS changes, secrets, production deployment, or unrestricted writes. The base design's staging gate G9 already requires Roger's approval "in the owner's words" for four items. This section restates and extends that list for the Edge shape, because the Edge shape adds approval surfaces the local service does not have. **Each item below is a separate approval. None is implied by any other. None is implied by this design document.**

### 6.1 Approval checklist (Edge-specific)

| # | Approval item | What it authorises | What it does NOT authorise |
|---|---|---|---|
| A1 | **Deploy an Edge Function to AGIOS-CONTINUITY-CORE** (`supabase functions deploy amacg-mcp`) | Creating the named function on the named project, reachable at the public function URL. | Any other function; any change to the function's code after deployment without a new approval; any production write by the function. |
| A2 | **The gateway holding the `service_role` key** (via the injected `SUPABASE_SERVICE_ROLE_KEY`) | The deployed function reading the injected key and using it to query `agios.*` and `amacg.*` through the gateway's permission model. | Any agent seeing the key; any other service holding the key; any use of the key outside the gateway function. |
| A3 | **Create the `amacg` schema and its tables in production** (production DDL) | Creating a new `amacg` schema with `agents`, `agent_permissions`, `gateway_audit_log`, `proposals`, `handoffs`, `idempotency_keys`, plus the Edge rate-limit table (§2.4). Includes the RLS posture on those new tables (deny-all by default, function-only access — the exact policies are in the reviewed DDL proposal). | Any change to `agios.*` — no table, column, policy, trigger, or migration in `agios.*` is touched. No change to the existing deny-all RLS on `agios.*`. |
| A4 | **Set any custom Edge Function secret** | Setting a named secret (name and purpose stated in the approval request) via Dashboard or `supabase secrets set`. | Setting a secret whose name/purpose was not stated; storing any secret in the repo, in a chat log, or in a file. Note: the `service_role` key itself needs no custom secret (it is injected, §2.2) — A4 is expected to be empty at launch and is listed so that it is not skipped if a custom secret later becomes necessary. |
| A5 | **Initial agent set and their grants** | Registering the named agents (starting with `meta-muse`) and granting the named (operation, scope) permissions, with expiries where the design recommends them. | Any agent not named; any `*` scope grant without the recorded justification; any permission change after launch without a new approval or an owner CLI action. |
| A6 | **First production write** | The first write the gateway makes to the live project (expected: the chain-start event at seq 99, or the first read-only verification event — whichever the owner approves first). | Any write before the hash-chain policy (§4.1) is approved; any backfill; any write not covered by an approved operation. |
| A7 | **Hash-chain policy approval** ("genesis at 99") | The construction, the `"GENESIS-99"` restart marker, the verifier restart rule, and the choice of v1.7 as the canonical checkpoint head (see §3.2, tool 9). | Backfilling hashes for events 1–98; claiming historical hash-chain integrity; any hashed production write before this approval. |
| A8 | **A backup existing before any production write** | The owner confirming a backup of AGIOS-CONTINUITY-CORE exists (the project has **no backups configured** as of the Dec 8 re-review). This is a statement of fact the owner must be given in writing (base design G8), and the write gate stays closed until it is addressed. | — |
| A9 | **Client-compatibility validation results accepted** | Roger accepting the V1–V5 results (§5.1) as sufficient evidence that the exact Muse client works with the Edge service. | Deployment on the strength of any other client's results. |

Each approval, when given, is recorded as a `continuity_events` row (event type `gateway.note` or a dedicated approval type added by amendment), naming the item (A1–A9), the owner's words, and the date. The gateway's first production act is a read-only verification (tool 10, `agios_verify_integrity`), not a write — and even that read requires A1 + A2 + A3 + A5 (the function must exist, hold the key, have its tables, and have a registered agent to act).

### 6.2 Staging gate for the Edge shape (amends base design §6.4)

The base design's G1–G10 apply, with these Edge-specific amendments:

- **G1 (tests pass)** — the *ported* TypeScript suite (§5.2) passes, plus the cross-implementation vectors and the concurrency test.
- **G2 (hash construction confirmed)** — unchanged in substance, but now unresolvable by recomputation (no stored hashes exist); it is satisfied by approval A7 (the "genesis at 99" policy), not by a recomputation script. Record the policy approval, not a hash match.
- **G3 (event 97 / task retrieved)** — satisfied (reconciliation §0: retrieved in full Dec 8, 11:45 EST).
- **G4 (status vocabulary read)** — unchanged; the Edge implementation must read the live distinct values before its validation accepts them.
- **G5 (no secrets in the repo)** — unchanged, extended to the Edge source and `.env` handling (§5.2).
- **G6 (scope check)** — unchanged: this document contains no "Interphase" reframing and no SIDED/SIDID merge.
- **G7 (production DDL reviewed)** — the exact SQL for the `amacg` schema (A3) *plus* the rate-limit table (§2.4) is written, reviewed line-by-line, and stored as a proposal file — not applied. It creates nothing in `agios.*`.
- **G8 (backup position stated)** — unchanged; now approval A8.
- **G9 (owner approval obtained)** — now the nine items A1–A9 above, each recorded as a continuity event.
- **G10 (rollback plan written)** — unchanged in substance, extended for Edge: how the function is stopped (suspend agents → disable/undeploy the function → leave the `amacg` schema inert without touching `agios.*`), and how the public URL is withdrawn. **Note:** the rollback plan itself is still unwritten (reconciliation criterion 7: "the one handoff element still open"). It must be written before deployment is proposed. Undeploying an Edge Function does not delete history — `agios.*` is never touched by a rollback.
- **G11 (new — client validation)** — V1–V4 of §5.1 have run against the exact Muse client and the results are recorded, with the pinned spec revision (§1.4) stated.
- **G12 (new — Edge local test)** — the function runs locally (`supabase functions serve`) against the local mirror/seed and passes the ported suite; no production key is present in any local config.

Only after G1–G12 are all checked may a production deployment be proposed to Roger. Deployment itself is then a separate, owner-approved act (A1), executed as: create `amacg` schema (A3) → register agents (A5) → deploy function (A1) → run `agios_verify_integrity` (read-only) → first write only after verification passes *and* A6 + A7 are given.

---

## 7. How this design differs from the staged local Python service (v0.1 dev path)

The staged local service (base design + `amacg/` code, 216/216 tests passing — verified Dec 8 by independent checkers; 145/145 was the reconciler's earlier baseline) is the **v0.1 dev path**. This Edge design is the **preferred production shape**. They share the operation contracts, permission model, integrity rules, and audit rules (§0). They differ as follows:

| Aspect | Local Python service (v0.1, built) | MCP on Edge Functions (this design, proposed) |
|---|---|---|
| Runtime | Python 3, stdlib only, on the owner's machine | Deno/TypeScript on Supabase Edge Functions |
| Reachability | Loopback or Tailscale interface only; never `0.0.0.0` on an untrusted network | Public HTTPS URL at the project's function endpoint |
| Wire protocol | Bespoke JSON-over-HTTP envelope (`operation` / `params`) | MCP over Streamable HTTP (JSON-RPC 2.0, `tools/list` / `tools/call`) |
| Tool surface | 10 operations via `dispatch()` | 11 MCP tools (the same 10 operations, plus `agios_bootstrap` split out as its own tool to close the criterion-3 gap, §3.2) |
| Agent auth | API key (`Authorization: Bearer`), scrypt hash in SQLite mirror | Same API-key scheme, verified against Postgres `amacg.agents` (§2.1); no Supabase Auth in either |
| Credential storage | Local env / secrets file on the owner's machine | Supabase-injected `SUPABASE_SERVICE_ROLE_KEY` in the function environment (§2.2) |
| Storage backend | SQLite mirror in dev; `SupabaseBackend` proposed but not built | Postgres directly (Supabase JS client or direct Postgres) — no SQLite mirror in production |
| Write serialisation | In-process single-writer lock | Postgres advisory lock / `SELECT … FOR UPDATE` (§4.2) |
| Rate limiting | In-memory, per agent, 60/min burst 10 | Postgres-backed token bucket, same limits (§2.4) |
| Audit atomicity | Separate transaction from the operation (reconciliation blocker 5 — **open**) | Same transaction as the operation (§4.3 — **closed by design in the Edge implementation**) |
| Per-workstream scope | Registry stores (agent, operation) only — no scope column (reconciliation blocker 4 — **open**) | Scope column required from the start (§2.3 — **closed by design in the Edge implementation**) |
| Bootstrap / get_state | Op 1 reads events + checkpoints only (reconciliation criterion-3 gap — **open**) | `agios_bootstrap` returns workstreams, chain head, counts, checkpoint head, task/source lists (§3.2 — **closed by design**) |
| Hash-chain policy | Unresolved; `_require_chain_ok` refuses all live writes | Same unresolved position; Edge service is read-only until A7 is approved (§4.1) |
| Client compatibility | Not validated — an HTTP adapter now exists in staged form (localhost-only, 40 tests), but compatibility against the exact Muse client is still unvalidated (reconciliation §1, criterion 2, recorded before the adapter existed) | Validation procedure defined (§5.1, V1–V5); still **not validated** — validation is future work, not a claim in this document |
| Test state | 216/216 passing (verified Dec 8 by independent checkers) — 145/145 baseline (six test files, re-verified by the reconciler, 0.537 s) + 40 HTTP-adapter tests + 31 scope-enforcement tests | No tests exist; ported suite + cross-implementation vectors + concurrency test are required before deployment (§5.2) |
| Deployment state | Nothing deployed; staged local service only — dispatch layer plus an HTTP adapter in staged form (localhost-only, 40 tests), not deployed | Nothing deployed; this document only |

**Sequencing (unchanged from the reconciliation's verdict):** the local service is the right v0.1 and the correct dev order — it satisfies all 10 operations and the full security model with **zero production changes**. The Edge shape is the preferred production shape, not a replacement for the dev path. The correct sequence is: finish the local service (HTTP adapter, scope-column fix, atomic audit — reconciliation §4 items (a)), validate the Muse client against an MCP endpoint (V1–V4), obtain Roger's specific approvals (A1–A9), then implement the MCP transport adapter and deploy to Edge Functions, then re-run the staging gate against the deployed service. Presenting the local service as the finished production gateway would be wrong; presenting the Edge design as built would be equally wrong.

**What the Edge implementation reuses from the local service:** the operation contracts, the permission model, the validation rules, the event payload shape, the handoff format, the canonical-JSON construction, and the test *cases* (ported, not copied). **What it does not reuse:** the Python code itself (different runtime), the in-process lock, the in-memory rate limiter, and the SQLite mirror (dev only).

---

## 8. Open questions

Carried from the base design's §7 where still open, plus Edge-specific questions. Each names what blocks on it.

- **E-Q1 — Does the exact Muse client support remote (Streamable HTTP) MCP servers?** (Blocks: the entire Edge shape. If the answer is no, the Edge shape is unreachable from that client and the fallback is the local service or a local stdio adapter. Resolution: validation V1, §5.1.)
- **E-Q2 — Does the exact Muse client support bearer-token auth to a remote MCP server, or does it require OAuth 2.1?** (Blocks: §2.1. If OAuth is required, the "no OAuth in v1" decision is revisited as a design amendment with its own approval. Resolution: validation V2.)
- **E-Q3 — Which MCP spec revision does the exact Muse client speak?** (Blocks: §1.4 pinning. Resolution: validation V1 + reading the current official spec at implementation start.)
- **E-Q4 — Does the client require an SSE stream for `tools/call`, or accept a single JSON object?** (Blocks: §1.3. Resolution: validation V1/V4.)
- **E-Q5 — What are the client's own tool-count, argument-size, and timeout limits?** (Blocks: §3.1 tool surface and §3.2 size caps. Resolution: validation V4.)
- **E-Q6 — What is the production event-hash construction?** (Base design Q2 — now answered as: there is no stored hash to reproduce; the resolution is policy approval A7, "genesis at 99", not recomputation. Blocks: every production write.)
- **E-Q7 — What is the production checkpoint `integrity_hash` construction?** (Base design Q5. Same position as E-Q6: no stored checkpoint hash exists to check against; new checkpoints get computed hashes per the approved construction from the first checkpoint created after A7.)
- **E-Q8 — Which checkpoint head is canonical?** (The supersede fork: two roots, v1.1 `supersedes` NULL, v1.0/v1.1 share a name. Recommended: newest, v1.7 — but that is Roger's decision before any new checkpoint is created. Blocks: tool 9 with an explicit `supersedes_checkpoint_id`.)
- **E-Q9 — What are the real status/priority/lane vocabularies?** (Base design Q3 / staging gate G4. Blocks: Edge validation accepting exactly the live values.)
- **E-Q10 — Who reviews proposals, and how fast?** (Base design Q8. If the owner is the only reviewer, proposal throughput is bounded by his availability; delegation needs a design amendment.)
- **E-Q11 — Should the gateway verify `source_registry.sha256` / `artifact_registry.content_hash` against actual content?** (Base design Q9. v1 format-checks only; content verification needs read access to whatever `storage_uri` points at.)
- **E-Q12 — What happens to the second Supabase account's project (`jsmsnrhumbpiqfklnvih`)?** (Base design Q10. Not in the reviewed account; out of scope here. If continuity data lives there, a second gateway instance or backend would be needed.)
- **E-Q13 — Edge Function limits on the Free plan?** (Invocation limits, concurrency, execution time, and log retention for this project are deployment-time checks, not design assumptions. This document asserts no quota number. Blocks: nothing in design; checked at G12 / deployment.)
- **E-Q14 — How is the TypeScript `scrypt` verification done in Deno, and does it verify against the stored `scrypt$…` format?** (Blocks: §2.1 implementation. Resolution at build time: use a WebCrypto-compatible KDF or a vetted Deno library, and prove it against the stored format with a test vector — or amend the format with a migration.)
- **E-Q15 — Audit-chain linkage under concurrency: advisory lock or sequence-assigned hash linkage?** (Blocks: §4.3 implementation. Resolution at build time; invariant is one audit row per request, append-only, hash-linked.)
- **E-Q16 — Where do the two new P0 tasks and events 94–98 leave the bootstrap contract?** (The live project has moved since the base design's Dec 7 snapshot: 2 P0 tasks on self-orienting bootstrap and asset activation, events 94/95 owner operating requirements, event 98 operating directive v2.0 still DRAFT. `agios_bootstrap` returns the live state as it is; it does not implement the P0s. Whether the P0s change what bootstrap must return is a question for the owner, not an assumption in this design.)

### Assumptions (labelled, falsifiable)

- **E-A1 — The `service_role` key is obtainable by the gateway via injection.** If Supabase ever stops injecting it, or the owner cannot accept the injected-key model, the gateway cannot work against this project as designed, and the alternative (a custom secret holding the key, or a new RLS policy + dedicated role) is itself a production change requiring approval and a design amendment. (Base design A1, restated for Edge.)
- **E-A2 — The 6-table `agios` schema is as recorded Dec 7/8.** If a later read shows different columns, the operation contracts must be amended before implementation. (Base design A2.)
- **E-A3 — One Edge Function is the right granularity.** If the function's size, cold-start behaviour, or the platform's per-function limits make one function impractical, the split (e.g. read tools vs write tools as separate functions) is an implementation decision recorded at build time — it does not change the tool surface or the permission model.
- **E-A4 — The MCP specification's Streamable HTTP transport remains the standard remote transport at implementation time.** If the spec moves again between this design and implementation, the implementer re-pins (§1.4) and re-validates (§5.1); the design does not chase the spec.
- **E-A5 — "Interphase" stays separate.** Per the Dec 8 scope clarification, the SIDED/SIDID "Interphase" concept is a separate corpus concept and is not part of this gateway. This design mentions it only here and in the header scope note, and builds nothing on it. (Base design A7.)

---

## 9. Sources consulted

Public sources only. No production system was accessed for this design; project facts come from the Dec 7 review and Dec 8 re-review as recorded in the base design (§0/§0.3) and the reconciliation report.

1. **Base design** — `amacg/docs/DESIGN_2026-12-08.md`, sections 1, 2, 3, 7 (operation contracts, permission model, integrity rules, open questions). Local file.
2. **Reconciliation** — `~/workspace/goals/agios-v1-core-build/hidden_files/AMACG_RECONCILIATION_2026-12-08.md`, criterion 2 section, criterion 3 section, §3 (hash-chain policy proposal), §4 (architecture gap). Local file.
3. **Event 97 and task `e78eb9cb`** — as retrieved in full and quoted in the reconciliation §0 (11 proposed capabilities, approval boundary "recording the requirement and creating the task only", proposed architecture "preferably a narrowly scoped MCP service on Supabase Edge Functions after authentication and client compatibility validation").
4. **Supabase Docs, "Environment variables"** — Edge Functions secrets, injected keys (`SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` / `SUPABASE_SECRET_KEYS`), `supabase secrets set`, Dashboard Owner/Administrator requirement. https://supabase.com/docs/guides/functions/secrets (accessed Dec 8, 2026).
5. **MCP specification, Transports, protocol revision 2025-03-26** — Streamable HTTP as the standard remote transport; single MCP endpoint; POST per message; `Accept: application/json, text/event-stream`; `Mcp-Session-Id`; Origin-header validation requirement; HTTP+SSE deprecated. https://modelcontextprotocol.info/specification/2025-03-26/basic/transports/ (accessed Dec 8, 2026).
6. **Secondary sources on the 2026-07-28 MCP revision** (used only to flag the revision-drift risk in §1.4, not as the pinned spec): https://software-design.avetavos.com/mcp/en/transports/streamable-http/ and https://agentcat.com/guides/building-streamablehttp-mcp-server/ (accessed Dec 8, 2026). These claim the 2026-07-28 revision removed the handshake/sessions and added `server/discover` and header mirroring. **Not verified against the official specification in this design; the implementer must verify at build time (§1.4).**

No MCP endpoint for this gateway exists anywhere, and no source above claims one does. No Supabase Edge Function for this gateway exists. No API or MCP endpoint is claimed to exist without a cited public source.

---

*End of design. Status: design only. Nothing is deployed. Next steps, in order: (1) finish the local service's open items (HTTP adapter, scope-column fix, atomic audit) as the v0.1 dev path; (2) run client-compatibility validation V1–V4 against the exact Muse client with a local MCP stub; (3) write the rollback plan (still open from criterion 7); (4) seek Roger's specific approvals A1–A9, each in his own words and each recorded as a continuity event; (5) only then implement the Edge port and propose deployment under staging gate G1–G12.*
