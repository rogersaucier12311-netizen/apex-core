#!/usr/bin/env python3
"""AGIOS V1 — stable entity identity (F1), one-store copy.

Identical rule to ``dual-db/entities.py`` (``entity_id = "ent_" +
uuid5(namespace, normalised_name)``, same namespace literal) — this
file is the one-store module's own copy so ``one-store/`` is
standalone and never imports ``dual-db/``. Proven identical by
``tests/test_parity.py``.

Atoms get content-hash ids because an atom IS its content. Entities
are different: an entity is a *thing* (a person, a system, a place, a
concept) that many atoms can mention under superficially different
spellings — "XOVEI Router", "xovei router", "XOVEI  router". A random
UUID or a timestamp would mint a new identity per mention; a
deterministic id mints one identity per thing.

Rule (F1): ``entity_id = "ent_" + uuid5(namespace, normalised_name)``.

* ``normalised_name``: Unicode NFC, case-fold, surrounding punctuation
  stripped, internal whitespace collapsed. No stemming, no alias
  table: two names that normalise differently are two entities until
  a human links them with an ``alias-of`` link (see below).
* ``namespace``: a fixed UUID5 namespace derived once from the DNS
  namespace and the string ``"agios.entity/v1"``. It is a constant of
  this module, not a secret and not configurable per call — changing
  it would re-key every entity, so it changes only with a versioned
  migration, never silently.

Storage (library DB, see ``dual_db.py``)::

    entities(id TEXT PRIMARY KEY, name TEXT, normalised_name TEXT)
    atom_entities(atom_id, entity_id, mention,
                  PRIMARY KEY(atom_id, entity_id, mention))

``name`` is the first-seen display spelling; ``mention`` is the exact
string as it appeared in the atom, so the original wording is never
lost. ``alias-of`` between two entity ids is recorded as a link in
the continuity DB (``dual_db.add_link`` with relation ``"alias-of"``)
— the same typed-link vocabulary as atom links — so merging two
entities is a link, not a delete.

What this module does NOT do: decide which strings in an atom's
content are entity mentions. That is an extraction decision (and a
heuristic one — capitalised phrases, ``[[wiki-links]]``, a registry
lookup), and guessing it here would silently assert facts the data
does not contain. Mentions are recorded by the caller
(``record_entity_mention``) with an explicit name; a future extractor
pass can supply them. The identity rule — the part F1 asks for — is
implemented and tested here.

Stdlib only (``uuid`` / ``re`` / ``unicodedata`` / ``sqlite3``).
"""

import re
import sqlite3
import unicodedata
import uuid

__all__ = [
    "ENTITY_NAMESPACE",
    "normalize_entity_name",
    "entity_id",
    "record_entity_mention",
    "entities_for_atom",
    "atoms_for_entity",
    "list_entities",
]

# Fixed namespace for entity UUIDv5s. Derived once, recorded here as a
# literal so the value never depends on how it was computed:
# uuid5(NAMESPACE_DNS, "agios.entity/v1"). Changing this re-keys every
# entity: version the change, do not edit in place.
ENTITY_NAMESPACE = uuid.UUID("1af4119a-05c8-5819-84d4-783a48431ee4")


def normalize_entity_name(name: str) -> str:
    """Normalised entity name: NFC, case-fold, surrounding punctuation
    stripped, internal whitespace (including newlines) collapsed to
    single spaces. Empty / whitespace-only input normalises to ``""``.
    """
    if not isinstance(name, str):
        raise TypeError("entity name must be a string")
    text = unicodedata.normalize("NFC", name)
    text = text.casefold()
    text = text.strip()
    # Strip surrounding punctuation (quotes, brackets, trailing dots).
    while text and unicodedata.category(text[0]).startswith("P"):
        text = text[1:].lstrip()
    while text and unicodedata.category(text[-1]).startswith("P"):
        text = text[:-1].rstrip()
    return re.sub(r"\s+", " ", text).strip()


def entity_id(name: str) -> str:
    """Deterministic entity id: ``"ent_" + uuid5(namespace,
    normalised_name).hex``. Same normalised name -> same id, on every
    machine, in every run. Raises ValueError on an empty normalised
    name (an entity with no name has no identity).
    """
    norm = normalize_entity_name(name)
    if not norm:
        raise ValueError("entity name normalises to empty: %r" % (name,))
    return "ent_" + uuid.uuid5(ENTITY_NAMESPACE, norm).hex


def record_entity_mention(conn: sqlite3.Connection, atom_id: str,
                          name: str, mention: str | None = None) -> dict:
    """Record that an atom mentions an entity.

    Creates the entity row on first sight (display ``name`` is the
    first-seen spelling) and the ``atom_entities`` junction row.
    Idempotent: re-recording the same mention is a no-op. Returns
    ``{"entity_id": ..., "name": ..., "normalised_name": ...,
    "mention": ...}``. Raises ValueError for an empty name and
    sqlite3.IntegrityError when the atom does not exist (the caller
    must record mentions only for stored atoms).
    """
    eid = entity_id(name)
    norm = normalize_entity_name(name)
    display = name.strip()
    mention = display if mention is None else mention
    conn.execute(
        "INSERT OR IGNORE INTO entities(id, name, normalised_name)"
        " VALUES(?, ?, ?)", (eid, display, norm))
    conn.execute(
        "INSERT OR IGNORE INTO atom_entities(atom_id, entity_id, mention)"
        " VALUES(?, ?, ?)", (atom_id, eid, mention))
    return {"entity_id": eid, "name": display,
            "normalised_name": norm, "mention": mention}


def entities_for_atom(conn: sqlite3.Connection, atom_id: str) -> list:
    """Entities an atom mentions: one row per entity — ``[{entity_id,
    name, normalised_name, mention, mention_count}]`` where ``mention``
    is the alphabetically first mention spelling and ``mention_count``
    is how many distinct mention spellings the atom uses for it."""
    rows = conn.execute(
        "SELECT e.id AS entity_id, e.name, e.normalised_name,"
        " MIN(ae.mention) AS mention, COUNT(*) AS mention_count"
        " FROM atom_entities ae JOIN entities e ON e.id = ae.entity_id"
        " WHERE ae.atom_id = ? GROUP BY e.id ORDER BY e.name",
        (atom_id,)).fetchall()
    return [dict(r) for r in rows]


def atoms_for_entity(conn: sqlite3.Connection, entity_id_: str) -> list:
    """Atom ids mentioning an entity, with the mention as written."""
    rows = conn.execute(
        "SELECT atom_id, mention FROM atom_entities"
        " WHERE entity_id = ? ORDER BY atom_id, mention",
        (entity_id_,)).fetchall()
    return [dict(r) for r in rows]


def list_entities(conn: sqlite3.Connection) -> list:
    """All entities with their mention counts."""
    rows = conn.execute(
        "SELECT e.id AS entity_id, e.name, e.normalised_name,"
        " COUNT(ae.atom_id) AS mentions"
        " FROM entities e LEFT JOIN atom_entities ae"
        " ON ae.entity_id = e.id"
        " GROUP BY e.id ORDER BY mentions DESC, e.name").fetchall()
    return [dict(r) for r in rows]
