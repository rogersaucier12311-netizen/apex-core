# Canonical one-store graph adapter contract

Status: implementation candidate in draft PR #1; verification pending.

## Pinned input schema

The adapter currently accepts only schema_meta.schema_version = onestore-1. It requires the canonical atoms, sources, links, entities, atom_entities, and migration_history tables and verifies required columns before reading. Unknown schema versions fail closed; update the adapter and contract tests before supporting a future migration.

## Atom preservation

The adapter carries the base atom contract plus:

- supersedes
- extractor_version
- confidence
- norm_hash
- status
- valid_from / valid_to
- source registry metadata (first_seen, last_seen, atom_count)
- entity mentions and stable entity records
- store schema version, migration history, adapter contract version, and relation-map version

The graph persistence layer serializes the full atom dictionary, including namespaced metadata. The original source SQLite database is opened with mode=ro and PRAGMA query_only=ON; the adapter does not run migrations or write to the source.

## Canonical typed links

Current explicit mapping (agios-one-store-link-map/1):

| Canonical relation | Graph relation |
| --- | --- |
| supersedes | supersedes |
| contradicts | contradicts |
| related | related |
| alias-of | alias-of |
| routes_to | routes_to |

The adapter rejects unmapped relation values and orphan endpoints. Original link timestamps and origin labels are retained in _canonical_links on the source atom. The graph's current edge identity remains the three-tuple (from_atom, to_atom, relation); edge-level provenance is therefore not yet a first-class persisted edge object and remains a follow-on design requirement.

## Source semantics

- SAME_SOURCE is a source-association relation, grouped by the composite identity (source_sha256, source_path). Its deterministic spanning links are sorted by atom ID and do not assert chronology.
- NEXT_IN_SOURCE is a separate directed adjacency relation ordered by (source_offset, atom_id).
- NULL source offsets are preserved exactly and excluded from NEXT_IN_SOURCE; the adapter does not infer position from atom IDs, timestamps, or ingestion order.
- Equal offsets are resolved deterministically by atom ID. A future schema may add a stronger source-span coordinate contract.

## Fail-closed checks

- Required table and column presence.
- Supported schema version.
- PRAGMA foreign_key_check.
- Every atom resolves to its composite source record.
- Every entity mention resolves to an entity.
- Every canonical link resolves to two imported atoms.
- Every canonical relation is explicitly mapped.

## Verification still required

1. Run the complete graph-engine and one-store test suites in a supported Python 3.12 environment.
2. Add explicit tests for equal offsets, multiple source hashes sharing one path, unknown schema versions, and orphan-link quarantine/rejection.
3. Review the relation registry against all relation values present in the production one-store DB before using the adapter against production data.
4. Extend edge provenance with source-span references and explicit timestamps for inferred rules; the current model records assertion type, origin, method/version, evidence fields, nullable confidence, and validation state.
5. Keep graph storage a rebuildable projection; do not change canonical-store or continuity-ledger state through this adapter.
