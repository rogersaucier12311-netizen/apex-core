"""CLI for the AGIOS V1 graph engine.

Usage (run from the ``graph-engine/`` directory)::

    python -m graph_engine.cli --db graph.db build <atoms.jsonl>
    python -m graph_engine.cli --db graph.db neighbors <id>
    python -m graph_engine.cli --db graph.db path <from> <to>
    python -m graph_engine.cli --db graph.db chain <id1> <id2> ...

``build`` reads one atom per JSON line, derives edges by the deterministic
rules in :mod:`graph_engine.linking` (``same_source`` + ``duplicate_of``
+ ``mentions``), prints a JSON summary, and saves the graph to SQLite
(default ``graph.db`` in the current directory).

``build`` also accepts ``--store FILE`` to read atoms from a one-store
SQLite file (``agios_store.db``) instead of a JSONL file. The read is a
small local SQLite query over the store's ``atoms`` table, not an import
of the one-store module — the engine never hard-depends on another
module's store code, only on the atom contract. All atoms in the store
are read, whatever their lifecycle status, so a ``--store`` build over
a store and a JSONL build over the file that store was built from give
the same graph.

``neighbors`` / ``path`` read the saved graph from ``--db``.
``chain`` materializes the given ordered atom ids as a composite chain
atom, prints it as JSON, and saves the updated graph back to ``--db``.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys

from .atoms import InMemoryAtomStore, atom_from_json
from .chains import materialize_chain
from .graph import Graph
from .linking import build_graph
from .persistence import load as load_graph, save as save_graph


def _load_store(path):
    store = InMemoryAtomStore()
    with open(path, "r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                store.add(atom_from_json(line))
            except (ValueError, json.JSONDecodeError) as exc:
                raise SystemExit("error in %s line %d: %s" % (path, lineno, exc))
    return store


def _load_store_from_one_store(path):
    """Read atoms from a one-store SQLite file into an in-memory store.

    A small local read-only SQLite query over the store's ``atoms``
    table — deliberately NOT an import of ``one-store/one_store.py``:
    importing it would couple the engine to the one-store package
    layout (and pull in its ``entities`` / ``near_dup`` companions),
    while the engine only ever depends on the atom contract (see
    :mod:`graph_engine.atoms`). Rows are validated through
    :func:`InMemoryAtomStore.add`, so a store row that is not a
    contract-shaped atom fails loudly here instead of silently
    building a wrong graph. All atoms are read, whatever their
    lifecycle status — the same set a JSONL build over the store's
    source file would see.
    """
    store = InMemoryAtomStore()
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    except sqlite3.Error as exc:
        raise SystemExit("cannot open one-store %s: %s" % (path, exc))
    try:
        try:
            rows = conn.execute(
                "SELECT id, content, content_hash, atom_type, source_path,"
                " source_sha256, source_offset, run_id, extracted_at,"
                " defensive, quality_reason FROM atoms ORDER BY id"
            ).fetchall()
        except sqlite3.Error as exc:
            raise SystemExit("cannot read atoms from one-store %s: %s"
                             % (path, exc))
    finally:
        conn.close()
    for r in rows:
        atom = {
            "id": r[0],
            "content": r[1],
            "content_hash": r[2],
            "atom_type": r[3],
            "source_path": r[4],
            "source_sha256": r[5],
            "source_offset": r[6],
            "run_id": r[7],
            "extracted_at": r[8],
            "quality": {"defensive": bool(r[9]), "reason": r[10]},
        }
        try:
            store.add(atom)
        except ValueError as exc:
            raise SystemExit("bad atom %s in one-store %s: %s"
                             % (atom["id"], path, exc))
    return store


def _cmd_build(args):
    if args.store and args.atoms_jsonl:
        raise SystemExit(
            "build takes exactly one input: atoms.jsonl or --store FILE")
    if args.store:
        store = _load_store_from_one_store(args.store)
        source = {"kind": "one-store", "path": args.store}
    elif args.atoms_jsonl:
        store = _load_store(args.atoms_jsonl)
        source = {"kind": "jsonl", "path": args.atoms_jsonl}
    else:
        raise SystemExit("build needs an input: atoms.jsonl or --store FILE")
    graph = build_graph(store)
    save_graph(graph, args.db)
    summary = {
        "atoms": len(graph.atom_ids()),
        "edges": len(graph.edges()),
        "by_relation": {
            rel: len(graph.edges(rel))
            for rel in ("same_source", "mentions", "duplicate_of", "supersedes")
        },
        "components": len(graph.connected_components()),
        "db": args.db,
        "input": source,
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


def _cmd_neighbors(args):
    graph, _chains = load_graph(args.db)
    print(json.dumps(graph.neighbors(args.atom_id), indent=2))
    return 0


def _cmd_path(args):
    graph, _chains = load_graph(args.db)
    path = graph.shortest_path(args.from_id, args.to_id)
    print(json.dumps(path, indent=2))
    return 0


def _cmd_chain(args):
    graph, _chains = load_graph(args.db)
    chain = materialize_chain(graph, args.member_ids, run_id="cli")
    save_graph(graph, args.db)
    print(json.dumps(chain, indent=2, sort_keys=True))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="graph_engine.cli",
        description="AGIOS V1 graph engine: atoms in, typed edges out.")
    parser.add_argument("--db", default="graph.db",
                        help="SQLite graph file (default: graph.db)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_build = sub.add_parser(
        "build", help="build a graph from atoms.jsonl (or --store) and save it")
    p_build.add_argument("atoms_jsonl", nargs="?",
                         help="atoms.jsonl to read (omit with --store)")
    p_build.add_argument("--store", default=None,
                         help="one-store SQLite file (agios_store.db) to"
                              " read atoms from instead of atoms.jsonl")
    p_build.set_defaults(func=_cmd_build)

    p_nb = sub.add_parser("neighbors", help="sorted neighbours of an atom")
    p_nb.add_argument("atom_id")
    p_nb.set_defaults(func=_cmd_neighbors)

    p_path = sub.add_parser("path", help="shortest path between two atoms")
    p_path.add_argument("from_id")
    p_path.add_argument("to_id")
    p_path.set_defaults(func=_cmd_path)

    p_chain = sub.add_parser(
        "chain", help="materialize atoms as one composite chain atom")
    p_chain.add_argument("member_ids", nargs="+")
    p_chain.set_defaults(func=_cmd_chain)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
