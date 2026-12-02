"""Atom-to-level assignment.

An assignment binds one atom id to one ladder level, optionally with
a shape and a terminal-endpoint count (the shape-register input).
Assignments are data: the validator reads them, never writes them.

Two construction paths:

* :meth:`AssignmentSet.assign` — strict. Unknown levels and
  disallowed shapes raise :class:`ValueError` at the boundary, so bad
  data fails fast while it is being built.
* :meth:`AssignmentSet.from_records` — lenient. Builds a set from raw
  records without checking levels or shapes, so the validator has
  something real to reject (external data, a JSON file, a definition
  that changed under existing assignments).

All enumeration is sorted by atom id, so reports are deterministic
regardless of insertion order.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass

from .definitions import DEFAULT_DEFINITION
from .registry import LadderRegistry, normalize_shape


@dataclass(frozen=True)
class Assignment:
    """One atom bound to one ladder level.

    ``atom_id`` is the atom's id (fixed atom contract id, e.g.
    ``atom_<sha256[:16]>``). ``level`` is the ladder level key.
    ``shape`` is the shape name at that level, if recorded.
    ``terminal_endpoints`` is the terminal-endpoint count for the
    shape-register check, if recorded. ``source`` is free-form
    provenance (where the assignment came from), if recorded.
    """

    atom_id: str
    level: object
    shape: str | None = None
    terminal_endpoints: int | None = None
    source: str | None = None


class AssignmentSet:
    """The atom -> level bindings for one validation run."""

    def __init__(self, registry=None):
        self.registry = registry or LadderRegistry(DEFAULT_DEFINITION)
        self._by_atom = {}  # atom_id -> Assignment

    # -- strict construction -----------------------------------------
    def assign(self, atom_id, level, shape=None, terminal_endpoints=None,
               source=None):
        """Bind ``atom_id`` to ``level`` (replacing any prior binding).

        Raises ValueError for an unknown level or a shape the level
        does not allow. ``terminal_endpoints``, when given, must be a
        non-negative int.
        """
        if not self.registry.has_level(level):
            raise ValueError("assign: unknown level %r in definition %r"
                             % (level, self.registry.definition.family_id))
        shape = normalize_shape(shape)
        if shape is not None and not self.registry.shape_allowed(level, shape):
            raise ValueError(
                "assign: shape %r not allowed at level %r (allowed: %s)"
                % (shape, level,
                   ", ".join(self.registry.shapes_for(level)) or "any"))
        if terminal_endpoints is not None:
            if (not isinstance(terminal_endpoints, int)
                    or isinstance(terminal_endpoints, bool)
                    or terminal_endpoints < 0):
                raise ValueError("assign: terminal_endpoints must be a "
                                 "non-negative int, got %r"
                                 % (terminal_endpoints,))
        self._by_atom[atom_id] = Assignment(
            atom_id=atom_id, level=level, shape=shape,
            terminal_endpoints=terminal_endpoints, source=source)
        return self._by_atom[atom_id]

    # -- lenient construction (for validation of external data) ------
    @classmethod
    def from_records(cls, records, registry=None):
        """Build a set from raw record dicts without level/shape
        checks. Each record needs ``atom_id`` and ``level``; ``shape``,
        ``terminal_endpoints`` and ``source`` are optional. Use this
        for data loaded from a file or another definition, then run
        the validator — it reports what ``assign`` would have refused.
        """
        result = cls(registry=registry)
        for record in records:
            result._by_atom[record["atom_id"]] = Assignment(
                atom_id=record["atom_id"],
                level=record["level"],
                shape=normalize_shape(record.get("shape")),
                terminal_endpoints=record.get("terminal_endpoints"),
                source=record.get("source"))
        return result

    # -- reads ---------------------------------------------------------
    def assignment_for(self, atom_id):
        """The Assignment for ``atom_id``, or None."""
        return self._by_atom.get(atom_id)

    def level_of(self, atom_id):
        """The level ``atom_id`` is assigned to, or None."""
        found = self._by_atom.get(atom_id)
        return found.level if found is not None else None

    def atom_ids(self):
        """All assigned atom ids, sorted."""
        return sorted(self._by_atom)

    def assignments(self):
        """All assignments, in sorted atom-id order."""
        return [self._by_atom[i] for i in self.atom_ids()]

    def atoms_at(self, level):
        """Atom ids assigned to ``level``, sorted."""
        return sorted(a.atom_id for a in self._by_atom.values()
                      if a.level == level)

    def levels_present(self):
        """Levels with at least one atom, in ladder order where the
        level is known, unknown levels appended sorted by repr."""
        known = [k for k in self.registry.level_keys()
                 if self.atoms_at(k)]
        unknown = sorted({a.level for a in self._by_atom.values()
                          if not self.registry.has_level(a.level)},
                         key=repr)
        return known + unknown

    def unassigned(self, atom_ids):
        """Ids from ``atom_ids`` with no assignment, sorted."""
        return sorted(i for i in atom_ids if i not in self._by_atom)

    def snapshot(self):
        """A deep copy of the current assignments (what the validator
        works from — the live set is never handed to it)."""
        return copy.deepcopy(self._by_atom)

    def __len__(self):
        return len(self._by_atom)
