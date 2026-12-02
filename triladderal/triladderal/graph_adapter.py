"""Plug-in to graph-engine/ — by import, never by modification.

This module does not touch ``graph-engine/``. It works against the
graph-engine ``Graph`` interface by duck typing: any object with
``get_atom(id)``, ``atom_ids()`` and ``edges()`` works — the real
:class:`graph_engine.graph.Graph` included. The tests import the real
graph engine (``sys.path`` addition only) and exercise this adapter
against it.

Use: build a graph with graph-engine, assign its atoms to ladder
levels with :class:`assignment.AssignmentSet`, then ask this adapter
for the atoms / edges at one level, or for the per-level atom counts.
Level membership is a property of the assignment, not of the graph:
no edges or atoms are added, removed, or relabelled.
"""

from __future__ import annotations


def level_atoms(graph, assignments, level):
    """Atom dicts of ``graph`` assigned to ``level``, sorted by id."""
    ids = assignments.atoms_at(level)
    return [graph.get_atom(i) for i in ids if graph.get_atom(i) is not None]


def level_edges(graph, assignments, level):
    """Edges whose *both* endpoints are assigned to ``level``.

    Returns sorted ``(from_id, to_id, relation)`` tuples — the same
    shape :meth:`graph_engine.graph.Graph.edges` returns.
    """
    at_level = set(assignments.atoms_at(level))
    return sorted(e for e in graph.edges()
                  if e[0] in at_level and e[1] in at_level)


def level_counts(graph, assignments):
    """``{level: atom count}`` for every level present, ladder order
    first (per the assignment set's registry), unknown levels after.
    Atoms in the graph with no assignment are not counted here; use
    ``assignments.unassigned(graph.atom_ids())`` for those.
    """
    return {level: len(assignments.atoms_at(level))
            for level in assignments.levels_present()}


def atoms_missing_from_graph(graph, assignments):
    """Assigned atom ids that are not in ``graph`` (sorted).

    An assignment naming an atom the graph does not hold is a data
    problem on the assignment side, not a graph problem — reported
    here, not fixed here.
    """
    present = set(graph.atom_ids())
    return sorted(i for i in assignments.atom_ids() if i not in present)
