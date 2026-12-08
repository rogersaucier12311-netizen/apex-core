"""AGIOS Multi-Agent Continuity Gateway (AMACG) — foundation package.

Local, stdlib-only foundation for the gateway on Supabase project
AGIOS-CONTINUITY-CORE. This package is the LOCAL mirror + verifier
layer; it makes no network calls and never touches the live project.

Subpackages:
    amacg.mirror    SQLite mirror of the 6 live ``agios`` tables + seed.
    amacg.gateway   Integrity verifiers, agent registry, audit log.
    amacg.canonical Shared canonical-JSON / SHA-256 helpers.

The full gateway API operations (authenticated multi-agent read/write
against the live continuity mechanism) are NOT built yet; see
``amacg/README.md``.
"""

__version__ = "0.1.0"
