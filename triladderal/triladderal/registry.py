"""Ladder-level registry and the shape register (contract checks).

The registry binds level keys to names and shapes for one ladder
definition. It is read-only after construction: a registry is built
from a :class:`definitions.LadderDefinition` and never mutated, so a
validator run cannot change what it validates against.

The shape register is the reconciled known register carried over from
the Handoff Core 0.1.0 contract (``handoff-core/agios/triladderal.py``)::

    (3, TRIAD): 2 terminal endpoints
    (6, HEXAGON): 4 terminal endpoints
    (6, HEXAGRAM): 4 terminal endpoints

It is a *contract* check, not a math validation — the Handoff Core
returns ``status: "CONTRACT_ONLY_NOT_MATH_VALIDATED"`` and so does
:func:`check_shape` here. The register covers levels 3 and 6 only;
other levels have no register entry, which is not a violation.
"""

from __future__ import annotations

from .definitions import DEFAULT_DEFINITION

# The reconciled known shape register: (level, shape) -> terminal
# endpoint count. Contract-only, not math-validated (Handoff Core
# 0.1.0). Do not extend without a reconciled source.
SHAPE_REGISTER = {
    (3, "TRIAD"): 2,
    (6, "HEXAGON"): 4,
    (6, "HEXAGRAM"): 4,
}

STATUS_CONTRACT_ONLY = "CONTRACT_ONLY_NOT_MATH_VALIDATED"


def normalize_shape(shape):
    """Upper-case, stripped shape name ("" -> None)."""
    if shape is None:
        return None
    text = str(shape).strip().upper()
    return text or None


def check_shape(level, shape, terminal_endpoints):
    """Contract-check one (level, shape, endpoint count) triple.

    Returns a dict::

        {"valid": bool, "known": bool, "level": level,
         "shape": shape, "expected": int | None,
         "actual": terminal_endpoints,
         "status": "CONTRACT_ONLY_NOT_MATH_VALIDATED"}

    ``known`` is False when (level, shape) is not in the register at
    all — the triple is then not checkable, and ``valid`` is False.
    This mirrors the Handoff Core behaviour (unknown register entry
    raises there; here it is reported so the validator can collect
    it without aborting).
    """
    shape = normalize_shape(shape)
    key = (level, shape)
    expected = SHAPE_REGISTER.get(key)
    if expected is None:
        return {"valid": False, "known": False, "level": level,
                "shape": shape, "expected": None,
                "actual": terminal_endpoints,
                "status": STATUS_CONTRACT_ONLY}
    return {"valid": expected == terminal_endpoints, "known": True,
            "level": level, "shape": shape, "expected": expected,
            "actual": terminal_endpoints,
            "status": STATUS_CONTRACT_ONLY}


class LadderRegistry:
    """Level name -> shape binding for one ladder definition.

    Constructed from a :class:`definitions.LadderDefinition` (default:
    Roger's Oct 15 rulings). All lookups are exact; unknown levels
    raise :class:`KeyError` so a typo fails loudly instead of
    silently binding to nothing.
    """

    def __init__(self, definition=None):
        self.definition = definition or DEFAULT_DEFINITION
        self._specs = {spec.key: spec for spec in self.definition.levels}

    # -- levels ------------------------------------------------------
    def level_keys(self):
        """Level keys in ladder order."""
        return self.definition.level_keys()

    def has_level(self, key):
        return key in self._specs

    def spec_for(self, key):
        """The LevelSpec for ``key``; KeyError if the level is not
        in this definition (e.g. 7-11 under the Oct 15 rulings)."""
        try:
            return self._specs[key]
        except KeyError:
            raise KeyError("level %r is not in definition %r "
                           "(named levels: %s)"
                           % (key, self.definition.family_id,
                              ", ".join(repr(k) for k in self.level_keys())))

    def name_for(self, key):
        """Canonical name of a level."""
        return self.spec_for(key).name

    def aliases_for(self, key):
        """Owner-confirmed alternate names for a level ("" if none)."""
        return self.spec_for(key).aliases

    def required_levels(self):
        """Levels the validator demands at least one atom for
        (Lines 1-6 under the Oct 15 rulings)."""
        return [spec.key for spec in self.definition.levels if spec.required]

    # -- shapes ------------------------------------------------------
    def shapes_for(self, key):
        """Allowed shape names at a level; () means unspecified."""
        return self.spec_for(key).shapes

    def shape_allowed(self, key, shape):
        """True if ``shape`` is allowed at ``key``.

        A level with no shapes listed accepts any shape (unspecified,
        not forbidden) — only levels with an explicit shape list
        restrict shapes.
        """
        allowed = self.shapes_for(key)
        if not allowed:
            return True
        return normalize_shape(shape) in allowed

    def register_entry(self, level, shape):
        """Expected terminal-endpoint count from the shape register,
        or None when (level, shape) is not registered."""
        return SHAPE_REGISTER.get((level, normalize_shape(shape)))
