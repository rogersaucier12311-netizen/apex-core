"""SQLite persistence for the graph engine.

Schema (created by :func:`init_db`)::

    atoms   (id TEXT PRIMARY KEY, atom_json TEXT NOT NULL)
    edges   (from_atom TEXT NOT NULL, to_atom TEXT NOT NULL,
             relation TEXT NOT NULL, created_at TEXT NOT NULL,
             PRIMARY KEY (from_atom, to_atom, relation))
    chains  (chain_id TEXT PRIMARY KEY, members TEXT NOT NULL,
             created_at TEXT NOT NULL)

``atoms`` is stored so a saved graph is self-contained: :func:`load`
rebuilds the graph (atoms, edges, and chains) without needing the
original JSONL. ``edges`` and ``chains`` are the tables the V1 plan
requires; ``atoms`` exists only to make the round-trip exact.

Round-trip guarantee (proven by test): build -> save -> load produces
the same atom ids, the same edge set, and the same chains. ``created_at``
is bookkeeping only and is not part of edge identity.
"""

from __future__ import annotations

import json
import sqlite3

from .atoms import atom_from_json, utc_now_iso
from .chains import CHAIN_TYPE
from .graph import Graph

SCHEMA = """
CREATE TABLE IF NOT EXISTS atoms (
    id TEXT PRIMARY KEY,
    atom_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS edges (
    from_atom TEXT NOT NULL,
    to_atom TEXT NOT NULL,
    relation TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (from_atom, to_atom, relation)
);
CREATE TABLE IF NOT EXISTS edge_provenance (
    from_atom TEXT NOT NULL,
    to_atom TEXT NOT NULL,
    relation TEXT NOT NULL,
    provenance_json TEXT NOT NULL,
    PRIMARY KEY (from_atom, to_atom, relation, provenance_json)
);
CREATE TABLE IF NOT EXISTS chains (
    chain_id TEXT PRIMARY KEY,
    members TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def init_db(conn):
    conn.executescript(SCHEMA)
    conn.commit()


def save(graph, db_path):
    """Save a graph to a SQLite file (overwrites prior contents)."""
    conn = sqlite3.connect(db_path)
    try:
        init_db(conn)
        now = utc_now_iso()
        conn.execute("DELETE FROM atoms")
        conn.execute("DELETE FROM edges")
        conn.execute("DELETE FROM edge_provenance")
        conn.execute("DELETE FROM chains")
        for atom in graph.atoms():
            conn.execute(
                "INSERT INTO atoms (id, atom_json) VALUES (?, ?)",
                (atom["id"], json.dumps(atom, sort_keys=True)))
            if atom["atom_type"] == CHAIN_TYPE:
                members = json.loads(atom["content"])["members"]
                conn.execute(
                    "INSERT INTO chains (chain_id, members, created_at)"
                    " VALUES (?, ?, ?)",
                    (atom["id"], json.dumps(members, sort_keys=True), now))
        for (frm, to, rel) in graph.edges():
            conn.execute(
                "INSERT INTO edges (from_atom, to_atom, relation, created_at)"
                " VALUES (?, ?, ?, ?)",
                (frm, to, rel, now))
        for frm, to, rel, records in graph.edge_provenance_records():
            for record in records:
                conn.execute(
                    "INSERT INTO edge_provenance "
                    "(from_atom, to_atom, relation, provenance_json) "
                    "VALUES (?, ?, ?, ?)",
                    (frm, to, rel, json.dumps(record, sort_keys=True)))
        conn.commit()
    finally:
        conn.close()


def load(db_path):
    """Load a graph from a SQLite file. Returns ``(graph, chains)``.

    ``chains`` is a dict ``{chain_id: [member ids...]}`` in stored order.
    """
    conn = sqlite3.connect(db_path)
    try:
        graph = Graph()
        for (atom_json,) in conn.execute(
                "SELECT atom_json FROM atoms ORDER BY id"):
            graph.add_atom(atom_from_json(atom_json))
        for (frm, to, rel) in conn.execute(
                "SELECT from_atom, to_atom, relation FROM edges"
                " ORDER BY from_atom, to_atom, relation"):
            graph.add_edge(frm, to, rel)
        try:
            provenance_rows = conn.execute(
                "SELECT from_atom, to_atom, relation, provenance_json "
                "FROM edge_provenance ORDER BY from_atom, to_atom, relation, provenance_json"
            ).fetchall()
        except sqlite3.OperationalError:
            provenance_rows = []
        for frm, to, rel, provenance_json in provenance_rows:
            graph.add_edge(frm, to, rel, provenance=json.loads(provenance_json))
        chains = {}
        for (chain_id, members) in conn.execute(
                "SELECT chain_id, members FROM chains ORDER BY chain_id"):
            chains[chain_id] = json.loads(members)
        return graph, chains
    finally:
        conn.close()
