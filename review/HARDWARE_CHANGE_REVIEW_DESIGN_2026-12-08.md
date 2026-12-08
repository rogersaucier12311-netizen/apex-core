# Hardware-Change Review — Design Note (WF2-04, Batch 2, 2026-12-08)

- **Producer:** WF2-04 (Batch 2, role: hardware-change review mechanism)
- **Status:** DESIGNED + IMPLEMENTED (staged, `review/` package). NOT verified — triple-check by two independent checkers + Pax still pending, per workforce spec §4.
- **Standing rule:** no hardware / operating-capability change is applied without the same triple-check the workers use. Hardware changes stay PROPOSED (never applied) in this batch.

## 0. The problem

### Terminology (owner ruling, Dec 8 ~14:00 EST)

"Interphase" is a typo/misspelling of **"interface"** — use the spelling "interface" everywhere. There are **two distinct interfaces — do not merge them**:

- **(a) The SIDED/SIDID interface**, part of the Tri-Ladderal system (a Level-3 topology-ladder step; three-sided/sided form). It is acronym-continuity vocabulary, not a job interface, and this mechanism does not touch it.
- **(b) The gateway/continuity interface**, the way Roger's various assets (AI tools) access and work with the mechanisms and the backup/storage locations. **This mechanism concerns (b)**: a hardware-change proposal enters review through the continuity interface (as a submitted record), is reviewed in the review workspace, and — if approved — would be applied through a later, owner-approved step reached through that same interface. Storage locations/assets are not limited to the original four; the design goal is to maximise access paths so any asset can keep working from whichever location it can access.

The `hardware/` optimizer (WF2-03, Batch 2) produces structured change proposals for hosts (status always `"proposed"`). A proposal is a *request* to change a machine — a physical, often irreversible act (BIOS flash, driver swap, RAM reconfiguration, network re-route). The existing workforce triple-check protocol (spec §4) governs *deliverables* (docs, code, staged payloads). It does not, as written, govern *hardware changes*: it has no proposal schema for a change, no hardware target/risk/rollback fields, no hardware sub-workspace, no per-case sandbox, and no hardware clearance. This note designs the mechanism that closes that gap, and recommends between two forms.

## 1. Grounding — what already exists (read, not assumed)

| Source | What it gives this design |
|---|---|
| Workforce spec §4 (`WORKFORCE_2026-12-08.md`) | Triple-check protocol: two independent checkers who did not produce the deliverable, re-running tests themselves; failures go back with the failure written down, never silently fixed; per-deliverable record; Pax's final check is the third check. |
| Workforce spec §1.2 / handoff-core `approvals.py` | Approval discipline: `approvals.require_approval` binds an exact plan digest (action + scope + parameters), actor, TTL. Scores never grant permission. |
| `bootstrap/bootstrap.py` + `bootstrap/asset_loop.py` | Human-gated execution loop: `Loop.approve` (named human actor + rationale, never auto-granted) then `Loop.execute` (refuses without a prior approval record). Outcomes to `bootstrap_runs.jsonl`, not the ledger. The pattern for a gate. |
| `assets/triggers.py` + `assets/registry.py` | Trigger rules produce *proposals*, never silent auto-activation. `activate` refuses without a proposal, on double activation, on retired/open-circuit assets. Asset health/circuit model (5 failures → open). |
| Persistent-workers research §Q5 (worker-D §4) | Two workspaces under one root: worker lab + separate review workspace; `review/sub/` restricted sub-workspace (`review.restricted` clearance); clearance model reusing the gateway registry's default-deny (no row = no access, no inheritance, owner-only grants, sticky revocation, short expiry); only three boundary crossings, each as a handoff record. |
| Research §Q6 (worker-D §5) | Review-worker capabilities C1–C6 (verification, provenance, isolated test execution, structured failure reporting, independence enforcement, track record + circuit breaker); the no-silent-fix rule as five structural layers. |
| Research §Q7 (worker-D §6) | T1 sandbox contract: fresh scratch dir, inputs only, fresh mirror DB, scrubbed env (no credentials, no network), 300 s timeout, 1 MiB output cap, JSONL run log; honest T1 limits (not a security boundary). |
| `hardware/audit.py` + `hardware/__init__.py` (WF2-03) | The producer side: read-only audit, optimizer that PROPOSES only, "a separate review mechanism gates any change". The optimizer's proposal is the input this mechanism reviews. |

## 2. The two forms compared

### (a) Route hardware-change proposals through the EXISTING worker review mechanism

Hardware-change proposals are treated as deliverables under spec §4: submitted, assigned to two independent checkers (drawn from the existing reviewer pool, subject to separation of duties), checked claim-by-claim, then passed to the human gate (bootstrap `Loop`-style approval) and finally Pax. The proposal schema, the hardware checks, and the approval record are the only new pieces; the review *process* is unchanged.

### (b) Modify the mechanism to generate a secondary set of review workers + their own workspace + sub-workers as a review team with their own sub-workspace and a sandbox for each workspace

A dedicated hardware-review team is generated (registered as assets, capability profiles, owner-granted clearance, activation — per Q6 §5.3), with its own workspace, its own sub-workspace, its own sub-workers, and a sandbox attached to each workspace. Hardware review becomes a parallel review organisation with its own staffing, its own space, and its own execution environment.

## 3. Comparison

| Dimension | (a) Existing mechanism | (b) Secondary review team |
|---|---|---|
| **Separation of duties** | Enforced per case: reviewer ≠ proposer, two distinct reviewers, human gate is a third party. SoD is a *check at assignment time*, not a property of who the reviewers are. | Enforced structurally: a standing team that never produces hardware changes cannot be its own proposer. Stronger in form — but the per-case check in (a) already bars the exact failure (self-review); (b) bars a failure that (a)'s check already bars, at the cost of a standing organisation. |
| **Independence of reviewers** | Reviewers are drawn from the existing reviewer pool per case; independence comes from SoD + read-only snapshot + no producer write permission + the second checker re-verifying the first (spec §4). Risk: context overlap if a reviewer recently worked on the same host. Mitigated by the SoD check (same-team exclusion) and by the snapshot-only input rule. | Reviewers belong to a team whose only job is review; no production context at all. Genuinely more independent — but only if the team is genuinely separate. If the "secondary set" is generated from the same agent pool (the realistic case under the $0/local-first constraint), the independence is mostly nominal: same pool, different label. |
| **Clearance model** | Reuses Q5 exactly: `review.enter` + `review.move` + `review.restricted`, plus one new clearance, `review.hw` (hardware-review cases). Default-deny, no inheritance, owner-only grants, sticky revocation — all already specified and now implemented in `review/clearance.py`. | Needs the same clearance model *plus* a team-membership layer (join/leave, team-scoped clearance, sub-team inheritance) for the secondary team — i.e. the full Q5 §4.3/§4.4 machinery, which is DESIGNED but not yet implemented anywhere. (b) cannot be built without first building the workspace factory (WF2-05's job, in progress in parallel). |
| **Failure modes** | Single mechanism: if the triple-check process is broken (e.g. a checker rubber-stamps), every review class is affected the same way — one place to fix, one place that can fail. A hardware-specific check failure is caught by the same per-criterion reporting as any other deliverable. | Two mechanisms that can drift: the general triple-check and the hardware team's own process. A fix to one does not propagate to the other. A hardware-review failure mode (e.g. a reviewer approving a change to a host it also operates) is a *team-membership* failure, harder to detect than a per-case SoD violation. Also: a standing team with no cases idles; a team with a backlog becomes the bottleneck for all hardware work. |
| **Build cost** | Low. New: proposal schema + state machine, hardware checks, approval record, one new clearance, a hardware sub-workspace directory, a thin T1 sandbox adapter. Reuses: spec §4 process, bootstrap human-gate pattern, trigger/proposal discipline, Q5 clearance rules, Q7 sandbox contract. This is what `review/` implements. | High. Everything in (a) *plus*: reviewer-asset generation pipeline (register → capability profile → clearance → activation, Q6 §5.3), team/membership/movement tables, sub-workspace layout, per-workspace sandboxes, and a case-routing layer between the two review organisations. Roughly 2–3× the code, and it duplicates the workspace factory WF2-05 is building concurrently — the two would have to converge in Batch 3 or diverge permanently. |
| **What each reuses** | Spec §4 (whole), bootstrap gate (pattern), assets triggers (proposal-not-activation), Q5 clearance + workspace separation, Q6 C1–C6, Q7 T1 contract. | Same as (a), plus the Q5 team/membership design — but that design is unimplemented, so (b) reuses a *design*, not code, and must build it. |
| **Fit to the actual risk** | Hardware changes are infrequent, owner-mediated, and each one is different (different host, different risk). A per-case mechanism matches the workload: review effort scales with proposals, not with standing headcount. | A standing team fits a high-volume, steady stream of similar reviews. That is not the hardware-change workload today. A generated secondary set would spend most of its life idle or reviewing nothing. |

## 4. Recommendation — HYBRID (state it plainly)

**Recommend a hybrid: (a) as the spine, with the (b) parts that hardware actually needs, scoped to where hardware differs.**

Concretely:

- **From (a) — the whole review spine.** One triple-check protocol (spec §4), one human gate (bootstrap `Loop` pattern: named actor + rationale, refusal without approval), one approval-record shape (exact-plan digest, handoff-core discipline), one proposal discipline (triggers produce proposals, never silent activation). Reviewers are drawn from the existing reviewer pool per case — no secondary worker set is generated.
- **From (b) — the workspace and sandbox separation only.** A dedicated hardware sub-workspace (`review/hw/`, with its own case directories) inside the review workspace, gated by a new `review.hw` clearance (owner-granted, per worker) on top of `review.enter`; `review/sub/` + `review.restricted` remains available for sensitive hardware cases (e.g. credential-adjacent changes). A T1 sandbox per *case* (fresh scratch dir per review run), not per workspace — the sandbox is the execution boundary; the workspace is the access boundary. No sub-workers, no separate review team, no team-membership machinery.
- **Hardware-specific, in neither (a) nor (b) as written.** The proposal schema (change / target_host / rationale / expected_benefit / risk / rollback / research_refs), the hardware checks (schema, target known, risk stated, rollback present, refs present), and the approval enforcement (a failed check blocks approval in code).

Why this split, and not a pure (a) or pure (b):

1. **(a) alone under-specifies hardware.** A hardware change is not a doc: "target host", "risk", and "rollback" are not acceptance criteria on a deliverable, they are the substance of the change. Routing a hardware proposal through the generic deliverable review unchanged would let a proposal with no rollback and no named host pass a check that never looked for either. The schema + checks are not optional garnish; they are the review.
2. **(b) alone over-builds for the workload and duplicates WF2-05.** The expensive parts of (b) — generating a secondary worker set and its team machinery — buy structural independence that the per-case SoD check already provides, and they duplicate the workspace factory being built in parallel. The parts of (b) that genuinely add safety are the *separate space* (hardware cases don't share a directory with general review cases) and the *per-case sandbox* (a reviewer's verification run can't contaminate another case). Those two are kept, in their cheapest form.
3. **One mechanism, not two, is itself a safety property.** A single triple-check implementation means a fix to the review process (e.g. a stronger SoD check) applies to hardware reviews automatically. Two review organisations would need every fix twice, and the second copy would be the one that gets forgotten.

## 5. What was built (`review/`, stdlib-only Python)

| Module | What it does |
|---|---|
| `review/proposal.py` | Proposal record + state machine. Statuses `proposed → under_review → approved/rejected`; `applied-never-in-this-batch` exists in the vocabulary but has no incoming transition — attempting one is refused. Transitions only, never delete; append-only history per record; JSON-file store. |
| `review/clearance.py` | Default-deny clearance registry (SQLite): `review.enter`, `review.move`, `review.hw`, `review.restricted`. No row = no access; no inheritance; owner-only grants, no self-grant; `review.restricted` needs a recorded justification; revocation sticky and retained; expired grants deny. |
| `review/workspace.py` | Review workspace layout (`cases/`, `hw/cases/`, `findings/`, `sub/`, `registry/`, `sandboxes/`) + clearance-checked entry (`review` needs `review.enter`; `hw` needs `review.enter` + `review.hw`; `sub` needs `review.enter` + `review.restricted`). Case snapshots stored read-only. |
| `review/sandbox.py` | Thin T1 sandbox adapter implementing the Q7 contract: fresh scratch dir, inputs only (sha256-recorded), scrubbed env (PATH + scratch TEMP/TMP + empty PYTHONPATH; no HOME, no credentials), 300 s default timeout, 1 MiB output cap, JSONL run log + per-run captured output. See §6 for the convergence point and §7 for honest limits. |
| `review/checks.py` | Named, evidence-carrying checks: `schema`, `target_known`, `risk_stated`, `rollback_present`, `refs_present`. A fail names the exact defect. |
| `review/approval.py` | Exact-plan approval records: proposal id + reviewer set + checks run + results + plan digest (SHA-256 of canonical JSON) + human actor + rationale. Enforces in code: exactly two distinct reviewers, proposer ≠ reviewer, actor ≠ reviewer, proposal `under_review`, and **any failed check blocks approval**. |
| `review/triple_check.py` | The orchestrator: submit → assign two independent reviewers (clearance + SoD checked) → each records a verdict (checks + sandboxed verification run) → human gate finalizes → `approved`; or reject with a written reason. Pax's final check (spec §4, third check) happens outside this module. |
| `review/tests/` | Test suite (see §8). |

**No `apply()` path — explicit design decision, not an omission.** There is no function, method, or executor anywhere in `review/` that applies a hardware change, executes a change, or writes to any host. An `approved` proposal means "reviewed and cleared to be *considered* for application by a later, owner-approved step". That step does not exist in this batch and is not stubbed, not TODO'd as a one-liner, and not reachable by any call in this package. `tests/test_no_apply.py` asserts this structurally (no `apply` callable in any module, no `def apply…` in any source file under `review/` outside `tests/`).

## 6. Convergence point with WF2-05 (recorded, not silently duplicated)

WF2-05 (Batch 2, parallel) is building the workspace factory + the shared T1 sandbox facility. This package does **not** import WF2-05's code — it did not exist when this was built, and the task forbids importing it. Instead:

- `review/sandbox.py` is a deliberately thin adapter exposing the same interface shape the factory's sandbox is specified to expose (`run(kind, command, inputs, agent_id, case_id, timeout_s, output_cap) -> run record` with the Q7 JSONL log format). The adapter's run record carries `sandbox_tier: "T1"` and `sandbox_version: "review-sandbox-t1/0.1"` so a future audit can tell which facility produced a run.
- **Batch 3 unification (explicit):** replace `T1Sandbox` inside `review/triple_check.py` with the factory's sandbox behind the same call shape; keep `review/sandbox.py` only until the factory's sandbox is verified as a drop-in, then delete it. Do not keep both running in parallel — two sandbox facilities is the same drift hazard as two review mechanisms (§4). The unification is a Batch 3 work item, not a silent duplication.
- The same applies to the workspace layout: `review/workspace.py` creates the review-side layout only. When the factory lands, the review root should be created by the factory and this module should take the root as given (it already does — `TripleCheck(root)` accepts any root). The layout function stays as the fallback until then.

## 7. Honest limits (carried from Q7, not hidden)

- **T1 is not a security boundary.** A sandboxed run can still read any file the OS user can read, can still open sockets (no egress firewall), and can still consume CPU/memory. It protects against mistakes and ordinary misbehaviour — the threat model for Roger's own workers running his own code — not hostile code. T2/T3 is an owner decision if untrusted code ever enters the pipeline.
- **Clearance is enforced in this package's checks, not by the OS.** Directory boundaries are convention + checker verification in v0.1 (Q5 §4.6), same as the rest of the workforce design. A reviewer that bypasses the `enter()` check has committed a permission violation, detectable from the audit + hash records — not a quality dispute.
- **The review mechanism cannot verify the hardware itself.** Checks verify the *proposal record* (fields, risk, rollback, refs) and re-run the reviewer's *verification command* in a sandbox. Whether the change is actually safe on the target host is a judgement the two reviewers + the human gate make from the evidence; no code in this package has ever touched the host, and none claims to have.
- **Reviewer capability minima are uncalibrated** (Q6 gap G-09: the 0.5/0.7 levels are a starting proposal). This package does not implement the C6 track record / circuit breaker for reviewers — that is a follow-on; assignment currently checks clearance + SoD only, not past verdict quality.
- **Pax's final check is not in this package.** Spec §4's third check is Pax, outside this module. Nothing here is verified until the two independent checkers + Pax have checked it.

## 8. Tests

`review/tests/`, run from the repo root:

```sh
cd ~/workspace/github-apex-core
python3 -m unittest discover -s review/tests -v
```

Coverage: proposal schema + status transitions (including illegal transitions refused and the `applied-never-in-this-batch` refusal); clearance default-deny (no row, revoked, expired, self-grant, `review.restricted` justification); workspace layout + entry; sandbox contract (isolation incl. scrubbed env, timeout, output cap, JSONL run log); approval blocked on a failed check; the full triple-check flow (submit → start → two verdicts → finalize → approved; rejection path; SoD violations refused); and the no-apply-path assertion. Exact counts are in the batch report (producer's run) and must be re-run by both checkers — they do not take the producer's word for test results (spec §4).

## 9. Open items (not resolved by guessing)

- Batch 3 sandbox unification with WF2-05's factory (see §6).
- Reviewer track record / circuit breaker (Q6 C6) — assignment currently checks clearance + SoD only.
- Whether the `hardware/` optimizer's proposal shape (WF2-03) maps 1:1 onto this record, or needs a translation layer at submission time — the optimizer module was not yet written when this was built; the submission interface (`TripleCheck.submit`) accepts the fields in §5 and rejects anything else, so a mismatch will surface as a loud validation error, not a silent misread.
- Owner decisions carried from the research: D-01 (coordinator vs owner membership grants — default owner-only), D-05 (T1 acceptable as v0.1 — assumed yes for this batch, per the task), D-07 (reviewers from the same pool — assumed yes, subject to SoD + clearance, per the hybrid recommendation).
