# Workspaces — lab and review workspaces with workers and sandboxes

Batch 2, WF2-05. Stdlib-only Python. Status: implemented, tested
(47/47 tests); NOT triple-checked yet — two independent checkers and
Pax's final check are still pending, so do not treat this as verified.

## Terminology (owner ruling, Dec 8 ~14:00 EST — stated once, here)

"Interphase" is a typo/misspelling of "interface". This package uses
the spelling **interface** everywhere. There are **two distinct
interfaces — do not merge them**: (a) the **SIDED/SIDID interface**,
part of the Tri-Ladderal system; (b) the **gateway/continuity
interface**, the way Roger's various assets access and work with the
mechanisms and the backup/storage locations. The factory in this
package builds workspaces for (b)'s world — workspaces where assets
work with the gateway/continuity interface, its mechanisms, and its
backup/storage locations. Nothing here builds or describes the
SIDED/SIDID interface.

## What this package is

The capability to generate/build more/other workspaces, each with its
own workers and sandboxes — the workspace facility from the
persistent-workers research (worker D, Q5/Q6/Q7). Two kinds of
workspace exist under one root:

* **lab** — the worker lab. Teams (and nested sub-teams) each own one
  disjoint write directory scoped to a lane and workstream; solo work
  is a team of one, same rules, no special-casing.
* **review** — the separate, independent review workspace. Only
  clearance-holding reviewers can enter. Producers have no access,
  not even read. It contains a restricted sub-workspace
  (`review/sub/`) requiring a second, per-worker, owner-granted
  clearance.

One sandbox per workspace, created with the workspace (see below).

## How a workspace is specified and created

A workspace is a spec dict passed to `factory.create_workspace(root,
spec)`:

```python
from workspaces.factory import create_workspace

manifest = create_workspace("/path/to/wsroot", {
    "name": "batch2-gateway",
    "kind": "lab",                       # "lab" | "review"
    "lanes": ["gateway"],                # subset of the 7 lanes
    "teams": [                           # optional; defaults below
        {"team_id": "gw-a", "name": "Gateway A",
         "lane": "gateway", "workstream_id": "AGIOS_CORE",
         "parent_team_id": None, "lead_agent_id": None},
    ],
    "members": [                         # worker id + role (+ team)
        {"worker_id": "wf2-01", "role": "W-GW-HTTP",
         "team_id": "gw-a"},
    ],
    "clearances": [                      # optional; owner-granted
        {"agent_id": "rev-1", "clearance": "review.enter",
         "scope": "*", "justification": "standing reviewer"},
    ],
}, worker_registry_path="/path/to/wsroot/registry/workers.json")
```

Rules:

* **Teams.** If `teams` is omitted, the factory creates one default
  team per lane (`<name>-<lane>`, workstream `WORKFORCE`). A member
  without a `team_id` joins the team of its role's lane. Sub-teams
  nest via `parent_team_id`; a sub-team inherits the parent's
  lane/workstream scope and may read the parent's directory, while
  the parent may not write into the sub-team's directory.
* **Workers come from role templates, not from the factory.** The 14
  roles are copied verbatim from the workforce spec §2 into
  `roles.py` — the factory does not redefine them. The factory
  **consumes** worker records; it does not generate workers
  (generation belongs to WF2-02, Batch 2). Every member must already
  be registered in the worker record store (`workers.py`, JSON file,
  default `<root>/registry/workers.json`), must be `active`
  (registration alone never makes a worker eligible), and the
  declared role must match the worker's registered role.
* **Layout created** (`<root>/<name>/`): `manifest.json`,
  `teams/<team-id>/` (per-team dirs), `shared/` (read-only inputs),
  `inbox/` + `outbox/` (handoff records), `membership.jsonl`
  (append-only membership log), `registry/workforce.db` (the four
  `wf_*` tables), `sandbox/` (the T1 sandbox). A `review` workspace
  additionally gets `cases/`, `findings/`, and `sub/` (the restricted
  sub-workspace).
* **Manifest** (`manifest.json`): name, kind, lanes, teams, members
  (worker id, role, team, status), clearances, `created_at`,
  `created_by`, paths. The manifest is the current-state record; the
  membership log and the `wf_*` tables are the history.
* **Registry.** The workspace is registered in the JSON registry
  beside the workspaces root
  (`<root>.registry.json`, next to the `<root>` directory) — see
  `registry.registry_path_for`.

Creation **refuses** (ValueError, nothing created — all validation
runs before any directory is made) on: a duplicate workspace name
(or an existing directory of that name); a member without a
registered worker id, a non-active worker, or a role that does not
match the worker's registered role; a clearance granted to a worker
that does not exist; an unknown kind, lane, role, workstream, team,
or clearance name; a member assigned to a team that does not exist.

## The clearance model

Modelled on the gateway registry's default-deny pattern
(`amacg/gateway/registry.py::check_permission`) and the assets
registry (`assets/registry.py`). Clearance lives in the `wf_*`
tables (`registry.py`, schema `workforce-1`); checks live in
`clearance.py` and **fail closed** — a missing table, an unknown
agent, an expired grant, or a revoked grant all deny, and a check
never raises for a missing table.

| Clearance | Meaning | Granted by |
|---|---|---|
| `lab.enter` | May work in a lab workspace on an assigned task | Owner, or the factory for initial lab members |
| `lab.team.<team-id>` | Member of a specific team (read+write its directory) | Join (see below); revoked on leave |
| `review.enter` | May enter a review workspace and take cases | Owner only |
| `review.restricted` | May enter `review/sub/` | Owner only, per worker, with recorded justification |
| `review.move` | May read lab team directories, read-only, for review purposes | Owner only, recorded as a separate row with `review.enter` |

Rules (all inherited from the gateway design, not invented):

1. **Default deny.** No row = no access, in either workspace.
2. **No inheritance.** `lab.enter` does not imply any team
   membership; `review.enter` does not imply `review.restricted`;
   `review.move` is read-only by definition. One workstream's scope
   does not imply another's.
3. **Owner-only grants; no self-grant.** No agent may grant, revoke,
   or modify permissions — including its own. (The one exception is
   the factory granting `lab.enter` / `lab.team.*` to the initial
   members it creates, and `join_team` granting `lab.team.*` when
   called with `grant_lab_enter=True` — both act as the coordinator
   under the owner's standing direction, and both are recorded with
   `granted_by`.)
4. **Short expiry for write access.** 7-day default
   (`clearance.WRITE_EXPIRY_DAYS`); expired = denied exactly like
   absent.
5. **Revocation is sticky and retained.** Revoking sets status
   `revoked` + `revoked_at`/`revoked_by`; the row is kept, never
   deleted. Revocation takes effect immediately — no permission
   cache.
6. **Clearance is not a capability.** Declaring `review` as a
   capability grants nothing; holding clearance does not prove
   competence — the assets profiler's hard-fail rule still applies
   per case.
7. **Separation of duties.** A reviewer may not review its own
   team's deliverable or anything it produced or contributed to.
   (Enforced by the case-assignment function, which belongs to the
   review-worker build — Q6 C5 — not to this package.)

## Membership — join/leave as recorded changes

`membership.join_team` / `leave_team`. Join requires a registered,
active worker with `lab.enter` clearance (or grants it as part of
the join when `grant_lab_enter=True`); leave requires an active
membership and a reason. Every change is recorded three ways, and
history is never edited in place:

* one line appended to the workspace's `membership.jsonl`;
* one row appended to `wf_memberships` (a new row per change — the
  current membership is the latest row);
* the manifest's `members` list updated to current state.

Joining grants `lab.team.<team-id>`; leaving revokes it (row kept,
sticky). The worker's in-progress work stays in the team directory
— it belongs to the team, not the worker. A team at zero members is
not auto-dissolved; dissolve is an explicit coordinator/owner
decision (`WorkforceDB.dissolve_team`), and the directory is retained
as a read-only archive, never deleted.

One deliberate deviation from the research DDL, recorded here: the
research gives `wf_memberships` a `UNIQUE (team_id, agent_id,
status)` constraint and updates the row's status on leave. This
package keeps membership history append-only instead (leave inserts
a new row), so the uniqueness rule is enforced in code — at most one
`active` row per (team, agent) at any time — rather than by that
UNIQUE constraint.

## How work crosses a workspace boundary

Only handoff records cross a boundary — never raw files, draft
notes, or credentials (`handoff.py`). Exactly three crossings, each
in exactly one form:

| Crossing | Direction | Form | Carries | Never carries |
|---|---|---|---|---|
| Submission for review | lab → review | Handoff record + read-only snapshot reference | Deliverable path, content sha256, task_id, workstream, producer agent/team, acceptance criteria, test command + expected result | Credentials; the producer's live working directory; draft notes |
| Review report | review → lab | Handoff record + issued report in `review/findings/` | Verdict per criterion, failing evidence attached, reviewer identity, case id, snapshot hash reviewed | Draft deliberation; reviewer notes about other cases; any edit to the producer's files |
| Rework instruction | review → lab (via coordinator) | Proposal record or new task assignment | Exact field-level change requested | A rewritten deliverable |

Every crossing is a handoff record with a mandatory continuity
event; no informal crossing. A record is one JSON file in the
workspace's `outbox/` (leaving) or `inbox/` (arriving); the
coordinator moves a record from one workspace's outbox to the
other's inbox — producers never enter the review workspace and
reviewers never write into the lab. Records are validated on write
(a submission needs a 64-char hex sha256 and a list test command; a
report cannot carry overall `pass` with a non-pass criterion) and
never edited after writing — a correction is a new record
referencing the old `handoff_id`.

## The sandbox contract (T1)

`sandbox.run_sandbox(workspace_path, command, ...)` is the canonical
implementation of the Q7 T1 contract (research §Q7 / worker D §6.2).
One sandbox per workspace, created with the workspace at
`<workspace>/sandbox/`. Every run:

* gets a **fresh scratch directory** (`sandbox/runs/<run-id>/`)
  containing **only the run's inputs** (copies, never the originals);
  the working directory is the scratch dir; outputs are collected
  from one `out/` subdirectory;
* gets a **fresh mirror DB** (`mirror.db` in the scratch dir) — an
  empty SQLite database, or a copy of a seed DB when the caller
  supplies `seed_db`. Never the shared mirror, never live, never a
  `continuity.db` other work depends on;
* runs with a **scrubbed environment**: allow-list only (`PATH`,
  `LANG`, `TEMP`/`TMP`/`TMPDIR`/`HOME` pointed inside the scratch
  dir). No credentials are present — every credential-like variable
  is stripped and `PYTHONPATH` is removed so only the stdlib is
  importable;
* has **no network by design**: `allow_network=True` is refused with
  an error. A run needing network is escalated to the
  coordinator/owner as a human-mediated step;
* is bounded by a **300 s timeout** (default) and a **1 MiB output
  cap** (matching the gateway's body cap). A timeout or cap breach
  kills the run and records `failed/timeout` or
  `failed/output_cap` — never retried silently;
* appends **one JSONL line** to the append-only run log
  (`sandbox/runs.jsonl`): run_id, run_kind, agent/team/case ids,
  input hashes, command, started/finished, exit code, timeout/cap
  flags, result, output sha256. Captured output is stored beside
  the log (`sandbox/runs/<run-id>.out`).

`run_kind` is `producer_test`, `review_verify`, or
`continuity_dryrun`. Producers may use the sandbox before submission;
reviewers MUST use it for all test re-runs (review capability C3).

**Honest limits of T1** (research §6.5, stated not hidden): a
subprocess with a scrubbed environment and a scratch working
directory is NOT a security boundary against a determined adversary
— a run can still read any file the OS user can read, can still open
sockets (no egress firewall is configured by stdlib), and can still
consume CPU/memory (no cgroup/job-object limits in stdlib). T1
protects against mistakes and ordinary misbehaviour — the actual
threat model for Roger's own workers running his own code — not
against hostile code. If untrusted third-party code ever enters the
pipeline, T1 is insufficient and T2/T3 (OS sandbox / container)
become required; that escalation is an owner decision.

The scratch directory is retained after the run until the run record
is verified, then deleted by the coordinator via
`sandbox.discard_scratch` — never by the run itself. The run record
and captured output survive the discard.

## Convergence note — WF2-04's hardware-change review adapter (Batch 3)

A parallel worker (WF2-04, Batch 2) is building the hardware-change
review mechanism and consumes a sandbox with the Q7 T1 contract.
**This package's `sandbox.py` is the canonical implementation of
that contract**; WF2-04 implements a thin local adapter over it for
the hardware-change review flow and does not re-implement the
contract. In Batch 3 the two converge: WF2-04's adapter is re-based
onto this facility as its only sandbox backend, and any divergence
found between the adapter's assumptions and this implementation is
resolved in favour of this contract (with the difference recorded,
not silently patched). Until that unification, the two are separate
on purpose — WF2-04 must not wait on this package, and this package
must not wait on WF2-04.

## Modules

| Module | Contents |
|---|---|
| `factory.py` | `create_workspace` — spec validation, layout, manifest, registry, `wf_*` rows, sandbox creation |
| `roles.py` | The 14 workforce roles, copied verbatim from the spec §2 (not redefined) |
| `workers.py` | Worker record store the factory consumes (JSON); generation belongs to WF2-02 |
| `registry.py` | JSON workspace registry beside the root + the four `wf_*` SQLite tables |
| `clearance.py` | Default-deny clearance checks (`lab.enter`, `lab.team.*`, `review.enter`, `review.restricted`, `review.move`) |
| `membership.py` | Join/leave as recorded changes; append-only membership log |
| `sandbox.py` | T1 sandbox facility (Q7 contract) |
| `handoff.py` | Handoff records — the only thing that crosses a boundary |

## Tests

```sh
cd ~/workspace/github-apex-core
python3 -m unittest discover -s workspaces/tests -v
```

47/47 tests pass (factory 16, sandbox 14, membership/clearance/
handoff 17). Every test uses a fresh temporary root; no test touches
real state.

## What this package does NOT do

* It does not generate workers (WF2-02 owns that); it consumes
  worker records.
* It does not assign review cases or enforce separation of duties on
  assignment (review-worker build, Q6 C5).
* It does not write to live Supabase, push to GitHub, or make any
  production change. Staged only.
* It does not implement the continuity sandbox's dry-run executor or
  its 4-gate promotion path (research §Q7(b)) — that is a separate
  build on top of this T1 facility.
* It does not claim T1 is a security boundary (see the honest limits
  above).
