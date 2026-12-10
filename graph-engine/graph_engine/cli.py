"""CLI for the AGIOS graph engine."""
from __future__ import annotations
import argparse
import json
import sys
from .atoms import InMemoryAtomStore, atom_from_json
from .chains import materialize_chain
from .graph import Graph
from .linking import build_graph
from .persistence import load as load_graph, save as save_graph
from .store_input import load_one_store, OneStoreAdapterError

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
    if args.store and args.atoms_jsonl:
        raise SystemExit("build takes exactly one input: atoms.jsonl or --store FILE")
    canonical_links = []
    if args.store:
        try:
            store, canonical_links = load_one_store(args.store)
        except OneStoreAdapterError as exc:
            raise SystemExit("one-store import refused: %s" % exc)
        source = {"kind": "one-store", "path": args.store, "mode": "read-only"}
    elif args.atoms_jsonl:
        store = _load_store(args.atoms_jsonl)
        source = {"kind": "jsonl", "path": args.atoms_jsonl}
    else:
        raise SystemExit("build needs an input: atoms.jsonl or --store FILE")

    graph = build_graph(store)
    for link in canonical_links:
        try:
            graph.add_edge(
                link["from_atom"], link["to_atom"], link["relation"],
                provenance={
                    "assertion_type": "source_stated",
                    "origin": link["origin"],
                    "method_version": "agios-one-store-link-map/1",
                    "evidence": {
                        "created_at": link["created_at"],
                        "source_relation": link.get("source_relation", link["relation"]),
                        "from_atom": link["from_atom"],
                        "to_atom": link["to_atom"],
                    },
                    "confidence": None,
                    "validation_state": "unreviewed",
                },
            )
        except ValueError as exc:
            raise SystemExit("canonical link import refused: %s" % exc)

    relation_names = (
        "same_source", "next_in_source", "mentions", "duplicate_of",
        "supersedes", "contradicts", "related", "alias-of", "routes_to",
    )
    summary = {
        "atoms": len(graph.atom_ids()),
        "edges": len(graph.edges()),
        "by_relation": {rel: len(graph.edges(rel)) for rel in relation_names},
        "components": len(graph.connected_components()),
        "db": args.db,
        "input": source,
        "canonical_links_imported": len(canonical_links),
        "source_offset_null_policy": "preserve_atom_exclude_from_next_in_source",
    }
    save_graph(graph, args.db)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0

def _cmd_neighbors(args):
    graph, _chains = load_graph(args.db)
    print(json.dumps(graph.neighbors(args.atom_id), indent=2))
    return 0

def _cmd_path(args):
    graph, _chains = load_graph(args.db)
    print(json.dumps(graph.shortest_path(args.from_id, args.to_id), indent=2))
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
        description="AGIOS graph engine: atoms in, typed edges out.")
    parser.add_argument("--db", default="graph.db",
                        help="SQLite graph file (default: graph.db)")
    sub = parser.add_subparsers(dest="command", required=True)
    p_build = sub.add_parser("build", help="build from JSONL or canonical one-store")
    p_build.add_argument("atoms_jsonl", nargs="?", help="atoms.jsonl")
    p_build.add_argument("--store", default=None,
                         help="canonical one-store SQLite file; opened read-only")
    p_build.set_defaults(func=_cmd_build)
    p_nb = sub.add_parser("neighbors", help="sorted neighbours of an atom")
    p_nb.add_argument("atom_id")
    p_nb.set_defaults(func=_cmd_neighbors)
    p_path = sub.add_parser("path", help="shortest path between two atoms")
    p_path.add_argument("from_id")
    p_path.add_argument("to_id")
    p_path.set_defaults(func=_cmd_path)
    p_chain = sub.add_parser("chain", help="materialize atoms as a composite chain")
    p_chain.add_argument("member_ids", nargs="+")
    p_chain.set_defaults(func=_cmd_chain)
    args = parser.parse_args(argv)
    return args.func(args)

if __name__ == "__main__":
    sys.exit(main())
