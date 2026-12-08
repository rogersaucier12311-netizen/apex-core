"""AGIOS workforce generation — capacity-gated worker generation.

Batch 2, WF2-02, Dec 8, 2026. Generates workers of an existing spec
role from a template, records them in a registry, and gates every
generation on a hardware profile (see ``workforce.capacity``).

What this package is: templates (one per role, generated from the
role definition in the standing workforce spec §2), a worker
registry (workers + audit + generation refusals), a capacity gate
(consumes ``hardware_profile.json`` — it does NOT write the
profiler), and generation/activation/deactivation. It is a
generation + registry mechanism. It is NOT a worker runner, NOT a
deployment, and NOT the hardware profiler (a parallel worker's
deliverable).

Stdlib only. No network calls. No Supabase access. No writes
outside its own SQLite file (plus reading the profile file).
"""

from . import capacity, generator, registry, roles, templates

__all__ = ["capacity", "generator", "registry", "roles", "templates"]
