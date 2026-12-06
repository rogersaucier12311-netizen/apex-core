# CANONICAL TOPOLOGY

One table, one answer. Written 2026-12-06 because the corpus describes
**four** system topologies and the repository implemented pieces of all
four without ever saying which one is the system (audit §5.1).

Read this before adding a module named after a stage. If a name below is
marked NOT IMPLEMENTED, then code for it does not exist and adding it is a
new decision, not a restoration.

---

## 1. The four descriptions

| # | Name | Source | What it describes | Repo status |
|---|---|---|---|---|
| A | **TRILADDERAL** | `TRILADDERAL SYSTEM ARCHITECTURE…pdf.zst` (×6 nested) | VIVO router, topology ladder L3→L1000, algorithm ladder `U^x`, acronym ladder | `acls/` implements the **level registry** only |
| B | **Deebo Cluster** | `Building the Deebo Cluster Master Bible.pdf.zst` (×5) | 4 tiers: master DAG node → llama.cpp RPC workers → Termux/PRoot Ollama edge → RP2040 telemetry. `MASTER CONTINUITY v14.3` | NOT IMPLEMENTED |
| C | **Ghost Protocol** | `THE MASTER BIBLE INTEGRATED MASTER BUILD.pdf.zst` (×6) | Disposable Dell 3080 worker, phone as control node, four external drives, re-image per job | NOT IMPLEMENTED |
| D | **CONTINUITY MANIFEST v2.0** | `CONTINUITY_MANIFEST.txt` | 7 stages HYDRA→ORACLE→NEXUS→SENTINEL→FORGE→STRIKE→VAULT, tied to **real resale margin math** | NOT IMPLEMENTED |

They do not contradict each other on code, because none of B, C, or D
reached code. The conflict was purely documentary: three files each claiming
to describe "the" architecture.

## 2. The ruling

**A is the only topology that touches code, and it is a vocabulary, not a
machine.** `acls/registry.py` registers levels and refuses to invent
expansions. It records `STATUS_OWNER_CONFIRMED / ATTESTED / UNRESOLVED /
FOUNDER_REQUIRED` per level. That discipline — *register what the corpus
says, mark what it does not* — is the model for the rest of this document.

**D is the only topology with real numbers.** Every other description's
performance figures are self-asserted (WP-3 "92% accuracy", WP-2 "99.999%
integrity", C's "zero forensic residue"). D carries actual sold prices, actual
fees, and a sell-through formula:

```
STR  = (Sold / Listings) × 100          # sell-through rate, percent
Days = 30 / (STR / 100)                 # days to clear inventory
```

with real examples:

| Item | Bought | Sold | Net | Note |
|---|---|---|---|---|
| 3DS XL (Majora's Mask) | — | — | **$455** | completed sale |
| Wii RVL-001 | — | — | **$66.09** | completed sale |
| Die-cast lot | — | — | — | **"DO NOT LIST"** — a negative-margin case the manifest itself flags |

Fee schedule used: eBay 13.25%, TCGplayer 10.25%, Mercari 10% + $0.30,
Facebook 0–5%.

**B and C are not adopted.** B's only actionable content is the RPC security
mandate, now in `SECURITY.md` §4. C's only actionable content is the erasure
procedure, now `SECURITY.md` §5, and its "wipe" claim is retracted there.

**FOUNDER DECISION:** whether D's seven stages become the system's stage
vocabulary — which is the only one of the four backed by a P&L — or whether
the stage names stay unclaimed. This document does not decide it. If D is
adopted, the names below become the canonical stage list and every other
stage vocabulary in the corpus is retired.

## 3. Stage vocabulary status

### D — CONTINUITY MANIFEST v2.0 (proposed, NOT IMPLEMENTED)

| Stage | Role in the manifest | Code |
|---|---|---|
| HYDRA | sourcing / intake of goods and leads | none |
| ORACLE | valuation and pricing | none |
| NEXUS | listing / channel routing | none |
| SENTINEL | risk and fraud checks | name collides with `calibration/sentinel.py`, which is a **scorer calibrator**, not this stage |
| FORGE | refurbishment / preparation | none |
| STRIKE | sale execution | none |
| VAULT | proceeds, fees, bookkeeping | none |

The manifest classes each as physical / service / hybrid. Nothing in the repo
implements any of them, and `xovei_scoring.BUCKETS` names 18 buckets with no
matching modules — the same gap in a different vocabulary.

### A — TRILADDERAL levels (implemented as a registry)

`acls/registry.py` is authoritative for level names and status. Do not
duplicate that table here; it changes when the owner confirms a level.

## 4. What is real today

Only two things in this repository do work that the corpus describes:

1. **`extractor/`** — turns a corpus file into atoms, with content-addressed
   IDs and a producer-boundary quality gate. This is the machine-readable
   half of "inventory the corpus".
2. **`revenue/gig_hunter/`** (promoted from `proof-of-work`) — finds and
   scores freelance work, tracks bids, drafts proposals. This is the only
   component with a path to money that does not depend on a market thesis.

Everything else is either infrastructure for those two (ledger, routing,
calibration, intake safety) or an unimplemented description.

## 5. The rule this document exists to enforce

> A stage name may appear as a module only when the module does something.
> A topology may be called canonical only when it has numbers.

Four topologies, one implemented vocabulary, one with real margin math, two
retained solely for their security content. That is the honest state.
