"""Read-only, schema-aware adapter for the canonical AGIOS one-store SQLite DB.

The adapter preserves lifecycle and extractor metadata, source records, entity
mentions, and canonical typed links. It never mutates the source database.
Unknown link relations, missing required columns, FK violations, and orphan
references fail closed rather than silently dropping data.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from .atoms import InMemoryAtomStore

SUPPORTED_SCHEMA_VERSIONS = {"onestore-1"}
ADAPTER_CONTRACT_VERSION = "agios-graph-one-store-adapter/1"
RELATION_MAP_VERSION = "agios-one-store-link-map/1"

ATOM_COLUMNS = {
    "id", "content", "content_hash", "atom_type", "source_path",
    "source_sha256", "source_offset", "run_id", "extracted_at",
    "defensive", "quality_reason", "supersedes", "extractor_version",
    "confidence", "norm_hash", "status", "valid_from", "valid_to",
}
SOURCE_COLUMNS = {
    "source_sha256", "source_path", "first_seen", "last_seen", "atom_count",
}
LINK_COLUMNS = {"from_atom", "to_atom", "relation", "created_at"}
ENTITY_COLUMNS = {"id", "name", "normalised_name"}
ATOM_ENTITY_COLUMNS = {"atom_id", "entity_id", "mention"}

RELATION_MAP = {
    "supersedes": "supersedes",
    "contradicts": "contradicts",
    "related": "related",
    "alias-of": "alias-of",
    "routes_to": "routes_to",
}


class OneStoreAdapterError(ValueError):
    """The one-store schema or contents cannot be imported without data loss."""


def _columns(conn, table):
    return {row[1] for row in conn.execute("PRAGMA table_info(" + table + ")")}


def _require_columns(conn, table, required):
    present = _columns(conn, table)
    missing = sorted(required - present)
    if missing:
        raise OneStoreAdapterError(
            "%s missing required columns: %s" % (table, ", ".join(missing))
        )


def load_one_store(path):
    """Return (atom_store, canonical_links) from a strictly read-only DB.

    Atom dictionaries retain every canonical lifecycle/extractor field.
    Source and entity metadata are attached under namespaced keys so the
    graph projection can preserve them without changing the atom contract.
    Null source offsets are preserved and intentionally excluded from
    NEXT_IN_SOURCE derivation by the caller.
    """
    db_path = Path(path).resolve()
    if not db_path.is_file():
        raise OneStoreAdapterError("one-store file does not exist: %s" % db_path)

    uri = db_path.as_uri() + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA foreign_keys=ON")
    except sqlite3.Error as exc:
        raise OneStoreAdapterError("cannot open one-store read-only: %s" % exc)

    try:
        for table, required in (
            ("schema_meta", {"key", "value"}),
            ("migration_history", {"version", "applied_at", "from_version",
                                   "method", "source_sha256", "notes"}),
            ("atoms", ATOM_COLUMNS), ("sources", SOURCE_COLUMNS),
            ("links", LINK_COLUMNS), ("entities", ENTITY_COLUMNS),
            ("atom_entities", ATOM_ENTITY_COLUMNS),
        ):
            _require_columns(conn, table, required)

        version_row = conn.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
        if version_row is None:
            raise OneStoreAdapterError("schema_meta has no schema_version")
        schema_version = version_row["value"]
        if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
            raise OneStoreAdapterError(
                "unsupported one-store schema version %r (supported: %s)" %
                (schema_version, ", ".join(sorted(SUPPORTED_SCHEMA_VERSIONS)))
            )
        migration_history = [
            dict(row) for row in conn.execute(
                "SELECT version, applied_at, from_version, method, "
                "source_sha256, notes FROM migration_history "
                "ORDER BY applied_at, version"
            )
        ]
        store_metadata = {
            "schema_version": schema_version,
            "adapter_contract_version": ADAPTER_CONTRACT_VERSION,
            "relation_map_version": RELATION_MAP_VERSION,
            "migration_history": migration_history,
        }

        fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_violations:
            raise OneStoreAdapterError(
                "foreign_key_check found %d violation(s)" % len(fk_violations)
            )

        sources = {
            (r["source_sha256"], r["source_path"]): dict(r)
            for r in conn.execute(
                "SELECT source_sha256, source_path, first_seen, last_seen, "
                "atom_count FROM sources ORDER BY source_sha256, source_path"
            )
        }
        entities = {
            r["id"]: dict(r)
            for r in conn.execute(
                "SELECT id, name, normalised_name FROM entities ORDER BY id"
            )
        }
        mentions = {}
        for row in conn.execute(
            "SELECT atom_id, entity_id, mention FROM atom_entities "
            "ORDER BY atom_id, entity_id, mention"
        ):
            if row["entity_id"] not in entities:
                raise OneStoreAdapterError(
                    "atom_entities references missing entity %s" % row["entity_id"]
                )
            mentions.setdefault(row["atom_id"], []).append({
                "entity": entities[row["entity_id"]],
                "mention": row["mention"],
            })

        store = InMemoryAtomStore()
        atom_ids = set()
        query = (
            "SELECT id, content, content_hash, atom_type, source_path, "
            "source_sha256, source_offset, run_id, extracted_at, defensive, "
            "quality_reason, supersedes, extractor_version, confidence, "
            "norm_hash, status, valid_from, valid_to FROM atoms ORDER BY id"
        )
        for row in conn.execute(query):
            atom = {
                "id": row["id"], "content": row["content"],
                "content_hash": row["content_hash"], "atom_type": row["atom_type"],
                "source_path": row["source_path"],
                "source_sha256": row["source_sha256"],
                "source_offset": row["source_offset"], "run_id": row["run_id"],
                "extracted_at": row["extracted_at"],
                "quality": {"defensive": bool(row["defensive"]),
                            "reason": row["quality_reason"]},
                "supersedes": row["supersedes"],
                "extractor_version": row["extractor_version"],
                "confidence": row["confidence"], "norm_hash": row["norm_hash"],
                "status": row["status"], "valid_from": row["valid_from"],
                "valid_to": row["valid_to"],
                "_source_metadata": sources.get(
                    (row["source_sha256"], row["source_path"])),
                "_entities": mentions.get(row["id"], []),
                "_store_metadata": store_metadata,
            }
            if atom["_source_metadata"] is None:
                raise OneStoreAdapterError(
                    "atom %s has no matching source record" % row["id"]
                )
            store.add(atom)
            atom_ids.add(row["id"])

        links = []
        for row in conn.execute(
            "SELECT from_atom, to_atom, relation, created_at FROM links "
            "ORDER BY from_atom, to_atom, relation"
        ):
            if row["from_atom"] not in atom_ids or row["to_atom"] not in atom_ids:
                raise OneStoreAdapterError(
                    "orphan canonical link: %s -> %s" %
                    (row["from_atom"], row["to_atom"])
                )
            relation = RELATION_MAP.get(row["relation"])
            if relation is None:
                raise OneStoreAdapterError(
                    "unmapped canonical relation %r" % row["relation"]
                )
            links.append({
                "from_atom": row["from_atom"], "to_atom": row["to_atom"],
                "relation": relation, "source_relation": row["relation"],\n                "created_at": row["created_at"],
                "origin": "one_store.links",
            })

        for atom in store.all_atoms():
            target = atom.get("supersedes")
            if target:
                if target not in atom_ids:
                    raise OneStoreAdapterError(
                        "atom %s supersedes missing atom %s" % (atom["id"], target)
                    )
                links.append({
                    "from_atom": atom["id"], "to_atom": target,
                    "relation": "supersedes", "created_at": atom["extracted_at"],
                    "origin": "one_store.atoms.supersedes",
                })

        # Preserve the canonical link envelope on its source atom. The V1 edge
        # tuple remains (from, to, relation), while created_at/origin survive
        # in persisted atom_json as source-linked provenance.
        for link in links:
            source_atom = store.get_atom(link["from_atom"])
            source_atom.setdefault("_canonical_links", []).append(dict(link))
        return store, links
    except sqlite3.Error as exc:
        raise OneStoreAdapterError("one-store read failed: %s" % exc) from exc
    finally:
        conn.close()
