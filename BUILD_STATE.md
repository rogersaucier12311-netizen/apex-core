# AGIOS Build State

## Confirmed working
- Ubuntu WSL is installed and operational.
- Windows-host Ollama is reachable from WSL at http://172.30.0.1:11434.
- Available Lenovo models:
  - qwen2.5:7b
  - qwen2.5-coder:7b
  - gemma4:12b
- `ollama_healthcheck.py` verifies model availability.
- Aider 0.86.2 is installed and can reach Qwen Coder.

## Current rules
- Do not commit secrets, `.env` files, models, raw archives, databases, logs, or generated artifacts.
- Do not push to GitHub without explicit approval and a secret scan.
- Aider may inspect files and create new Markdown documentation only.
- Aider may not edit existing code, run shell commands, commit, push, install packages, use Docker, or call external services.
- Docker Desktop is installed but its WSL proxy integration is currently unresolved.
- The security rules in `SECURITY.md` are binding on code in this repo.
- **Revenue scope is closed for three legs.** See "Revenue de-scope" below.

## Revenue de-scope (ruling, 2026-12-06)

The `AGIOS/AUM Master System Export` proposes three revenue legs. None is
an engineering target. This is a ruling, not a preference, and it exists so
the work stops reappearing in plans that never touch code.

| Leg | Ruling | Why |
|---|---|---|
| DeFi flash loans (Furucombo, Aave) | **Out of scope. Do not build.** | Regulated activity requiring capital, custody, and a legal entity. An unauthenticated router plus borrowed capital is a loss generator, not a revenue line. |
| Forex carry at **500:1** leverage | **Out of scope. Do not build.** | At 500:1 a 0.2% adverse move is total loss. This is not a strategy, it is a way to lose the deposit. Regulated. |
| Cross-border gift-card arbitrage (Paxful) | **Out of scope. Do not build.** | Thin margin, counterparty and money-transmission exposure, and it depends on a third party's terms of service that change without notice. |

What **is** in scope for revenue, in order:

1. **`revenue/gig_hunter/`** — freelance work: find, score, track, draft.
   Real listings, real budgets, a person decides. This is the only leg with
   a paying counterparty per unit of work.
2. **Resale of sourced goods**, *if* the CONTINUITY MANIFEST's margin math
   is adopted (`docs/CANONICAL_TOPOLOGY.md` §2). The manifest contains real
   completed sales with real fees, which is more evidence than any of the
   three legs above.

Anything that needs borrowed capital, leverage, or a token is out. If a
future plan requires one of those, it needs a new ruling in this file with
the owner's name on it — not a code change.

## Known gaps (not rules)
- No CI: nothing runs the tests on push, and nothing scans for committed
  secrets. `SHA256SUMS.json` in `handoff-core/` is checked only by
  `handoff-core/tests/test_manifest.py`.
- `/tmp` is a 512 MB tmpfs on this box; large fixtures belong on the
  workspace disk, not in the repo.

## Next phase
Create source-controlled architecture and operational rules documents manually,
then use Aider only to review them before allowing limited new-file creation.
