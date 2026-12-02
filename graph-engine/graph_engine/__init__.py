"""AGIOS V1 graph engine.

The working graph core for atoms: typed directed edges, traversal,
paths, components, chains, and SQLite persistence. Stdlib only.
"""

from .atoms import InMemoryAtomStore, make_atom, mint_atom_id, validate_atom
from .chains import chain_id, make_chain_atom, materialize_chain
from .graph import Graph
from .linking import build_graph
from .persistence import load, save

__all__ = [
    "Graph",
    "InMemoryAtomStore",
    "build_graph",
    "chain_id",
    "load",
    "make_atom",
    "make_chain_atom",
    "materialize_chain",
    "mint_atom_id",
    "save",
    "validate_atom",
]
__version__ = "0.1.0"
