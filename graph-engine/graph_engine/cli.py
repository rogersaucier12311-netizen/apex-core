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

``neighbors`` / ``path`` read the saved graph from ``--db``.
``chain`` materializes the given ordered atom ids as a composite chain
atom, prints it as JSON, and saves the updated graph back to ``--db``.
"""

from __future__ import annotations

import argparse
import json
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


def _cmd_build(args):
    store = _load_store(args.atoms_jsonl)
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
        "build", help="build a graph from atoms.jsonl and save it")
    p_build.add_argument("atoms_jsonl")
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
