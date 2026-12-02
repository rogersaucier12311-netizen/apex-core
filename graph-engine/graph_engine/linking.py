"""Deterministic edge-derivation rules.

Given a store (any object with ``get_atom(id)`` / ``all_atoms()``) and a
:class:`~graph_engine.graph.Graph`, these functions derive edges from the
atoms themselves. Every rule is a pure function of the atom set: same
input atoms, in any order, give the same edge set. That is the C-702
fix -- the old RSOS graph was non-reproducible; this one is proven
reproducible by test (build twice from shuffled input, compare exactly).

Rules (all stated here and in README.md, nowhere else):

``same_source``
    Atoms extracted from the same ``source_path`` are linked in sorted-id
    order: each atom links to the next atom from that source. A chain,
    not a clique -- a clique would be O(n^2) edges per source and adds
    no information, since every pair in the group is already connected
    through the chain. Edge direction follows sorted id order.

``duplicate_of``
    Atoms with identical ``content_hash`` but different ids (possible
    when the id's canonical text differs from ``content``, e.g. different
    normalisation) are duplicates. The smallest id in the group is the
    canonical atom; every other atom in the group gets a
    ``duplicate_of`` edge pointing at it. Atoms with identical content
    *and* identical id are the same atom, not duplicates -- stable ids
    (RC-2 fix) already dedupe those.

``mentions``
    Atom A mentions atom B when either:
    (a) B's id appears verbatim in A's ``content`` (an explicit
        reference, e.g. ``"see atom_9f3c..."``); or
    (b) A and B share a *rare key phrase*: a word of length >= 8
        (lowercased, letters only) that occurs in the content of exactly
        two atoms in the whole set. A word shared by 3+ atoms is a common
        term, not a mention. Edges are added in both directions for (b)
        (sharing is symmetric); for (a) the edge follows the reference.
    The length-8 / exactly-two cutoffs are arbitrary but fixed and
    documented; they keep the rule cheap and bounded instead of linking
    every atom that shares the word "the".

``supersedes``
    No automatic rule. Nothing in the fixed atom contract records that
    one atom supersedes another, so this relation is manual-only:
    call ``Graph.add_edge(a, b, "supersedes")`` explicitly. Inventing a
    heuristic (e.g. newer ``extracted_at`` wins) would silently assert
    facts the data does not contain.
"""

from __future__ import annotations

import re
from collections import defaultdict

from .graph import Graph

_WORD_RE = re.compile(r"[a-z]{8,}")

# Atom ids look like "atom_" + 16 hex chars.
_ID_RE = re.compile(r"atom_[0-9a-f]{16}")


def link_same_source(graph, atoms):
    """Add ``same_source`` edges (see module docstring for the rule)."""
    by_source = defaultdict(list)
    for atom in atoms:
        by_source[atom["source_path"]].append(atom["id"])
    added = []
    for source in sorted(by_source):
        ids = sorted(set(by_source[source]))
        for a, b in zip(ids, ids[1:]):
            graph.add_edge(a, b, "same_source")
            added.append((a, b, "same_source"))
    return sorted(added)


def link_duplicates(graph, atoms):
    """Add ``duplicate_of`` edges (see module docstring for the rule)."""
    by_hash = defaultdict(list)
    for atom in atoms:
        by_hash[atom["content_hash"]].append(atom["id"])
    added = []
    for digest in sorted(by_hash):
        ids = sorted(set(by_hash[digest]))
        if len(ids) < 2:
            continue
        canonical = ids[0]
        for dup in ids[1:]:
            graph.add_edge(dup, canonical, "duplicate_of")
            added.append((dup, canonical, "duplicate_of"))
    return sorted(added)


def _words(content):
    return set(_WORD_RE.findall(content.lower()))


def link_mentions(graph, atoms):
    """Add ``mentions`` edges (see module docstring for the rule)."""
    atoms = sorted(atoms, key=lambda a: a["id"])
    ids = {a["id"] for a in atoms}
    added = []

    # (a) verbatim id references in content.
    for atom in atoms:
        for ref in sorted(set(_ID_RE.findall(atom["content"]))):
            if ref in ids and ref != atom["id"]:
                graph.add_edge(atom["id"], ref, "mentions")
                added.append((atom["id"], ref, "mentions"))

    # (b) rare shared key phrases (word of len >= 8 in exactly 2 atoms).
    word_atoms = defaultdict(set)
    for atom in atoms:
        for word in _words(atom["content"]):
            word_atoms[word].add(atom["id"])
    for word in sorted(word_atoms):
        holders = sorted(word_atoms[word])
        if len(holders) != 2:
            continue
        a, b = holders
        graph.add_edge(a, b, "mentions")
        graph.add_edge(b, a, "mentions")
        added.append((a, b, "mentions"))
        added.append((b, a, "mentions"))
    return sorted(set(added))


def build_graph(store, relations=("same_source", "duplicate_of", "mentions")):
    """Build a :class:`Graph` from a store, deriving edges by rule.

    ``store`` is any object with ``get_atom(id)`` / ``all_atoms()``.
    Atoms are added in sorted-id order; edges are derived by the named
    rules in the order given. Returns the graph.
    """
    atoms = sorted(store.all_atoms(), key=lambda a: a["id"])
    graph = Graph()
    for atom in atoms:
        graph.add_atom(atom)
    rules = {
        "same_source": link_same_source,
        "duplicate_of": link_duplicates,
        "mentions": link_mentions,
    }
    for relation in relations:
        if relation not in rules:
            raise ValueError("no derivation rule for relation %r" % relation)
        rules[relation](graph, atoms)
    return graph
