# Apex Local Agent Runtime (ALAR) — v0.1

**Apex Strategies asset | 2026-12-10**

ALAR is a compliance-oriented local-agent runtime design and its first executable control-plane primitives. It is inspired by documented OpenAI Codex Local capabilities, but is an independent Apex asset—not a Codex fork, replacement, compatibility claim, or reimplementation of OpenAI internals.

Its goal is to coordinate model-backed and deterministic workers across local machines, isolated workspaces, containers, WSL, and approved remote environments under one policy and evidence model. It separates the agent harness, execution environment, policy authority, identity, audit, and connectors.

## Implementation status

| Component | Status |
|---|---|
| Codex Local official-documentation research | Documented in RESEARCH_CODEX_LOCAL_2026-12-10.md |
| Apex architecture and compliance model | Specified |
| Persistent SQLite local runtime control plane (principals, local task queue with canonical AGIOS task reference, dependencies, workers, environments, leases, approvals, outbox, event ledger) | Implemented and tested; no execution adapters |
| Deterministic policy kernel | Implemented and tested |
| SQLite hash-linked audit journal | Implemented and tested |
| Test suite | 46/46 passed in GitHub Actions (Python 3.12); 43/43 was the prior verified run before the latest 3 regression tests |
| OS-enforced sandbox adapters | Not implemented |
| Model/provider adapters | Not implemented |
| Real worker execution/scheduling | Not implemented |
| UI, IDE integration, remote transport | Not implemented |
| Enterprise identity, signed approvals, WORM archive | Not implemented |
| Production deployment/certification | Not performed |

**ALAR v0.1 is not a safe command-execution agent.** It does not launch shell commands, spawn model workers, access networks, or connect to production systems. It is a policy/audit foundation. A policy decision or SQLite trigger is not an OS security boundary or immutable compliance archive.

## First run

Python 3.11+; no runtime dependencies.

```bash
cd apex-runtime
PYTHONPATH=. python3 -m unittest discover -s tests -v
PYTHONPATH=. python3 -m apex_runtime audit-verify --db ./state/alar-audit.db
```

Use from Python:

```python
from apex_runtime import ActionRequest, Policy, Outcome

policy = Policy(workspace_roots=["/work/project"], readable_roots=["/work/project"])
request = ActionRequest(
    actor_id="worker:reviewer",
    operation="write_workspace",
    target="/work/project/review.md",
    purpose="Write approved review artifact",
    plan={"action": "write", "path": "/work/project/review.md", "content_sha256": "..."},
)
decision = policy.evaluate(request)
assert decision.outcome in {Outcome.ALLOW, Outcome.APPROVAL_REQUIRED, Outcome.DENY}
```

The caller must enforce the returned decision. No execution adapter is included.

## Design principles

1. Deny by default; unknown operations are not silently allowed.
2. Policy is stronger than prompt text; model instructions are not authorization.
3. Sandbox + approval + identity + audit; no single control substitutes for the others.
4. Exact-plan approvals bind actor, operation, target, and canonical plan hash.
5. Least privilege per worker, with scoped capabilities and environment access.
6. Local host, worktree, container, WSL, remote worker, and cloud are separate trust domains.
7. No implicit network; production egress needs an enforcing proxy and DNS/redirect controls.
8. Provenance-first task, tool, worker, artifact, and decision records.
9. Append-only evidence; corrections supersede rather than erase.
10. Human authority at consequential boundaries: publish, deploy, push, delete, policy changes, privileged data, and external dispatch.

## Persistent control plane

`ControlPlane` stores local runtime task state (with optional references to canonical AGIOS task IDs), idempotency keys, worker/environment manifests, bounded leases, exact-plan one-time approvals, transactional outbox records, and a hash-linked event ledger in a single SQLite database. It is not a replacement for the canonical Supabase task ledger or AMACG. It rejects worker governance authority, un-attested/privileged environments, unrestricted egress, unpinned container images, and data-class escalation. The first owner bootstrap is explicit but not authenticated; production identity, signed approvals, supervisor enforcement and CIPS integration remain out of scope. See `CONTROL_PLANE_DATA_MODEL.md`.

Example:

```python
from apex_runtime import ControlPlane
cp = ControlPlane("./state/alar-control.db")
cp.register_principal("owner:local", "owner", "bootstrap")
# Subsequent operator, worker and approver identities must be provisioned by an authenticated bootstrap path.
```

## Repository map

- RESEARCH_CODEX_LOCAL_2026-12-10.md — official OpenAI documentation review.
- ARCHITECTURE.md — Apex design, worker/environment model, roadmap.
- COMPLIANCE_CONTROL_MODEL.md — security and compliance controls.
- config.example.toml — ALAR policy example; not a Codex config.
- apex_runtime/ — executable policy, audit and persistent control-plane primitives.
- CONTROL_PLANE_DATA_MODEL.md — persistent schema, invariants, limitations.
- CORPUS_REVIEW_AND_ASSET_INTEGRATION_PLAN.md — staged cross-corpus review and composite-asset protocol.
- schemas/asset-record.schema.json — canonical asset registry schema.
- tests/ — regression suite.

## Non-goals

No reproduction of proprietary Codex internals; no claim of native OS sandbox parity; no score-based authorization; no claim that SQLite triggers/hash chains are WORM or signed; no autonomous production deployment or destructive actions.

## Governance

ALAR is an Apex Strategies asset inside apex-core. It is separate from AMACG and SIDED/SIDID interphase work. Continuity integration is a later adapter and must use ratified CIPS-001/AMACG controls. This package does not write to Supabase, Dropbox, Drive, GitHub, Notion, or production SQLite ledgers.
