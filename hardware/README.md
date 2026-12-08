# hardware/ — hardware audit + optimizer (WF2-03, Batch 2)

**Status:** IMPLEMENTED, staged. Tests: `python3 -m unittest discover -s tests`
— **46/46 pass** (run Dec 8, 2026, on the VM; re-run by checkers).

**Read-only audit first; the optimizer PROPOSES changes only. Nothing in
this package applies a change to any machine.** A separate review
mechanism gates any change. No hardware change was applied in this
batch, and none is permitted by it.

## What it is

The mechanism that checks and audits the hardware, reports what it can
handle, and proposes optimizations — for the AGIOS persistent-worker
host (worker-A research §Q1: the Lenovo IdeaCentre AIO 520-22IKU,
Windows 10, 16 GB RAM, supervised by Windows Task Scheduler; the Moto
G 2026 phone as the secondary host).

* `audit.py` — collects host capabilities (OS, CPU model/cores, RAM
  total/free, disk total/free per volume, network interfaces, Python
  version, available tools) and writes `hardware_profile.json`.
  Runs on Windows and degrades honestly on Android/Termux: anything
  it cannot read is reported as unavailable, never invented.
* `optimizer.py` — takes a profile + a task description and produces
  structured change proposals (`status` always `"proposed"`, each with
  a rollback). Deterministic, rule-based; no model, no network.
* `research_hook.py` — gives the optimizer access to the RRE
  (`rre/`, Recursive Research Engine v2.0): given an optimization
  question it stages an RRE run (plan + empty checklist state). It
  never fabricates findings. If RRE cannot be imported on the host,
  it records a *staged RRE request* (JSON + exact CLI command) instead
  of faking a result.
* `RUNBOOK_2026-12-08.md` — exact commands to run the audit on the
  Lenovo (Windows) and on the Moto G (Termux), and how to get the
  profile back to the workforce.

## The workers_max derivation rule

One worker costs **0.5 GB RAM** and **0.25 CPU core** (four workers
per core at most). The host keeps **2.0 GB** reserved for the OS, the
gateway, and daily use. The total is capped at **16** (policy cap, so
a large machine does not get an unbounded count from a formula that
knows nothing about the gateway's single-writer serialization):

```
workers_max = max(0, min(floor(max(0, memory_gb - 2.0) / 0.5),
                         floor(cpu_cores / 0.25), 16))
```

Recorded in `audit.py` (`DERIVATION_RULE`, `derive_workers_max`) and
in the profile's `notes`. The ceiling is a capacity gate, not a
recommendation to run that many workers. Example: the Lenovo shape
(16 GB, 6 cores) → min(28, 24, 16) = **16**. A 4 GB / 2-core host →
min(4, 8, 16) = **4**. A host under the 2 GB reserve → **0**.

The per-worker cost (0.5 GB / 0.25 core) is an estimate, stated in the
profile as `worker_cost_estimate`. It is NOT measured: no worker has
been profiled on the real host yet. Recalibrate it from real worker
runs (assets profiler pattern, `assets/profiler.py` — reused as the
pattern for capability-fit thinking, not rebuilt).

## hardware_profile.json schema (EXACT — do not change)

A parallel worker's capacity gate consumes this file. Keys, in order:
`host`, `os`, `cpu`, `cpu_cores`, `memory_gb`, `disk_free_gb`,
`workers_max`, `worker_cost_estimate` (`memory_gb`, `cpu_share`),
`generated_at` (ISO-8601), `source` (`"hardware_audit"`), `notes`
(list of strings). `disk_free_gb` is the free space on the primary
volume (system drive on Windows, `/` elsewhere). If a required
measurement cannot be read, `build_profile` raises instead of writing
a profile with an invented value. The CPU model string is the one
exception: it is informational only (the capacity gate needs cores,
RAM, and disk — not the model name), so an unreadable model is
recorded as `cpu: "unavailable"` with a note in `notes`, and the
profile is still written. This is the Termux/Android case: the phone
may not expose a CPU model string, and that must not abort the audit.

## Usage

From the repo root (`github-apex-core/`):

```bash
# Audit this host (on the Lenovo / phone — see the runbook)
python3 -m hardware.audit --out hardware_profile.json

# Optimize for a task, staging RRE research for one question
python3 -m hardware.optimizer --profile hardware_profile.json \
    --task "Run the bootstrap review loop daily." \
    --research-question "How to schedule persistent workers on Windows 10 with Task Scheduler?" \
    --state-dir ./rre-runs --out proposals.json

# Stage an RRE run directly
python3 -m hardware.research_hook --question "..." --state-dir ./rre-runs
```

Then work the staged RRE run with the RRE CLI (`rre check` to add
findings, `rre report` to write the report) — the hook stages the run,
it does not perform the research.

## What the audit cannot measure from this VM

This code runs on a Linux VM, not on the Lenovo or the phone. Running
it here measures the VM (e.g. an AMD EPYC CPU, ~7.8 GB RAM) — those
numbers are **not** Lenovo/phone measurements and must never be
reported as such. What can only be measured on the real hosts:

* Lenovo CPU model/cores, RAM, disk, and whether Task Scheduler /
  NSSM / WSL / Docker preconditions hold (Windows edition/build,
  BIOS virtualization — unverified, per worker-A §Q1.2(c)).
* Phone RAM/CPU under Termux and whether `termux-job-scheduler` is
  present.
* Real per-worker memory/CPU cost (the 0.5 GB / 0.25 core estimate
  is unmeasured until a worker runs on the host).

The four untested laptops (Dell XPS 14z, Sony VAIO PCG-61112L, HP
Pavilion DV6000, ASUS ROG with no display) and the Corsair tower
(ASRock Z490 / i3-10105T, motherboard may be broken) are not audited
by this tool until they are powered on and the audit is run on them
— the tool audits the host it runs on, nothing else.

## Tests

`tests/test_audit.py` (24 tests): workers_max rule incl. boundaries
and cap, profile schema conformance (exact keys/types), missing
measurement → error, unreadable CPU model → `"unavailable"`
placeholder with a note (profile still written), write round-trip,
invalid profile refused.
`tests/test_optimizer.py` (22 tests): proposal schema + status always
`"proposed"`, deterministic IDs, conditional rules (disk/memory/CPU
low, Windows vs Termux scheduling, Ollama deferral), script form
(`python3 hardware/optimizer.py` from the repo root) runs and matches
the `-m` form, RRE hook staged run (real `rre/`, 0 findings recorded)
and staged request (RRE unavailable), research record attached to proposals.

All tests use fixtures; no test asserts a live host value.

## Not verified

* The audit has NOT been run on the Lenovo or the phone (no access
  from this VM). The runbook is untested on the real hosts until
  Roger runs it.
* The RRE hook stages a run; no RRE research has been performed for
  any optimization question yet (0 findings in every staged state).
* `workers_max` for the real Lenovo is unknown until the audit runs
  there — the 16 figure above is the rule applied to the *assumed*
  16 GB / 6-core shape, not a measurement.
