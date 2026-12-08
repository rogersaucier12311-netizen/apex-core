# LMArena human-mediated / browser-assisted workflow

- **Date:** 2026-12-08
- **Status:** DRAFTED BY RECONCILIATION — not yet approved, not yet tested end to end.
- **Why this exists:** Acceptance criterion 6 of task `e78eb9cb-a875-4d37-8e44-90c0b6cea660`
  requires a safe human-mediated / browser-assisted workflow if no supported LMArena
  interface exists. The AMACG research (Dec 8, `RESEARCH_2026-12-08.md`) verified
  there is **no official public LMArena developer API, MCP server, webhook, or embedding
  path** — only an outbound model-calling API (Developer Preview) that cannot receive
  gateway work. This workflow is therefore the *only* supported way for LMArena website
  work to contribute findings to the continuity mechanism. It was missing from the
  AMACG docs; this file defines it. It changes nothing on the live project.
- **Target:** the LMArena consumer website, https://lmarena.ai/ (owner-confirmed,
  event 97 `confirmed_lmarena_target`).

## Rule 0 — what never happens

- No reverse-engineered endpoints. No session-cookie extraction. No unauthorized
  scraping. No automation of the Arena website (no scripted browsing, no headless
  driver against lmarena.ai). If a step cannot be done by the human in their own
  browser, it is not done — the task records a blocker instead.

## Roles

| Role | Who | Does |
|---|---|---|
| Operator | Roger (human) | All interaction with lmarena.ai in his own browser. Owns the session, the account, and the clicks. |
| Agent | Meta Muse (or another approved AI asset via the gateway) | Everything else: task handling, finding registration, proposals, task updates, events, handoffs. Never touches lmarena.ai directly. |

The human-mediated step is attributed to the **human operator identity**, never to
an agent. Gateway provenance for findings that come through this workflow records
`mediation: "human_browser_assisted"`, `operator: "owner"`, plus the evidence bundle
reference (see below).

## Workflow — step by step

### Step 1 — Task exists in continuity (agent)
The LMArena work item is a `tasks` row (e.g. task `e78eb9cb` or a child task).
The agent claims it through the gateway (`task_discover` → claim). Status moves
`ready` → claimed only through the gateway's claim path, never by direct edit.

### Step 2 — Operator brief (agent → human)
The agent writes a one-page brief for the operator: the exact Arena page to open
(URL), what to do there (e.g. run a named comparison, vote, read a named result),
and exactly what evidence to capture. The brief is recorded as a task note /
finding so the instruction itself is provenance.

### Step 3 — Operator performs the website interaction (human only)
Roger opens https://lmarena.ai/ in his own browser, signed in as himself, and
performs the briefed interaction. He captures the evidence bundle (Step 4) as he
goes. He performs **no** step the brief did not ask for, and he does not paste
credentials, session cookies, or tokens anywhere.

### Step 4 — Evidence bundle (human → agent)
The operator hands the bundle to the agent (chat upload, or a Drive file — note:
ChatGPT has no Google Drive access; Muse does). Minimum bundle:

```json
{
  "arena_url": "https://lmarena.ai/<exact page>",
  "accessed_at": "<ISO-8601 timestamp, operator local time>",
  "operator": "owner",
  "task_id": "<uuid of the continuity task>",
  "screenshots": ["<file name>", "..."],
  "exports": ["<downloaded file, if any>"],
  "observed": "<what the operator saw, in their own words — prompts, responses, rankings, votes>",
  "notes": "<anything unexpected: errors, rate limits, changed UI>"
}
```

Screenshots/exports are stored as files first (Drive or the workspace), and the
bundle references them by name/path — never by pasting binary content into a
finding.

### Step 5 — Evidence registered as sources (agent, via gateway)
The agent stores each evidence file as a `source_registry` row (via the gateway's
findings path) and registers the finding with `agios_register_findings`
(op 4), with `source_refs` pointing at the new source rows and the originating
task. A finding whose evidence bundle is incomplete is registered with
`verification: "unverified_evidence_incomplete"` — never presented as verified.

### Step 6 — Proposals and task updates (agent, via gateway)
Follow-ups go through `agios_propose_update` (op 5) and `agios_update_task`
(op 6, separation of duties: proposer ≠ approver). No direct table writes.
Completion of the LMArena work item is recorded as an append-only
`continuity_events` row (op 7, `agios_append_event`) with the evidence bundle
reference in `source_refs` and the human-mediation provenance in `provenance`.

### Step 7 — Handoff (agent, via gateway)
`agios_handoff` (op 10) closes the loop: what was done on the website, where the
evidence lives, what remains open. The handoff names the operator's contribution
explicitly.

## Gateway operations used, by step

| Step | Gateway op | Notes |
|---|---|---|
| 1 | `task_discover` (op 2) | Claim through the gateway only |
| 2 | `finding_register` (op 4) | Brief recorded as a finding with task ref |
| 5 | `finding_register` (op 4) | Evidence → source rows → finding, refs resolved |
| 6 | `task_update_propose` (op 5) + `task_update_apply` (op 6) | SoD enforced |
| 6 | `event_append` (op 7) | Completion event, evidence refs in `source_refs` |
| 7 | `handoff_create` (op 10) | Names the operator's contribution |

## Failure modes

| Situation | Handling |
|---|---|
| Operator cannot complete the website step | Task stays open; agent appends a `blocked` event with the reason. No partial website interaction is attempted by the agent. |
| Evidence bundle incomplete (no screenshot, no URL, no timestamp) | Finding registered as `unverified_evidence_incomplete`; nothing downstream treats it as verified. |
| Arena UI changed / page unavailable | Operator records what happened; agent records a blocker event; brief is revised, not worked around with automation. |
| Operator pastes a cookie/token by mistake | Agent refuses to store or use it, tells the operator to revoke/rotate it, and records only that a credential was mishandled (never the value). |
| No supported LMArena path ever appears | This workflow stands as the permanent LMArena path. It is not a stopgap awaiting an API. |

## Open items (for Roger's decision, not assumed)

1. Where evidence files live long-term: Drive folder vs workspace vs Supabase Storage
   (Storage currently has no buckets; creating one is a production change needing
   approval). Until decided, Drive + chat upload is the path.
2. Whether the operator brief template should be a fixed form or free text.
3. Whether findings from this workflow need a distinct `verification` value in
   `source_registry.processing_state`, or whether the finding-level flag is enough.

## Scope guardrail

This workflow is the LMArena path. It is not the "Interphase" concept from the
SIDED/SIDID acronym system, and it does not build an interphase. It moves
evidence from a human's browser into the gateway — nothing more.
