# ALAR Persistent Control Plane — Data Model & Invariants v0.2

**Status:** Implemented prototype; draft review only.  
**Authority boundary:** The database records decisions and durable state. It is not itself an authenticator, OS sandbox, process supervisor, cryptographic signing service, or production continuity gateway.

## 1. Component boundary

The local ALAR runtime control plane owns:
- principal role records (owner, approver, operator, worker, reviewer);
- immutable worker and environment manifests;
- a local execution queue and dependency edges; optional canonical_task_ref binds a local task to the existing AGIOS task ID without creating a second canonical task authority;
- bounded worker leases;
- exact-plan, exact-target, exact-environment, exact-policy approval records;
- a transactional outbox for downstream projections;
- a hash-linked event ledger.

It does **not** execute a task, launch a model, spawn a process, open a network connection, provision an environment, or publish an outbox record. Those are future adapters and must enforce policy outside the model process.

## 2. Persistence entities

| Table | Purpose | Important invariants |
|---|---|---|
| schema_migrations | Local schema version | Versioned, additive migrations only |
| principals | Human/service/worker principal roles | Explicit first-owner bootstrap; role-gated actions; revocation retained |
| workers | Worker identity + immutable manifest | Changed manifest requires a new worker ID; no worker approval/policy/audit authority |
| environments | Environment identity + immutable manifest | Sandbox attestation required; no privileged environment; deny/restricted egress only |
| tasks | Local execution queue and canonical plan snapshot | Local task ID; optional unique canonical_task_ref; idempotency key binds exact request hash; local runtime status is not the Supabase task status |
| task_dependencies | Task DAG edges | Both endpoints must exist; self-edge prohibited; append-only in this prototype |
| worker_leases | Bounded execution reservation | Active lease bound to registered worker/task/environment and declared capabilities |
| approvals | One-time exact-plan authorization | Separate approver; actor, operation, target, plan, policy, environment, expiry and nonce bound |
| outbox | Durable downstream event intent | Transactional creation with state change; delivery remains adapter responsibility |
| control_events | Audit/event chain | Same transaction as state mutation; update/delete triggers; SHA-256 hash linkage |

## 3. Task lifecycle

The task table is a local runtime queue/cache. AGIOS-CONTINUITY-CORE remains the canonical task authority. When a local task corresponds to an existing AGIOS task, store its ID in canonical_task_ref; do not create a duplicate Supabase/Asana/Notion task. This release has no AMACG adapter and cannot read or write canonical task state.

Allowed transitions:

`queued → planned → (ready | awaiting_approval | blocked | cancelled)`

`awaiting_approval → (ready | blocked | cancelled)`

`ready → leased → (running | ready | failed | cancelled)`

`running → (succeeded | failed | blocked | cancelled)`

`blocked/failed → planned → ...`

Terminal states are `succeeded` and `cancelled`. Invalid transitions fail closed. The current prototype records dependency edges but does not yet automatically schedule a DAG; readiness evaluation is a future workflow-engine concern.

## 4. Idempotency and concurrency

- A caller-supplied idempotency key is bound to a canonical JSON request hash. Reusing the key for different content raises a conflict.
- SQLite `BEGIN IMMEDIATE` serializes control-plane writes. Task versions provide optimistic concurrency checks for status changes.
- Worker lease admission checks active lease count while holding the write transaction.
- Leases expire by timestamp and are marked expired when a subsequent lease admission performs cleanup. A background expiry sweeper is not included.
- Outbox entries are created in the same transaction as task creation/state transitions. External delivery is not included; consumers must be idempotent.

## 5. Approval protocol

1. Create a task with a canonical plan and plan hash.
2. Move the task to `planned` or `awaiting_approval`.
3. An active `owner` or `approver` distinct from the requesting actor issues an approval.
4. The approval binds the exact task plan hash, actor, operation, target, policy version, environment ID, rationale, issue time, expiry and unique nonce.
5. Before dispatch, the future executor must atomically consume the approval using the exact same values.
6. Any mismatch, expiry, revocation, prior consumption, or changed plan rejects dispatch.

The prototype's one-time consumption is atomic within SQLite. It is not cryptographically signed and does not establish the approver's real-world identity. Production requires external authenticated identity, role/attribute authorization, signed approval receipts, key custody, and independent verification.

## 6. Environment admission

The persistence boundary rejects:
- absent sandbox attestation;
- privileged environments;
- unrestricted network mode;
- restricted network without a host allowlist;
- mutable/unpinned container images;
- remote/cloud environments without a policy digest.

These checks validate declared metadata only. They do not prove that the host kernel, hypervisor, container runtime, firewall, DNS policy, or network proxy enforces the declaration. Production admission needs independent runtime attestation and enforcement evidence.

## 7. Worker admission

Worker manifests declare capabilities, allowed environment kinds, allowed data classifications, and resource limits. A worker cannot be granted approval, policy administration, identity administration, or audit administration capabilities. Worker registration is immutable by ID; changed manifests require new identities and re-review.

The lease registry does not start a process. A future supervisor must verify the lease, re-evaluate policy, validate environment attestation, apply OS-level limits, and record start/stop evidence.

## 8. Audit and transactional outbox

Each control-plane mutation writes a hash-linked event in the same database transaction. State mutation rolls back if its audit append fails. The outbox intent is also written in the same transaction for supported task events.

The hash chain detects ordinary record tampering and broken linkage. A privileged attacker who can replace the database, schema, triggers, or entire chain may rewrite it. Production requires signed checkpoints, independent witness, protected key custody, immutable external retention, restore drills, and CIPS-001/AMACG conformance. This prototype does not append to the existing continuity ledger.

## 9. Bootstrap and authentication

The first principal must be explicitly created with role `owner` and the bootstrap marker. This is a development-only bootstrap convention, not authentication. Production must provision the initial owner through an authenticated out-of-band administrative ceremony, then disable bootstrap. Never expose the SQLite database to untrusted local users or network clients.

## 10. Current limitations / next gates

- No HTTP/API server or authenticated session middleware.
- No external IAM/OIDC/SSO or workload identity.
- No signed approval receipts or key custody.
- No durable lease heartbeat/renewal/revocation endpoint.
- No supervisor, sandbox runtime, process execution, model provider, MCP broker, or network egress proxy.
- No automated dependency scheduler or DAG readiness evaluator.
- No outbox dispatcher, retry/backoff, dead-letter handling, or consumer receipt.
- No database encryption-at-rest or external immutable backup.
- No CIPS-001/AMACG read/write adapter or canonical task synchronization path.
- No production security assessment or compliance certification.

Do not treat this release as production-ready. The next phase is independent review and authenticated API design, then OS-enforced sandbox and worker supervisor work.
