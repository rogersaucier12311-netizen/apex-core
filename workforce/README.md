# Workforce generation — capacity-gated worker generation

Batch 2, WF2-02, Dec 8, 2026. Status: IMPLEMENTED + TESTED (38/38),
staged only. This package is the mechanism that generates/builds new
workers of an existing role and adds them to the workforce — as
needed AND as the hardware allows (capacity-gated). It is NOT a
worker runner, NOT a deployment, and NOT the hardware profiler.

## What it is

| File | What it does |
|------|--------------|
| `roles.py` | The 14 roles from the standing workforce spec §2 (id, class, lane, inputs, outputs, must-not-touch) + a capability list **derived from each role's own described work** (the spec table lists no capabilities; the derivation is labelled on every template). |
| `templates.py` | One template per role, generated from the role definition (`build_template(role_id)`, `get_template`, `list_templates`). Template version `workforce-template/1.0`. |
| `registry.py` | SQLite-backed `WorkerRegistry` (schema `workforce-1`): `workers` (id, role, template version, status, capabilities, provenance), `worker_audit` (every status change with reason + actor), `generation_refusals` (every refused generation with the gate's reason). |
| `capacity.py` | The capacity gate. Consumes `hardware_profile.json`; validates its exact schema; refuses on absent / stale (> 7 days) / malformed profile, at-capacity, or over-cost. |
| `generator.py` | `generate_worker(role_id, reason, registry, profile_path, triggered_by, now_ms)`; `activate` / `deactivate` / `retire` (each with a recorded reason + audit entry). |
| `tests/test_workforce.py` | 38 tests, temp files only, deterministic injected time. |

Run the tests from the repo root:

```sh
python3 -m unittest discover -s workforce/tests -v
```

## How generation works

1. The role must exist in the spec. An unknown role raises
   `ValueError` — a template is never invented for a role the spec
   does not define.
2. The capacity gate runs against the hardware profile file. The
   gate is the only path to generation: if it refuses, **no worker
   is created** and the refusal is written to the registry's
   refusal record with the gate's reason.
3. On allow, a worker is created from the role's template with a
   sequential per-role id (`<role_id>-<nnn>`, e.g. `W-GW-HTTP-001`),
   status `standby`, the template's capabilities, and provenance
   (`reason` + `triggered_by` — a batch id, event id, or
   coordinator name). Registration alone never activates a worker.

## The capacity gate

The gate consumes a hardware profile file with EXACTLY this schema:

```json
{
  "host": "lenovo-aio",
  "os": "Windows 10",
  "cpu": "Intel Core i5 (example)",
  "cpu_cores": 4,
  "memory_gb": 16,
  "disk_free_gb": 100,
  "workers_max": 20,
  "worker_cost_estimate": {"memory_gb": 1.0, "cpu_share": 0.25},
  "generated_at": "2026-12-08T00:00:00+00:00",
  "source": "hardware_audit",
  "notes": []
}
```

Gate rule — a new worker is generated ONLY if ALL hold:

1. the profile file exists, parses as JSON, and matches the schema
   exactly (`source` must be `"hardware_audit"`);
2. the profile is fresh: `generated_at` is no more than 7 days old
   at generation time (exactly 7 days old is allowed; 7 days + 1
   second is stale);
3. the live-worker count is below `workers_max`;
4. the estimated cost of one more worker fits the remaining
   capacity: remaining memory (`memory_gb` minus live workers ×
   per-worker memory) is at least the per-worker memory estimate,
   and remaining CPU (`cpu_cores` minus live workers × per-worker
   cpu share) is at least the per-worker cpu share.

"Live workers" = every registered worker except retired ones.
Standby, active, and paused workers all count toward capacity,
because they exist and will consume resources when activated.
Retiring a worker frees its capacity.

## What happens when generation is refused

`generate_worker` returns (it does not raise for a gate refusal):

```python
{"decision": "refused", "worker": None, "reason": "<gate reason>",
 "gate": <gate result dict>, "refusal": <stored refusal record>}
```

The refusal is written to `generation_refusals` in the registry DB
(role, reason, full gate detail, trigger, timestamp) — a refusal is
a written record, never silent. No worker row is created. The
caller retries later (e.g. after a fresh hardware audit, after
retiring a worker, or after capacity is added) with a new call; a
refusal is not itself a worker and is never "activated".

Refusal reasons, verbatim:

- `"no hardware profile"` — the file is absent (or no path was
  given). This is correct behaviour, not a bug: without a hardware
  audit there is no evidence the host can handle another worker.
- `"stale hardware profile: ..."` — `generated_at` is over 7 days old.
- `"at capacity: N live workers, workers_max M"`.
- `"over cost: one more worker needs ... memory/CPU ..., only ... remains"`.
- Malformed profile: `"hardware profile unreadable: ..."`,
  `"hardware profile missing field ..."`, wrong `source`, bad
  `generated_at`, or an invalid numeric field — each names the
  problem.

## Activation / deactivation

- `activate(worker_id, reason, registry, actor=None)`:
  `standby`/`paused` → `active`. Refuses a retired worker, an
  already-active worker, or an unknown worker.
- `deactivate(worker_id, reason, registry, actor=None)`:
  `active` → `paused`. Refuses a worker that is not active.
- `retire(worker_id, reason, registry, actor=None)`: any
  non-retired status → `retired`. Terminal: a retired worker is
  never re-activated and no longer counts toward capacity.

Every change requires a non-empty reason and writes an audit entry
(old status, new status, reason, actor, time). Illegal transitions
raise `ValueError` and write nothing.

## Reuse (not rebuild)

- Asset registry / profiler / triggers (`assets/`): the worker
  registry mirrors their patterns (SQLite + WAL + FULL sync,
  `schema_meta` versioning, `now_ms` injection for deterministic
  tests, audit/activation rows, refusal instead of silent action)
  and reuses their conventions; it does not duplicate the asset
  registry itself — workers and assets are different records
  (a worker is a workforce member of a spec role; an asset is a
  registered capability provider).
- Bootstrap asset loop (`bootstrap/asset_loop.py`): the
  orient → research → propose → human-approve → execute shape is
  the pattern this package's generation follows at the registry
  level (generate → standby → explicit activate); the human gate
  itself stays in the bootstrap loop, not here.
- Gateway agent registry (`amacg/gateway/registry.py`): the
  default-deny posture is mirrored — a worker starts in `standby`
  with no eligibility until an explicit `activate`, and a retired
  worker is denied re-activation even if a caller asks.
- Persistent-workers research (§Q1 worker loop, §Q6 review-worker
  capabilities): the loop shape (one tick = orient → discover →
  best-fit → claim → execute → report, idempotent ticks, no silent
  drops) is the design this registry is meant to feed; §Q6's
  review-worker capability minima apply to CHECKERS, not to these
  producer templates, so they are not copied into the templates.

## What is NOT built yet

- **The hardware profiler itself.** This package only *consumes*
  `hardware_profile.json`. The profiler that writes it is a
  parallel worker's deliverable. Until it exists, the gate denies
  every generation with `"no hardware profile"` — by design.
- **A worker runner / live deployment.** Generation records a
  worker; activation records eligibility. No process is spawned,
  no task is executed, no scheduler is configured, nothing runs
  on the Lenovo. The persistent-worker loop (research §Q1,
  `PW-LOOP v0.1`) is a separate design, not implemented here.
- **Gateway wiring.** Workers are not registered as gateway agents
  and hold no gateway permissions; granting any is an owner-gated
  step in the gateway registry, not here.
- **Review-worker generation.** The §Q6 four-step reviewer build
  (register as asset → declare profile → owner grants clearance →
  activate) is a design, not code in this package.

## Constraints honoured

Stdlib-only Python. No secrets. No live Supabase writes, no GitHub
pushes, no production changes. Planned vs completed kept distinct:
this is tested staged code, not a running workforce and not V1.
No owner decision is made or assumed here (role definitions,
capability derivations, and the 7-day staleness window are all
labelled as what they are in the code).
