# Apex Local Agent Runtime — Architecture v0.1

## 1. Mission

Provide an Apex-controlled, local-first agent operating system coordinating deterministic tools, local models, remote providers, specialized workers, MCP/plugins, development environments and human operators under one auditable policy framework.

Codex Local is a capability reference, not the implementation target. ALAR's differentiators are AGIOS atomic modules, RCD predictive capability discovery, AMACG continuity, XOVEI advisory routing, and an independent compliance control plane.

## 2. Logical architecture

```text
Operator / API / CLI / Desktop / IDE / Mobile relay
                    |
             Identity & Session
                    |
          Task / Plan / Evidence API
                    |
          Policy Decision Point (PDP)
          /         |          \
     Approval   Capability     Data classification
      Service    Registry      & purpose checks
          \         |          /
           Policy Enforcement Point (PEP)
                    |
          Scheduler / Worker Broker
             /       |        \
       Explorer   Builder   Verifier
             \       |        /
             Environment Adapter
       Local | Worktree | Container | WSL
             Remote | Cloud | Edge
                    |
       Sandboxed tool / model / MCP adapters
                    |
     Artifact store + provenance + evidence
                    |
      Append-only audit / continuity gateway
                    |
     Graph projections / RCD / analytics / UI
```

## 3. Planes and engines

1. **Identity:** human, service, worker, workload and device identity; auth strength and scope.
2. **Task:** objective, scope, acceptance criteria, deadline, budget, dependencies, lineage.
3. **Policy:** deterministic rules, classification, purpose limitation, environment/network restrictions, approvals and separation of duties.
4. **Agent:** coordinator, worker registry, role contracts, provider adapters, delegation and reconciliation.
5. **Environment:** local checkout, Git worktree, sandbox/container, WSL, remote machine, cloud and edge.
6. **Execution:** command, filesystem, model, MCP, browser/computer and Git adapters behind policy enforcement.
7. **Evidence:** source manifests, plans, tool invocations, approvals, outputs, test reports, artifact hashes, SBOM and signatures.
8. **Audit/continuity:** append-only events, sequence integrity, signed checkpoints, replication, restore and reconciliation.
9. **Knowledge:** AGIOS atoms, typed graph, evidence graph, research registry and capability registry.
10. **Observability:** health, resource use, denials, drift, failures and anomaly signals.
11. **Governance:** policy ownership, review, release gates, exception management, retention and privacy.
12. **Feedback:** evaluation, calibration and RCD discovery. Feedback may propose policy changes but cannot apply them autonomously.

## 4. Worker model

A worker is a constrained execution identity, not merely a prompt persona. Every worker definition declares immutable ID/version; owner/maintainer/trust tier; role and allowed task types; model/provider or deterministic runtime; allowed tools and argument schemas; readable/writable scopes; allowed environment classes; data classifications; network and secret references; concurrency, CPU/memory, wall-time, token/cost and output budgets; required verifier; policy and dependency digests.

Suggested roles: coordinator, explorer, researcher, architect, builder, test engineer, security reviewer, compliance reviewer, continuity recorder, release operator. Builder and reviewer are distinct principals for high-impact changes. Workers cannot approve their own actions, change policy, mint credentials or expand capabilities.

Delegation chain: `task → child task → worker assignment → environment lease → tool invocation → evidence artifact → verifier result → parent reconciliation`. Every link has stable IDs and provenance.

## 5. Environment model

| Environment | Trust class | Required controls |
|---|---|---|
| Local checkout | Host-adjacent | OS sandbox, scoped roots, no implicit network, secret exclusion, host telemetry |
| Git worktree | Isolated source checkout | Dedicated worktree, clean base commit, setup digest, sandbox, diff review |
| Container | Ephemeral isolated runtime | Pinned image digest, no privileged mode, dropped capabilities, read-only root where possible, seccomp/AppArmor, quotas |
| WSL2 | Linux trust domain on Windows host | Linux sandbox, explicit Windows mount policy, separate credentials, no implicit host-drive writes |
| Remote worker | Managed compute | Mutual auth, device attestation, short-lived lease, egress allowlist, encrypted transport |
| Cloud workspace | Provider-managed | Workspace policy, residency, secret lifecycle, ephemeral scope, external audit export |
| Edge/mobile | Resource constrained | Offline queue, signed bundles, low-privilege agent, explicit sync |

Environment state must be reproducible/attestable: OS/kernel/runtime, image digest, package lock, SBOM, setup script hash, Git commit, tool versions, policy version, network profile, lifecycle timestamps and health check.

## 6. Policy decision contract

Every proposed action is a normalized `ActionRequest`: actor, operation, target, purpose, plan, environment, data classification and optional network host. The policy engine returns `allow`, `approval_required`, or `deny`, with reasons, policy version and plan hash.

Order: hard deny; identity/scope; classification/purpose; environment/capabilities; filesystem/network; approval and exact-plan validation; resource budget; audit reservation; PEP enforcement; post-execution evidence and validation.

A model score, XOVEI score, predicted success probability, prior approval or agent seniority is never authorization. Approval binds actor, operation, target, canonical plan hash, expiry, nonce and policy version. Enforcement must atomically consume approval and prevent replay. v0.1 validates approval fields but has no persistent one-time approval service.

## 7. Audit and provenance

Minimum event fields: event ID/sequence/time/type; actor and approver; task/parent/worker/environment IDs; policy bundle/version/digest and decision; normalized action/argument digest; source IDs/classification; result status/exit code/artifact digests; model/provider/version and cost metadata; previous hash, event hash, signer key ID/signature; retention and replication state.

v0.1 SQLite journal uses transaction serialization, unique IDs, append-only triggers and SHA-256 chaining. It is tamper-evident against ordinary mutation, not a privileged attacker able to alter schema/files or recompute the chain. Production requires external signing keys, signed checkpoints, independent witness, immutable replication, restore drills and CIPS-001-compliant continuity.

## 8. Planned API

- `POST /v1/tasks` — create scoped task with acceptance criteria and budget.
- `POST /v1/tasks/{id}/plan` — submit normalized plan and digest.
- `POST /v1/approvals` — create signed exact-plan approval.
- `POST /v1/dispatch` — policy-gated worker lease/environment allocation.
- `POST /v1/tool-invocations` — PEP-mediated tool request.
- `POST /v1/evidence` — append output/artifact metadata.
- `POST /v1/verifications` — independent verification.
- `GET /v1/audit/{task_id}` — authorized evidence view.
- `POST /v1/capabilities/proposals` — RCD proposal, never auto-integrated.

## 9. RCD integration

`discover_gap → evidence_bundle → hypothesis → research_spec → research_run → findings → independent_review → validated_or_rejected → capability_proposal → authorized_build → verification → registry_integration`.

RCD may propose a worker, skill, connector, module or environment. It cannot silently install dependencies, grant itself access, modify policy, publish or deploy. Every capability passes supply-chain review, least-privilege analysis, tests, security review and owner approval.

## 10. Roadmap

**Phase 0 — Foundation (current):** official research; architecture/compliance docs; deterministic policy evaluator; SQLite hash-linked journal; 15 passing tests.

**Phase 1 — Control-plane completion:** versioned policy schema/validator; persistent approval registry with atomic one-time consumption and signed approvals; task/worker/environment registries; lifecycle state machine; audit replay/tamper tests; CLI utilities.

**Phase 2 — Safe execution:** Linux sandbox adapter; Windows native and WSL2 adapters; macOS adapter; per-task egress proxy; narrow mounts; quotas.

**Phase 3 — Worker orchestration:** local Ollama/OpenAI/approved provider adapters; worker contracts, concurrency, budgets, cancellation/retries; MCP broker, skills/plugins, hooks; independent verifier and artifact handoff.

**Phase 4 — AGIOS integration:** XOVEI advisory router; atomic module/graph and RCD lifecycle; AMACG continuity only after CIPS-001 is implemented and verified; five-location storage projections with explicit authority/provenance/retention.

**Phase 5 — Governance:** dashboard, RBAC, SSO/MFA, device posture, signed policy/worker/skill manifests, SBOM/build attestations, independent witness, immutable archive, restore drills, penetration testing and independent compliance review.

## 11. Acceptance criteria before command execution

- [ ] Signed/versioned policy schema; fail-closed validation.
- [ ] Non-bypassable policy enforcement point for every action.
- [ ] OS sandbox positive/negative tests on each supported OS.
- [ ] No default access to home, SSH keys, browser profiles, cloud credentials or secret stores.
- [ ] Network egress disabled by default and enforced below model process.
- [ ] Authenticated, exact-plan-bound, expiring, one-time, non-replayable approval.
- [ ] Worker cannot alter policy, audit or its own identity/capabilities.
- [ ] Supervisor-enforced budgets and cancellation.
- [ ] Independent signing and immutable audit replication.
- [ ] Secret scanning, SBOM/dependency review, malware scanning and provenance.
- [ ] Independent security review and owner acceptance.
