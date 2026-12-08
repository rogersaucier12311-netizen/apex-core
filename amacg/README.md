# AMACG — AGIOS Multi-Agent Continuity Gateway (foundation, v0.1.0)

Local, stdlib-only Python foundation for the gateway on Supabase
project **AGIOS-CONTINUITY-CORE** (ref `fvdwdwpdlmicqdrxmijd`,
`agios` schema). The gateway's purpose: let Meta Muse and other
approved AI assets access and contribute to the same continuity
mechanism (workstreams, tasks, hash-chained events, checkpoints,
source and artifact registries) that currently lives in that
project under deny-all RLS.

**Scope guardrail:** this is the gateway assignment. It is NOT the
"Interphase" concept from the SIDED/SIDID acronym system — that is
a separate concept in Roger's corpus. Do not reframe or merge this
gateway into it. (Repo rule: `~/workspace/github-apex-core/AGENTS.md`,
"AMACG — the gateway assignment, and the interphase detour".)

**Status: foundation only — tested local code, NOT a working
gateway.** The mirror, verifiers, registry, and audit log below
are implemented and tested. The full gateway API operations
(authenticated multi-agent read/write against the live continuity
mechanism) are NOT built yet — see "What is NOT yet built".

## What this tree is

```
amacg/
  README.md            — this file
  canonical.py         — canonical JSON + SHA-256 helpers (one definition
                         point for every hash in the tree)
  mirror/
    schema.sql         — SQLite DDL mirroring the 6 live `agios` tables
    seed.py            — seeds the mirror with TEST-ONLY fixture data
  gateway/
    integrity.py       — verify_event_chain / verify_checkpoint_chain /
                         verify_references (read-only)
    registry.py        — agent registry + default-deny permissions
    audit.py           — hash-chained, append-only gateway audit log
  tests/
    test_mirror.py     — schema + seed content + seed idempotency
    test_integrity.py  — verifiers on good and tampered chains
    test_registry.py   — register/revoke/permissions, default deny
    test_audit.py      — audit chaining + tamper detection
```

Conventions reused from the repo's existing code: canonical JSON
(`json.dumps(..., sort_keys=True, separators=(",", ":"))`, same as
`handoff-core/agios/util.py`), `GENESIS` as the first-link previous
hash, and single-writer discipline (`BEGIN IMMEDIATE` on append).

## How to run the tests

From `~/workspace/github-apex-core/`:

```sh
python3 -m unittest discover -s amacg/tests -v
```

No build step, no dependencies beyond Python 3 stdlib, no network.
To seed a local mirror file by hand:

```sh
python3 -m amacg.mirror.seed amacg/mirror.db
```

## The TEST-ONLY hash rule

**Every hash in the seed data is a local test fixture, NOT a live
Supabase value.** `amacg/mirror/seed.py` computes `event_hash`,
`previous_event_hash`, `integrity_hash`, `sha256`, and `content_hash`
locally over the seeded fixture content. The live project's real
hashes were not part of the Dec 7, 2026 read-only review and are
not reproduced anywhere here. Never present a seeded hash as a
live value, never compare a seeded hash against a live one, and
never write a seeded hash back to the live project.

Seed provenance (Dec 7, 2026 read-only review — the only values
seeded): the 8 workstream ids/statuses (7 `active`, WORKFORCE
`planned`); checkpoints v1.0 "AGIOS CONTINUITY ACTIVATION
CHECKPOINT" and v1.4 "AGIOS UNIVERSAL CONTINUITY AND PORTABLE
HANDOFF STANDARD"; event sequence numbers 1–5; the 3 named
sources; the 3 named artifacts. Columns the review did not cover
are seeded NULL / `{}` / `[]` on purpose — a NULL here means
"not in the read", never a guess. In particular:

- Event titles for sequence 1–5 were **not** in the read, so seeded
  events have NULL titles rather than invented ones.
- The v1.4 supersede link is NULL: v1.4 supersedes v1.3 live, but
  v1.3's id was not in the read, so no link is invented.
- No tasks are seeded (none of the 31 live tasks were named in the
  read); no events 6–82, checkpoints v1.1–v1.3, or the other
  sources/artifacts.
- Known anchors from the assignment itself — continuity event 97
  (`6746a6bb-4598-46c2-8855-578f1d74e271`) and task
  `e78eb9cb-a875-4d37-8e44-90c0b6cea660` — are **not** seeded,
  because their titles/payloads were not in the read. The event-97
  / task records were not retrieved during this foundation task
  (no live-project access in this task); if a later read of those
  records directs otherwise, that is a flagged deviation for the
  coordinator, not a silent change.

## Canonicalization (what the hashes commit to)

Event hash, for a row at sequence_no `n` with predecessor hash `P`
(`"GENESIS"` when n == 1):

```
content = {sequence_no, occurred_at, recorded_at, event_type,
           workstream_id, title, summary,
           payload / source_refs / provenance (parsed JSON)}
event_hash = sha256_hex(canonical_json({**content,
                                        "previous_event_hash": P}))
```

The audit log uses the same shape over its own entry fields.
Checkpoint integrity hashes cover the checkpoint's own fields
including its supersede link. Full definitions:
`amacg/canonical.py`; verifiers: `amacg/gateway/integrity.py`,
`amacg/gateway/audit.py`.

## What is NOT yet built

- The full gateway API operations (authenticated multi-agent
  read/write against the live continuity mechanism) — next
  implementation wave, reconciled with `docs/DESIGN_2026-12-08.md`.
- Any Supabase client, network code, auth, or RLS changes. This
  tree makes no network calls and never touches the live project.
- A live-data import (read-only, owner-approved) that would replace
  the TEST-ONLY seed with real rows and real hashes. The verifiers
  are written to work identically on such a mirror.
- The design doc and roadmap (separate workers; not in this tree).

## Rules this tree follows

- Stdlib-only Python 3; no secrets anywhere; no live writes.
- Verifiers never mutate; `check_permission` fails closed
  (default deny, unknown/revoked agent denied, missing tables deny).
- Never overwrite an existing `continuity.db`; append-only ledgers.
- Planned vs completed stays distinct: this is tested foundation
  code, not a working gateway and not V1.
