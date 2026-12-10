# ALAR Compliance & Security Control Model v0.1

## 1. Purpose and assurance boundary

This defines a control baseline for a local/distributed AI-agent runtime. It is a design mapping, not legal advice, certification, audit opinion, or a claim of compliance. Applicability depends on data, customer, contract, jurisdiction, deployment and risk assessment.

## 2. Control objectives

| ID | Objective | Minimum control | v0.1 |
|---|---|---|---|
| GOV-01 | Authority | Owner, policy owner, operator, worker, reviewer, approver roles | Specified |
| IAM-01 | Identity | Stable human/service/worker identities; no shared agent identity | Specified |
| IAM-02 | Least privilege | Per-worker capabilities and environment scope | Partial |
| IAM-03 | Strong auth | MFA/SSO or workload identity; short-lived credentials | Planned |
| POL-01 | Deny by default | Unknown actions require review or are denied | Implemented |
| POL-02 | Separation | Builder cannot self-approve high-impact action | Specified |
| POL-03 | Exact-plan approval | Actor, action, target, plan hash, expiry, nonce | Validation only |
| SAN-01 | Isolation | OS-enforced sandbox/container boundary | Not implemented |
| SAN-02 | Filesystem | Explicit roots, protected paths, symlink resolution | Partial prototype |
| NET-01 | Egress | Default deny; enforcing proxy | Host policy only; no proxy |
| DAT-01 | Classification | Public/internal/confidential/restricted/regulated/secret | Partial |
| DAT-02 | Purpose | Every action includes purpose | Implemented as required field |
| SEC-01 | Secrets | Vault, redaction, no secrets in logs/artifacts | Planned |
| SUP-01 | Supply chain | Signed manifests, pinned dependencies, SBOM | Planned |
| AUD-01 | Accountability | Actor, task, action, decision, outcome, provenance | Partial |
| AUD-02 | Tamper evidence | Hash chain and verification | Implemented; not privileged-resistant |
| AUD-03 | Independent retention | Signed checkpoints, witness, immutable replica | Not implemented |
| RES-01 | Resource limits | Time, CPU, memory, concurrency, tokens, output, network | Config only |
| VER-01 | Verification | Independent reviewer/tester | Specified |
| PRIV-01 | Minimization | Minimize prompts, logs, retained content and replication | Specified |
| INC-01 | Incident response | Stop, quarantine, preserve evidence, revoke, recover | Planned |
| BCP-01 | Recovery | Backup, restore tests, continuity/failover | Planned |

## 3. Action classification

**Low-risk candidates (only after OS sandbox is active):** read declared workspace files excluding protected paths; write within declared workspace; run pre-approved tests in isolation; inspect Git status/diff without changing refs.

**Elevated actions requiring explicit approval:** write outside workspace; install dependencies; use non-allowlisted network; commit/push; publish/deploy; write-enabled connectors; restricted data/secrets; production access; policy/identity/environment changes; delete/overwrite/migrate/backfill canonical data; continuity writes/key rotation.

**Prohibited:** disable/tamper with audit; bypass sandbox/policy; exfiltrate secrets; self-approve/forge approval; convert model/XOVEI score to authorization; execute unreviewed capability proposals in production.

## 4. Approval requirements

An approval is a separate record created by an authenticated approver and binds exact actor/worker, operation, target, canonical plan digest and input artifact digests, policy version, environment ID, approver authority, issue time, expiry, unique nonce, one-time state and rationale/risk.

Any plan, target, code, environment, policy or input digest change invalidates it. Enforcement must atomically consume approval before dispatch. Approval cannot authorize a hard-denied operation. High-impact actions should require two-person approval or independent review plus owner approval.

## 5. Data classification and privacy

Recommended labels:
- **Public:** approved for public release.
- **Internal:** ordinary non-public operational data.
- **Confidential:** business/customer/source-code/operational information restricted to need-to-know.
- **Restricted:** regulated, highly sensitive, controlled or contractually constrained data.
- **Secret:** credentials, keys, tokens, passwords and private keys.

Labels flow to derived artifacts unless formally declassified. Prompts, logs, worker memory, embeddings, backups, analytics and tool results are all data stores. Redact secrets before model invocation and logging. Provider retention policy does not replace internal minimization.

## 6. Environment security

- Ephemeral per-task environments.
- No default host-home, SSH agent, browser profile, cloud credential or production DB mounts.
- Unprivileged user; drop capabilities; read-only base and narrow writable mount.
- Network disabled by default; enforce below process; validate DNS, redirects, IP literals, IPv6, localhost and metadata addresses.
- CPU, memory, process, file-size, wall-time, token and output quotas.
- Record image digest, source commit, setup digest, dependency lock, SBOM and runtime policy.
- Destroy ephemeral environments after evidence capture; retain only approved artifacts.

## 7. Audit and retention

Capture successful and denied actions. Worker must not control audit destination or delete/rewrite history. Production architecture combines transactionally serialized events, canonical serialization/hash chain, externally held signing keys, signed checkpoints, independent witness/timestamp, immutable/WORM replication, restore drills, retention and legal-hold/privacy procedures.

v0.1 SQLite uses update/delete triggers and SHA-256 chain. It does not resist privileged schema/filesystem replacement or full chain recomputation. It is a prototype, not immutable storage.

## 8. Indicative framework alignment (not certification)

| Framework | Relevant domains | ALAR relevance |
|---|---|---|
| NIST AI RMF 1.0 | Govern, Map, Measure, Manage | Ownership, risk inventory, evaluation, feedback |
| NIST SP 800-53 Rev. 5 | AC, IA, AU, CM, SC, SI, IR, CP | Access, identity, audit, configuration, communications, integrity, incident and continuity |
| NIST SP 800-207 | Zero Trust | Per-request identity, device/environment context, PDP/PEP |
| NIST SP 800-218 SSDF | Secure development | Build, dependency provenance, review, vulnerability handling |
| ISO/IEC 27001:2022 | ISMS controls | Risk treatment, access, supplier, logging, change, continuity |
| ISO/IEC 42001:2023 | AI management | AI lifecycle, impact, monitoring, accountability |
| SOC 2 TSC | Security, availability, confidentiality, integrity, privacy | Evidence and operating effectiveness; scope/auditor decide applicability |
| GDPR/applicable privacy law | Purpose, minimization, security, retention, rights | Privacy assessment and lawful processing |

This is an architectural crosswalk only. Validate framework versions, scope and applicability with qualified compliance counsel and auditors before making claims.

## 9. Production evidence required

- Approved threat model and data-flow diagram.
- Approved/signed policy schema and rollback plan.
- Identity/RBAC matrix and privileged-access review.
- Sandbox positive/negative tests per OS.
- Egress tests for DNS rebinding, redirects, IP literals, IPv6 and metadata endpoints.
- Secret scanning/redaction tests.
- Worker isolation/resource exhaustion tests.
- Replay, approval tampering, concurrency and audit tamper tests.
- Dependency lock, SBOM, signature and build provenance.
- Independent penetration test and remediation.
- Retention, privacy, incident response and restore procedures.
- Owner acceptance and independent security/compliance review.

## 10. Explicit non-claims

ALAR v0.1 is not certified, production-ready, a complete sandbox, complete PEP, immutable archive, or full Codex replacement. No regulatory compliance conclusion is asserted.
