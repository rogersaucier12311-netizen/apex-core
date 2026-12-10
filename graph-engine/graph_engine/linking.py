"""Deterministic graph edges derived from atom provenance and content.

SAME_SOURCE is a deterministic spanning association for atoms sharing the
same (source_sha256, source_path); its ID ordering is not temporal.
NEXT_IN_SOURCE is the distinct directed adjacency relation, ordered by
(source_offset, atom_id). Atoms with NULL offsets are preserved but are
not assigned guessed positions and therefore receive no NEXT_IN_SOURCE edge.
"""
from __future__ import annotations
import re
from collections import defaultdict
from .graph import Graph

_WORD_RE = re.compile(r"[a-z]{8,}")
_ID_RE = re.compile(r"atom_[0-9a-f]{16}")

def _source_key(atom):
    return (atom.get("source_sha256"), atom.get("source_path"))

def link_same_source(graph, atoms):
    by_source = defaultdict(list)
    for atom in atoms:
        by_source[_source_key(atom)].append(atom["id"])
    added = []
    for source in sorted(by_source, key=lambda x: (str(x[0]), str(x[1]))):
        ids = sorted(set(by_source[source]))
        for a, b in zip(ids, ids[1:]):
            graph.add_edge(a, b, "same_source")
            added.append((a, b, "same_source"))
    return sorted(added)

def link_next_in_source(graph, atoms):
    by_source = defaultdict(list)
    for atom in atoms:
        offset = atom.get("source_offset")
        if offset is not None:
            by_source[_source_key(atom)].append((offset, atom["id"]))
    added = []
    for source in sorted(by_source, key=lambda x: (str(x[0]), str(x[1]))):
        ordered = sorted(set(by_source[source]), key=lambda x: (x[0], x[1]))
        for (_, a), (_, b) in zip(ordered, ordered[1:]):
            graph.add_edge(a, b, "next_in_source")
            added.append((a, b, "next_in_source"))
    return sorted(added)

def link_duplicates(graph, atoms):
    by_hash = defaultdict(list)
    for atom in atoms:
        by_hash[atom["content_hash"]].append(atom["id"])
    added = []
    for digest in sorted(by_hash):
        ids = sorted(set(by_hash[digest]))
        if len(ids) > 1:
            canonical = ids[0]
            for dup in ids[1:]:
                graph.add_edge(dup, canonical, "duplicate_of")
                added.append((dup, canonical, "duplicate_of"))
    return sorted(added)

def _words(content):
    return set(_WORD_RE.findall(content.lower()))

def link_mentions(graph, atoms):
    atoms = sorted(atoms, key=lambda a: a["id"])
    ids = {a["id"] for a in atoms}
    added = []
    for atom in atoms:
        for ref in sorted(set(_ID_RE.findall(atom["content"]))):
            if ref in ids and ref != atom["id"]:
                graph.add_edge(atom["id"], ref, "mentions")
                added.append((atom["id"], ref, "mentions"))
    word_atoms = defaultdict(set)
    for atom in atoms:
        for word in _words(atom["content"]):
            word_atoms[word].add(atom["id"])
    for word in sorted(word_atoms):
        holders = sorted(word_atoms[word])
        if len(holders) == 2:
            a, b = holders
            graph.add_edge(a, b, "mentions")
            graph.add_edge(b, a, "mentions")
            added.extend(((a, b, "mentions"), (b, a, "mentions")))
    return sorted(set(added))

def build_graph(store, relations=("same_source", "next_in_source",
                                  "duplicate_of", "mentions")):
    atoms = sorted(store.all_atoms(), key=lambda a: a["id"])
    graph = Graph()
    for atom in atoms:
        graph.add_atom(atom)
    rules = {
        "same_source": link_same_source,
        "next_in_source": link_next_in_source,
        "duplicate_of": link_duplicates,
        "mentions": link_mentions,
    }
    for relation in relations:
        if relation not in rules:
            raise ValueError("no derivation rule for relation %r" % relation)
        rules[relation](graph, atoms)
    # Atom lifecycle supersession is explicit source data, not inferred
    # from timestamps or status labels.
    for atom in atoms:
        target = atom.get("supersedes")
        if target:
            graph.add_edge(atom["id"], target, "supersedes")
    # Record derivation lineage as first-class edge provenance. These are
    # model-derived assertions, not source-stated facts.
    for frm, to, relation in graph.edges():
        if graph.edge_provenance(frm, to, relation):
            continue
        source_atom = graph.get_atom(frm)
        provenance = {
            "assertion_type": "source_stated" if relation == "supersedes" else "inferred",
            "origin": "atom.supersedes" if relation == "supersedes" else "graph_engine.linking",
            "method_version": "agios-graph-link-rules/1",
            "evidence": {
                "from_atom": frm, "to_atom": to, "relation": relation,
                "source_sha256": source_atom.get("source_sha256"),
                "source_path": source_atom.get("source_path"),
                "source_offset": source_atom.get("source_offset"),
            },
            "confidence": None,
            "validation_state": "unreviewed",
        }
        graph.add_edge(frm, to, relation, provenance=provenance)
    return graph