# assets — asset registry, capability profiler, continuity triggers

W6, Dec 8, 2026. Implements the new Dec 8 P0 task: *"Implement
continuity-triggered asset activation, capability profiling, and
per-task best-fit asset research"* (Supabase CONTINUITY workstream).

## What it is

A registry of assets with capability profiles, a profiler that scores
an asset against a task's required capabilities, continuity-event
triggers that propose activation, and a best-fit research function.
Stdlib only, local SQLite only, no network calls, no Supabase access.

Requirement source (owner's stated requirement, NOT an approved spec):
Supabase continuity events 94/95 (Dec 8, 2026) — capability-based
asset selection per task. The Supabase operating directive v2.0
artifact is still **DRAFT** and is cited here as draft requirement
input only, never as an approved decision.

## What it is NOT

* **Not an executor.** Nothing here runs an asset, calls a model, or
  touches a network. It researches and proposes.
* **It does not auto-activate assets.** `triggers.evaluate` returns
  proposals only. Activation is a separate, explicit
  `activate(proposal, actor)` call, and activation without a proposal
  is refused.
* **Best-fit is a proposal, not an authorization.** A fit score never
  grants permission — same rule as the XOVEI scorer. A human or a
  gated loop decides; this module only ranks and records.
* **It does not invent capabilities.** An asset declares only what is
  in its capability list. Missing a required capability (or declaring
  it below the required minimum) is a hard fail for that asset, not a
  soft penalty, and the asset is never ranked.

## Files

| File | Contents |
| --- | --- |
| `registry.py` | `Registry` — SQLite store (schema `assets-1`): assets, proposals, activations. CRUD, health/circuit breaker, proposal + activation storage. |
| `profiler.py` | `profile_fit(asset, requirements)` and `best_fit(registry, task)`. Ranking implemented directly here (see below). |
| `triggers.py` | Rule table + `evaluate(events, registry)` + `activate(registry, proposal_id, actor)`. |
| `cli.py` | `register`, `list`, `profile`, `best-fit`, `triggers`, `activate`, `heartbeat`. |
| `tests/test_assets.py` | 40 tests, temp registry files, time controlled by `now_ms` injection. |

## Asset model

```
id, name, kind (router/executor/verifier/researcher/tool),
capabilities: [{capability, level 0..1}] (JSON),
cost: cost_value + cost_unit (per-use figure, optional),
health: last_ok_at_ms, consecutive_failures,
        circuit_state (closed/open/half-open),
status: active/standby/retired
```

New assets start in `standby` — registration alone never makes an
asset eligible for best-fit. Only `active` assets are ranked.

**Circuit breaker** (mirrors `router-cascade/router_cascade/health.py`,
same corpus source — Circuit Breaker atom `atom_b0a6de309c024d77`):
5 consecutive failures open the circuit; after a 60 s cooldown it
moves to half-open and one probe is allowed; probe success closes it,
probe failure re-opens it. A circuit-open asset is never ranked
best-fit while open. Heartbeats via `record_heartbeat(asset_id, ok)`.

## Profiler

`profile_fit` returns a fit score 0..1 (weighted mean of the declared
levels of the met requirements) with per-capability reasons. A
requirement the asset does not meet scores 0 for that capability and
sets `hard_fail` — the asset is excluded from ranking entirely.

`best_fit` ranks eligible assets by **fit descending, then health
(closed before half-open), then cost ascending (unknown cost last),
then asset id**. It ABSTAINS (empty ranking + reason) when no active,
healthy asset meets every required capability at its minimum level.
ABSTAIN is a research outcome, not an error.

### Relationship to the XOVEI scorer — ranking implemented directly

The ranking is implemented directly in `profiler.py`; the XOVEI
scorer (`xovei-router/xovei_scoring.py`, XOVEI Router Score v1.0,
balanced profile) is reused as an **advisory cross-check only**, never
for ordering. The mapping is lossy and the code says so:

* The XOVEI score weights `capability_match` at 0.35 — an asset could
  score ≥ 0.65 (ROUTE_PROPOSAL) while missing a required capability
  outright, because the other factors compensate. That breaks the
  hard-fail rule, which is the point of this profiler.
* The XOVEI scorer hard-gates on `dependencies_ready` and
  `policy_allowed`. The registry carries no dependency or policy data,
  so either every asset would gate to ABSTAIN, or the gate would be
  passed on an assumption with no evidence behind it.
* The XOVEI scorer has a `risk` factor and a risk-quarantine gate;
  the registry carries no risk data for an asset.

`advisory_xovei_score` maps an asset's fit to the scorer's
`capability_match`, passes real health / availability / track record
(success rate from the asset's own call totals, neutral when never
called) through, and records every assumption it must make (neutral
performance, neutral risk, dependencies and policy assumed
ready/allowed) in an `assumptions` list on the record. Each ranked
entry carries its advisory record as `xovei_advisory`. A test
(`test_ranking_is_by_fit_not_by_xovei_score`) constructs a case where
the advisory XOVEI score and the fit score disagree on order, and
asserts the ranking follows fit.

## Trigger rule table

| Event kind | Proposes |
| --- | --- |
| `task_ready` | Best-fit asset for the task in the payload (`task_id` + `requirements`). ABSTAIN → unmatched, no proposal. |
| `checkpoint_created` | A review asset: active, healthy verifier/researcher declaring capability `review` (highest review level wins). |
| `needs_review_escalated` | A human-review asset: declares capability `human_review` at ≥ 0.5. If none is registered, the event is unmatched with an explicit note — escalate to a human outside this module; a human-review asset is never invented. |
| `asset_unhealthy` | A replacement: best-fit for the same task when the payload carries `task_id` + `requirements` (excluding the failed asset), else the healthiest active asset of the same kind with the most overlapping capabilities. |

Events with no rule, or rules whose conditions cannot be met, land in
`unmatched` with a reason — visible, not silent. Every proposal is
stored in the registry DB and carries its triggering event id.

`activate` refuses when: the proposal does not exist, it was already
activated, the asset is retired, or the asset's circuit is open.
On success it records the activation row (proposal, asset, task,
actor, timestamp) and marks the proposal activated.

## CLI

Run from the repo root (`~/workspace/github-apex-core`):

```sh
python3 -m assets.cli --db assets/state/assets.db register \
    --id meta-muse --name "Meta Muse" --kind researcher \
    --capabilities '[{"capability": "research", "level": 0.9}]' \
    --status active
python3 -m assets.cli list [--status active] [--kind researcher]
python3 -m assets.cli profile <asset-id> --task task.json
python3 -m assets.cli best-fit --task task.json
python3 -m assets.cli triggers --events events.jsonl
python3 -m assets.cli activate --proposal <id> --actor <name>
python3 -m assets.cli heartbeat <asset-id> --ok | --fail
```

`task.json`: `{"task_id": "...", "requirements": [{"capability",
"min_level", "weight"}, ...]}`. `events.jsonl`: one event per line,
`{"id": "...", "kind": "task_ready", "payload": {...}}`. All commands
print JSON to stdout; errors print `{"error": ...}` to stderr and
exit 1. Default DB is `assets/state/assets.db` (created on demand;
the directory is in the repo, the file is local state, not committed).

## Tests

```sh
cd ~/workspace/github-apex-core
python3 -m unittest discover -s assets/tests -v
```

**40/40 pass.** Coverage: CRUD + schema version; fit scoring (full
match, weighted partial, hard-fail on missing capability and on
below-minimum level); best-fit ranking order (including a case where
the ranking follows fit, not the advisory XOVEI score), cost
tie-breaking, and both ABSTAIN cases; circuit opens after 5 failures,
half-open probe after the 60 s cooldown, probe-failure re-open, and
exclusion of an open-circuit asset from best-fit; trigger evaluation
for all four rules (proposals carry triggering event ids) plus
unknown-kind and no-matching-asset unmatched cases; activate
without a proposal refused, double activation refused, retired and
open-circuit activation refused, and successful activation recording
its row.
