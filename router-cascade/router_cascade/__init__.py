"""Router cascade (piece A) — cascade routing, BM25 bucketing, reliability.

Staged under ``~/workspace/github-apex-core/router-cascade/``. NOT pushed.

Stdlib only. Imports the XOVEI scorer from ``../xovei-router/`` (read-only;
never modified here) and nothing from ``handoff-core/`` at runtime — the
ledger below mirrors the Handoff Core event shape so its events can be
replayed into the core ledger later, but this module stays runnable on its
own (see ``ledger.py`` for why).

Modules:
  ledger    — hash-chained append-only JSONL event log (core event shape)
  health    — per-candidate health table + circuit breaker (SQLite)
  verifiers — stdlib output verifiers (schema / confidence / non-empty /
              forbidden-pattern) used by the cascade
  bucketing — BM25 bucketing over seeded exemplar phrases (SQLite FTS5),
              0.7*bm25_norm + 0.3*keyword_hit, keyword path as fallback
  cascade   — the cascade runner: cheapest eligible first, verify, escalate
              only on rejection, max depth, total deadline, one failover
  cli       — small command line (route-atom, health, verify-log, demo)
"""

from router_cascade import bucketing, cascade, health, ledger, verifiers

__all__ = ["bucketing", "cascade", "health", "ledger", "verifiers"]

MODULE_VERSION = "router-cascade/1.0"
