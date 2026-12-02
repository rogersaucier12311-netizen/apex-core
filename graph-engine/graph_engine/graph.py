"""Directed, typed atom graph.

Nodes are atoms (by id). Edges are typed, directed links::

    (from_atom_id, to_atom_id, relation)

Relations the engine knows: ``same_source``, ``mentions``,
``duplicate_of``, ``supersedes`` (see :mod:`graph_engine.linking` for the
deterministic rules that derive the first three; ``supersedes`` is
manual-only -- no field in the fixed atom contract carries supersession
information).

Determinism (the C-702 fix): every operation that enumerates anything
returns sorted output, edges are held in a ``set`` of tuples, and no
operation depends on dict insertion order, wall-clock time, or hash
seed. The same input atoms, in any input order, produce the same edge
set. ``tests/test_graph_engine.py`` proves this by building the graph
twice from shuffled input and comparing edge sets exactly.
"""

from __future__ import annotations

from collections import deque

from .atoms import validate_atom

RELATIONS = ("same_source", "mentions", "duplicate_of", "supersedes")


class Graph:
    """A directed graph over atoms, with deterministic everything."""

    def __init__(self):
        self._atoms = {}          # id -> atom dict
        self._edges = set()       # (from_id, to_id, relation)

    # -- atoms ---------------------------------------------------------
    def add_atom(self, atom):
        """Add (or replace, same id) an atom. Validates the contract."""
        validate_atom(atom)
        self._atoms[atom["id"]] = atom
        return atom

    def get_atom(self, atom_id):
        return self._atoms.get(atom_id)

    def atom_ids(self):
        """All atom ids, sorted."""
        return sorted(self._atoms)

    def atoms(self):
        """All atoms, in sorted-id order."""
        return [self._atoms[i] for i in self.atom_ids()]

    # -- edges ---------------------------------------------------------
    def add_edge(self, from_id, to_id, relation):
        """Add one typed directed edge.

        Both endpoints must already be atoms in the graph, the relation
        must be known, and self-edges are rejected. Adding an edge that
        already exists is a no-op (edges are a set).
        """
        if relation not in RELATIONS:
            raise ValueError("unknown relation %r (known: %s)"
                             % (relation, ", ".join(RELATIONS)))
        if from_id not in self._atoms:
            raise ValueError("add_edge: unknown from-atom %r" % from_id)
        if to_id not in self._atoms:
            raise ValueError("add_edge: unknown to-atom %r" % to_id)
        if from_id == to_id:
            raise ValueError("add_edge: self-edge refused for %r" % from_id)
        self._edges.add((from_id, to_id, relation))
        return (from_id, to_id, relation)

    def edges(self, relation=None):
        """All edges as sorted ``(from, to, relation)`` tuples.

        With ``relation`` given, only edges of that relation.
        """
        if relation is None:
            return sorted(self._edges)
        return sorted(e for e in self._edges if e[2] == relation)

    def edge_set(self):
        """The full edge set (for exact determinism comparison)."""
        return set(self._edges)

    def has_edge(self, from_id, to_id, relation):
        return (from_id, to_id, relation) in self._edges

    def neighbors(self, atom_id, relation=None):
        """Sorted ids reachable from ``atom_id`` by one outgoing edge.

        With ``relation`` given, only edges of that relation.
        """
        if atom_id not in self._atoms:
            raise ValueError("neighbors: unknown atom %r" % atom_id)
        out = [to for (frm, to, rel) in self._edges
               if frm == atom_id and (relation is None or rel == relation)]
        return sorted(set(out))

    def predecessors(self, atom_id, relation=None):
        """Sorted ids with an outgoing edge into ``atom_id``."""
        if atom_id not in self._atoms:
            raise ValueError("predecessors: unknown atom %r" % atom_id)
        out = [frm for (frm, to, rel) in self._edges
               if to == atom_id and (relation is None or rel == relation)]
        return sorted(set(out))

    # -- traversal -----------------------------------------------------
    def traverse(self, start_id, max_depth=3):
        """Breadth-first traversal from ``start_id``.

        Returns ids in BFS visit order (start first), visiting neighbours
        in sorted order at every step so the order is deterministic.
        ``max_depth`` bounds how far from the start to go (0 = start only).
        """
        if start_id not in self._atoms:
            raise ValueError("traverse: unknown atom %r" % start_id)
        if max_depth < 0:
            raise ValueError("traverse: max_depth must be >= 0")
        seen = {start_id}
        order = [start_id]
        frontier = deque([(start_id, 0)])
        while frontier:
            node, depth = frontier.popleft()
            if depth >= max_depth:
                continue
            for nxt in self.neighbors(node):
                if nxt not in seen:
                    seen.add(nxt)
                    order.append(nxt)
                    frontier.append((nxt, depth + 1))
        return order

    def shortest_path(self, from_id, to_id):
        """Shortest directed path from ``from_id`` to ``to_id``.

        Returns a list of ids (both endpoints included), or ``None`` when
        no directed path exists. Ties are broken deterministically:
        neighbours are explored in sorted order, so the returned path is
        the lexicographically smallest among the shortest.
        """
        if from_id not in self._atoms:
            raise ValueError("shortest_path: unknown atom %r" % from_id)
        if to_id not in self._atoms:
            raise ValueError("shortest_path: unknown atom %r" % to_id)
        if from_id == to_id:
            return [from_id]
        prev = {from_id: None}
        queue = deque([from_id])
        while queue:
            node = queue.popleft()
            for nxt in self.neighbors(node):
                if nxt not in prev:
                    prev[nxt] = node
                    if nxt == to_id:
                        path = [to_id]
                        while prev[path[-1]] is not None:
                            path.append(prev[path[-1]])
                        return list(reversed(path))
                    queue.append(nxt)
        return None

    def connected_components(self):
        """Weakly connected components (edges treated as undirected).

        Returns a list of sorted id lists, sorted by first element, so
        the result is fully deterministic.
        """
        adjacency = {i: set() for i in self._atoms}
        for (frm, to, _rel) in self._edges:
            adjacency[frm].add(to)
            adjacency[to].add(frm)
        seen = set()
        components = []
        for start in sorted(adjacency):
            if start in seen:
                continue
            comp = []
            stack = [start]
            seen.add(start)
            while stack:
                node = stack.pop()
                comp.append(node)
                for nxt in sorted(adjacency[node]):
                    if nxt not in seen:
                        seen.add(nxt)
                        stack.append(nxt)
            components.append(sorted(comp))
        return sorted(components, key=lambda c: c[0])
