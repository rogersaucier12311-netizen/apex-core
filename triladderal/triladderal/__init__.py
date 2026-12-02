"""Tri-Ladderal binding for AGIOS V1.

Public surface:

* :mod:`triladderal.definitions` — ladder definitions; the canonical
  default is Roger's Oct 15 rulings (:data:`OCT15_RULINGS`); the
  >= 8 corpus families (F-1 .. F-12) are catalogued and pluggable
  via :func:`custom_definition`.
* :mod:`triladderal.registry` — :class:`LadderRegistry` (level name
  -> shape) and the shape register
  ``(3, TRIAD): 2, (6, HEXAGON): 4, (6, HEXAGRAM): 4``.
* :mod:`triladderal.assignment` — :class:`AssignmentSet`, atom ->
  level bindings.
* :mod:`triladderal.validator` — :func:`validate`, read-only checks
  of an atom set against the ladder.
* :mod:`triladderal.graph_adapter` — level views over a
  graph-engine ``Graph``, by import, without modifying it.

Stdlib only. No network, no secrets, no mutation of anything it
validates.
"""

from .assignment import Assignment, AssignmentSet
from .definitions import (
    DEFAULT_DEFINITION,
    FAMILY_CATALOG,
    LEVEL3_EXPANSIONS,
    OCT15_RULINGS,
    LadderDefinition,
    LevelSpec,
    custom_definition,
    family_is_specified,
)
from .registry import SHAPE_REGISTER, LadderRegistry, check_shape
from .validator import ValidationReport, Violation, validate

__version__ = "0.1.0"

__all__ = [
    "Assignment",
    "AssignmentSet",
    "DEFAULT_DEFINITION",
    "FAMILY_CATALOG",
    "LEVEL3_EXPANSIONS",
    "OCT15_RULINGS",
    "SHAPE_REGISTER",
    "LadderDefinition",
    "LadderRegistry",
    "LevelSpec",
    "ValidationReport",
    "Violation",
    "__version__",
    "check_shape",
    "custom_definition",
    "family_is_specified",
    "validate",
]
