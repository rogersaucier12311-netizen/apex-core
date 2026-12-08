"""AGIOS asset registry, capability profiler, and continuity triggers.

W6, Dec 8, 2026 — P0 task: "Implement continuity-triggered asset
activation, capability profiling, and per-task best-fit asset research"
(new Dec 8 P0 in the Supabase CONTINUITY workstream).

Requirement source (owner's stated requirement, NOT an approved spec):
Supabase continuity events 94/95 (Dec 8, 2026): capability-based asset
selection per task. The Supabase operating directive v2.0 artifact is
still DRAFT — it is cited here as draft requirement input only, never
as an approved decision.

What this package is: a registry of assets with capability profiles,
a profiler that scores an asset against a task's required capabilities,
continuity-event triggers that propose activation, and a best-fit
research function. It is a registry + profiler + proposal engine.
It is NOT an executor, it does NOT auto-activate assets, and a
best-fit result is a proposal for a human or a gated loop — not an
authorization. A best-fit score never grants permission (same rule as
the XOVEI scorer: a score is advisory only).

Stdlib only. No network calls. No Supabase access. No writes outside
its own SQLite file.
"""

from . import profiler, registry, triggers

__all__ = ["profiler", "registry", "triggers"]
