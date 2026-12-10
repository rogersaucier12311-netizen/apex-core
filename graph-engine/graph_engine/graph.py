"""Directed, typed atom graph with deterministic traversal."""
from __future__ import annotations
from collections import deque
from .atoms import validate_atom

RELATIONS = (
    "same_source", "next_in_source", "mentions", "duplicate_of",
    "supersedes", "contradicts", "related", "alias-of", "routes_to",
)

class Graph:
    """Directed graph over provenance-bearing atom records."""
    def __init__(self):
        self._atoms = {}
        self._edges = set()

    def add_atom(self, atom):
        validate_atom(atom)
        self._atoms[atom["id"]] = atom
        return atom

    def get_atom(self, atom_id):
        return self._atoms.get(atom_id)

    def atom_ids(self):
        return sorted(self._atoms)

    def atoms(self):
        return [self._atoms[i] for i in self.atom_ids()]

    def add_edge(self, from_id, to_id, relation):
        if relation not in RELATIONS:
            raise ValueError("unknown relation %r (known: %s)" %
                             (relation, ", ".join(RELATIONS)))
        if from_id not in self._atoms:
            raise ValueError("add_edge: unknown from-atom %r" % from_id)
        if to_id not in self._atoms:
            raise ValueError("add_edge: unknown to-atom %r" % to_id)
        if from_id == to_id:
            raise ValueError("add_edge: self-edge refused for %r" % from_id)
        self._edges.add((from_id, to_id, relation))
        return (from_id, to_id, relation)

    def edges(self, relation=None):
        if relation is None:
            return sorted(self._edges)
        return sorted(e for e in self._edges if e[2] == relation)

    def edge_set(self):
        return set(self._edges)

    def has_edge(self, from_id, to_id, relation):
        return (from_id, to_id, relation) in self._edges

    def neighbors(self, atom_id, relation=None):
        if atom_id not in self._atoms:
            raise ValueError("neighbors: unknown atom %r" % atom_id)
        return sorted({to for frm, to, rel in self._edges
                       if frm == atom_id and (relation is None or rel == relation)})

    def predecessors(self, atom_id, relation=None):
        if atom_id not in self._atoms:
            raise ValueError("predecessors: unknown atom %r" % atom_id)
        return sorted({frm for frm, to, rel in self._edges
                       if to == atom_id and (relation is None or rel == relation)})

    def traverse(self, start_id, max_depth=3):
        if start_id not in self._atoms:
            raise ValueError("traverse: unknown atom %r" % start_id)
        if max_depth < 0:
            raise ValueError("traverse: max_depth must be >= 0")
        seen, order = {start_id}, [start_id]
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
        if from_id not in self._atoms:
            raise ValueError("shortest_path: unknown atom %r" % from_id)
        if to_id not in self._atoms:
            raise ValueError("shortest_path: unknown atom %r" % to_id)
        if from_id == to_id:
            return [from_id]
        prev, queue = {from_id: None}, deque([from_id])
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
        adjacency = {i: set() for i in self._atoms}
        for frm, to, _rel in self._edges:
            adjacency[frm].add(to)
            adjacency[to].add(frm)
        seen, components = set(), []
        for start in sorted(adjacency):
            if start in seen:
                continue
            comp, stack = [], [start]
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
