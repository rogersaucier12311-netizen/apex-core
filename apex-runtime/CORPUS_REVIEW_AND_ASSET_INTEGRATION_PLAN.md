# Apex Corpus Review, Asset Integration & Composite Construction Program

**Program:** APEX-CORPUS-01  
**Status:** Active, staged review; initial inventory is partial.  
**Purpose:** Reconstruct one evidence-backed horizontal Apex/AGIOS build plan from all accessible chatlogs, Library files, project workspaces, repositories, and connected plugins without destroying source history or allowing the review to block implementation.

## 1. Governing principles

1. Review every accessible source category, but report coverage honestly. A search result or file listing is not a full read.
2. Preserve originals. Never delete, overwrite, deduplicate destructively, or rewrite source records during review.
3. Separate artifact existence from implementation status. A specification, generated script, CI pass, deployed service, and independently assessed control are different evidence classes.
4. Every extracted asset carries source lineage, source version/hash, exact locator (file/page/line/chat entry/plugin/tool), extraction method/version, reviewer, and review state.
5. Preserve disagreements and historical versions. Resolve only using explicit authority precedence or reproducible evidence; otherwise retain a conflict record.
6. No automatic promotion from hypothesis to validated asset, no automatic execution, no automatic external publication, and no autonomous approval.
7. Build horizontally. The review must not become a blocker to the active core build. Prioritize assets that unblock control plane, evidence, extraction, graph, continuity, and local-first execution.
8. Treat private source corpus, raw chatlogs, keys, credentials, device topology, and unreleased internal designs as confidential or higher by default. Public derivatives require a separate sanitization and rights review.
9. Connect tools by governed capability contracts; a plugin installation or OAuth grant is not blanket authorization.
10. Secondary assets are derived, versioned artifacts with explicit component membership, transformation recipe, and provenance—not silent merges.

## 2. Source domains and review coverage

| Domain | Source examples | Required review |
|---|---|---|
| Chatlogs | Current conversations, exported transcripts, 02_conversation_index.csv, 03_entries_fulltext.jsonl, chatlog seed/export files | Chronological and reverse-chronological passes; decisions, corrections, requirements, rejected approaches, tasks, evidence and unresolved references |
| Library | PDFs, DOCX, Markdown, TXT, CSV, JSON/JSONL, ZIP/TAR, SQLite/DB, images and code | Metadata inventory, content extraction, page/line coverage, duplicate candidate analysis, source hash where available |
| Projects | ChatGPT project contexts, Notion projects, Asana, Linear, Trello, GitHub repositories, local workspaces | Project charter, assets, tasks, decisions, milestones, dependencies, code status, ownership and access gaps |
| Plugins/connectors | Installed and available ChatGPT apps, MCP servers, local connectors, tool namespaces | Identity, scopes, read/write capabilities, data egress, retention, audit, action reversibility, environment, cost, terms, health and dependency graph |
| Machines/environments | Lenovo, Moto G/Termux, Beelink, WSL2, Syncthing, Tailscale, local databases | Read-only inventory first; version, paths, service state, permissions, resource budget, backups and recovery |
| External evidence | Official standards, vendor documentation, papers, public datasets | Primary sources, publication/version date, license, jurisdiction and claim-specific citations |

## 3. Review state and evidence state

Review state describes how much of the source was inspected:
- unreviewed
- queued
- in_progress
- reviewed_partial
- reviewed_complete
- blocked
- superseded

Evidence state describes what the source supports:
- verified_artifact
- working_but_unverified_in_this_run
- specification
- historical_claim
- candidate_concept
- needs_rights_review
- needs_compliance_review
- needs_build
- blocked_or_missing

Never collapse these two dimensions. A fully reviewed design may still be only a specification.

## 4. Multi-pass extraction procedure

For every substantial source:
1. Register metadata and stable source ID.
2. Compute or retrieve source hash where supported; preserve the original version.
3. Extract document structure, page/line count, embedded assets, and supported metadata.
4. Read the entire source in bounded, overlapping chunks; record each chunk locator and completion.
5. For long chatlogs, perform chronological, reverse-chronological, and quarter-range coverage passes. Reconcile corrections by timestamp and explicit user authority.
6. Extract atomic records: requirement, rule, decision, correction, module, engine, worker, workflow, algorithm, formula, schema, interface, control, risk, test, claim, task, product, research hypothesis, source pointer.
7. Bind each atom to source IDs and exact line/page/chat-entry locators.
8. Detect near-duplicates; group as duplicate candidates until content hashes and semantic differences are verified.
9. Detect contradictions, version drift, orphan dependencies, and unsupported implementation claims.
10. Promote only after independent validation.

## 5. Asset lattice and composition

Canonical composition path:

source → evidence atom → atomic capability → module → engine → subsystem → workflow/service → application/platform

Cross-cutting objects:
- capability contracts;
- worker/tool/environment manifests;
- schemas and data contracts;
- policies and control profiles;
- test and conformance suites;
- provenance/evidence bundles;
- product/service packaging;
- documentation/training assets.

A secondary structured asset must contain:
- stable composite ID and version;
- purpose and intended consumers;
- member asset IDs and exact source versions;
- dependency and interface contracts;
- transformation/assembly recipe and tool version;
- source-to-output lineage;
- retained conflicts and unresolved assumptions;
- test/validation evidence;
- classification and rights inheritance;
- owner and approval state;
- rollback/supersession relationship.

A composite inherits the strictest classification, rights restriction, and compliance gate of its members unless a documented declassification or rights-clearing process says otherwise.

## 6. Integration rules

- AGIOS canonical control plane (Supabase through AMACG): authority for canonical task state, worker admission, routing decisions, approvals, and system policy. ALAR's SQLite control plane is a local execution queue/cache; it must retain canonical task references and must not become a competing task ledger.
- Atomic library: source-preserving canonical atoms; never overwrite originals.
- AAGE: typed capability/module/worker/connector graph; only evidence-backed edges.
- AVG-C / semantic graph: hypotheses and semantic associations, clearly separated from verified typed dependencies.
- RCD: discovers missing capability hypotheses and research pathways; no self-authorized execution.
- AMACG/CIPS: continuity ordering and tamper-evident event/checkpoint mechanisms; no write integration until authenticated append gateway, CIPS-001 controls, restore/conformance tests, and owner review are complete.
- SQLite: local transactional state and rebuildable projections; not a substitute for signed cross-store continuity.
- Supabase: structured task/registry/control-plane data only through explicit schemas and reviewed migrations.
- GitHub: code and sanitized, reviewable specifications; not a raw chatlog or secret warehouse.
- Dropbox/Drive/Notion: artifact/document replicas or human-facing projections with defined authority and reconciliation rules.
- Plugins: capability providers, never system authority. Each connector gets a manifest and a permission boundary.

## 7. Plugin capability review rubric

For every installed or candidate app record:
- plugin ID, canonical name, installed/connected/disabled status;
- tool names and actions actually exposed;
- read/write/delete/send/publish/deploy/payment/account/security capabilities;
- OAuth scopes and current permission mode, if inspectable;
- user identity and connected workspace;
- data classifications permitted;
- network destinations and third-party processors;
- retention, training, export and deletion terms;
- rate limits, cost, availability, regional constraints;
- audit/event availability and idempotency;
- least-privilege role, sandbox and human approval requirements;
- dependencies, overlaps and alternative providers;
- test status, failure modes, rollback and decommission plan.

Do not call a plugin connected merely because it is in the catalog or has installed status. Distinguish installed, enabled, authenticated, permission-granted, reachable, and verified-working.

## 8. Prioritization

P0: identity/authority, task state, audit, policy, environment admission, approvals, outbox, evidence/provenance, continuity integrity.  
P1: source inventory, atomic extraction, canonical registry, AAGE graph, local worker supervisor, OS-enforced sandbox.  
P2: RCD research lifecycle, connector broker, model routing, multi-device continuity, UI/dashboard, test harness.  
P3: vertical apps, commercial packaging, monetization, education, advanced R&D branches.

P0/P1 implementation proceeds while corpus review continues in parallel. Source batches are prioritized by whether they unlock or invalidate these workstreams.

## 9. Coverage reporting

Every progress report must include:
- total discovered sources and source domains;
- metadata-only vs partially vs fully reviewed counts;
- exact files/records/pages/lines covered;
- remaining source ranges and pagination state;
- inaccessible or unindexed connectors;
- duplicate candidates vs verified duplicates;
- new assets and composites registered;
- unresolved contradictions and risks;
- build items unlocked, blocked, or superseded.

No complete review claim is permitted without a reconciled source manifest and coverage evidence.

## 10. Immediate review batches

Batch A — canonical build authority and active implementation:
- Apex master doctrine and operating profile;
- AGIOS build roadmap and module registry;
- complete system build/agent-workforce specification;
- master continuity plan and current transfer pack;
- APEX_CANONICAL_CORE.md;
- current apex-core repository, ALAR branch, existing graph/atomic pipeline;
- Supabase task/artifact/continuity schema.

Batch B — chatlog and corpus indices:
- 02_conversation_index.csv;
- 03_entries_fulltext.jsonl;
- 05_memory_index.csv;
- full_corpus_content_manifest.json;
- export_3222206378924507579.md;
- Apex_Chatlog_Export_Available_Material.md;
- source archive/chatlog packs and historical continuity records.

Batch C — platform and worker ecosystem:
- Termux implementation materials;
- ApexCoworkWatcher;
- VEVO language/shell pack;
- file ingestor/watcher/approval CLI/skill tree scripts;
- local model, Aider, Ollama, Codex, MCP, GitHub Actions and remote-control materials.

Batch D — graph, algorithms, data and continuity:
- AAGE/AVG-C/RCD;
- XOVEI/VEVO/VIVO;
- Tri-Ladderal topology;
- atom schemas and extraction pipeline;
- graph persistence and canonical-store parity;
- AMACG/CIPS and five-store continuity.

Batch E — business and vertical assets:
- Lane A infrastructure;
- Lane B commercial/revenue;
- appraisal/resale/arbitrage;
- Skin Signal, AssetProof, OMCAS, CardBrain, Lane B Wealth Academy, BenchCheck;
- additional monetizable assets, education, content and service concepts.

Batch F — plugin/project capability map:
- installed ChatGPT apps and tool namespaces;
- GitHub repositories;
- Supabase projects/branches/tables/functions;
- Notion workspaces/projects/pages;
- Asana, Linear, Trello, Airtable, Slack, Figma and other connected systems;
- admin-disabled and merely available integrations separately.

## 11. Non-destructive operating contract

Read-only inventory and review can proceed without further confirmation. Creating new draft code, schemas, manifests, tests and private draft documentation in the authorized feature branch is permitted. Do not merge, deploy, publish, delete, overwrite original source files, enable/install plugins, change OAuth scopes, send external communications, spend money, or mutate production/canonical continuity stores without a distinct explicit authorization and applicable safeguards.
