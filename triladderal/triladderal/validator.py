"""Validator: check an atom set against the ladder, read-only.

The validator reports violations; it never mutates the registry, the
assignments, or the atom list. It works from a snapshot of the
assignments, so a concurrent change cannot alter a run mid-flight.

Checks (in order):

* ``FORBIDDEN_LEVEL`` (error) — an atom assigned to a level not in
  the definition. Under the Oct 15 rulings this is exactly the
  no-6--12-gap rule: levels 7-11 are not in the definition, so any
  atom bound to one is forbidden here. A different definition with
  those levels present would not flag them.
* ``MISSING_REQUIRED_LEVEL`` (error) — a required level (Lines 1-6
  under the Oct 15 rulings) has no atoms assigned.
* ``SHAPE_MISMATCH`` (error) — the atom's shape is not allowed at its
  level.
* ``SHAPE_COUNT_MISMATCH`` (error) — a terminal-endpoint count is
  recorded and disagrees with the shape register
  (``(3, TRIAD): 2``, ``(6, HEXAGON): 4``, ``(6, HEXAGRAM): 4``).
* ``UNKNOWN_SHAPE_REGISTER`` (error) — a terminal-endpoint count is
  recorded for a (level, shape) the register does not cover, so the
  count cannot be contract-checked.
* ``UNASSIGNED_ATOM`` (warning) — an atom id supplied to the run has
  no assignment. Warnings do not fail the run.
* ``GAP_12_1000_OPEN`` (open) — the definition spans 12 to 1000:
  the 12 -> 1000 intermediate set is missing / contested (C-671).
  Named intermediates (19, 31, 50) do not close it. Reported as an
  open item, never as an error, and never filled in by invention.

Severity levels: ``error`` (fails the run), ``warning`` (reported,
does not fail), ``open`` (an undecided item for Roger, does not fail).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .definitions import DEFAULT_DEFINITION
from .registry import LadderRegistry, check_shape

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"
SEVERITY_OPEN = "open"


@dataclass(frozen=True)
class Violation:
    """One finding. ``code`` is machine-readable; ``message`` is
    human-readable; ``level`` / ``atom_id`` locate it (either may be
    None for ladder-wide findings)."""

    code: str
    severity: str
    message: str
    level: object = None
    atom_id: str | None = None


@dataclass
class ValidationReport:
    """The result of one validation run."""

    violations: list = field(default_factory=list)
    definition_family: str = ""
    atoms_checked: int = 0
    atoms_assigned: int = 0

    @property
    def is_valid(self):
        """True when no error-severity violation exists. Warnings
        and open items do not fail a run."""
        return not any(v.severity == SEVERITY_ERROR
                       for v in self.violations)

    def errors(self):
        return [v for v in self.violations if v.severity == SEVERITY_ERROR]

    def warnings(self):
        return [v for v in self.violations if v.severity == SEVERITY_WARNING]

    def open_items(self):
        return [v for v in self.violations if v.severity == SEVERITY_OPEN]

    def by_code(self, code):
        return [v for v in self.violations if v.code == code]

    def summary(self):
        """Plain-dict summary (JSON-friendly)."""
        return {
            "valid": self.is_valid,
            "definition_family": self.definition_family,
            "atoms_checked": self.atoms_checked,
            "atoms_assigned": self.atoms_assigned,
            "errors": len(self.errors()),
            "warnings": len(self.warnings()),
            "open": len(self.open_items()),
            "violations": [
                {"code": v.code, "severity": v.severity,
                 "message": v.message, "level": v.level,
                 "atom_id": v.atom_id}
                for v in self.violations
            ],
        }


def validate(assignments, atom_ids=None, registry=None):
    """Validate ``assignments`` (an :class:`AssignmentSet`) against
    ``registry`` (default: Oct 15 rulings).

    ``atom_ids`` is the full atom set under consideration; ids with no
    assignment are reported as ``UNASSIGNED_ATOM`` warnings. When
    omitted, only the assigned atoms are checked.

    The function reads a snapshot of the assignments and returns a
    :class:`ValidationReport`. Nothing is mutated.
    """
    registry = registry or getattr(assignments, "registry", None) \
        or LadderRegistry(DEFAULT_DEFINITION)
    snapshot = assignments.snapshot()
    atom_ids = list(atom_ids) if atom_ids is not None \
        else sorted(snapshot)

    violations = []

    # -- per-assignment checks (sorted atom-id order: deterministic) --
    for atom_id in sorted(snapshot):
        item = snapshot[atom_id]
        level, shape = item.level, item.shape
        if not registry.has_level(level):
            violations.append(Violation(
                code="FORBIDDEN_LEVEL", severity=SEVERITY_ERROR,
                message="atom %s assigned to level %r, which is not in "
                        "definition %r (named levels: %s)"
                        % (atom_id, level, registry.definition.family_id,
                           ", ".join(repr(k)
                                    for k in registry.level_keys())),
                level=level, atom_id=atom_id))
            continue  # no further checks are meaningful for this atom
        if shape is not None and not registry.shape_allowed(level, shape):
            violations.append(Violation(
                code="SHAPE_MISMATCH", severity=SEVERITY_ERROR,
                message="atom %s: shape %r not allowed at level %r "
                        "(allowed: %s)"
                        % (atom_id, shape, level,
                           ", ".join(registry.shapes_for(level)) or "any"),
                level=level, atom_id=atom_id))
        if item.terminal_endpoints is not None:
            result = check_shape(level, shape, item.terminal_endpoints)
            if not result["known"]:
                violations.append(Violation(
                    code="UNKNOWN_SHAPE_REGISTER", severity=SEVERITY_ERROR,
                    message="atom %s: (%r, %r) is not in the shape "
                            "register, so terminal-endpoint count %r "
                            "cannot be contract-checked"
                            % (atom_id, level, shape,
                               item.terminal_endpoints),
                    level=level, atom_id=atom_id))
            elif not result["valid"]:
                violations.append(Violation(
                    code="SHAPE_COUNT_MISMATCH", severity=SEVERITY_ERROR,
                    message="atom %s: (%r, %r) expects %d terminal "
                            "endpoints, got %d"
                            % (atom_id, level, shape, result["expected"],
                               item.terminal_endpoints),
                    level=level, atom_id=atom_id))

    # -- required levels present? --------------------------------------
    for level in registry.required_levels():
        if not any(a.level == level for a in snapshot.values()):
            violations.append(Violation(
                code="MISSING_REQUIRED_LEVEL", severity=SEVERITY_ERROR,
                message="required level %r (%s) has no atoms assigned"
                        % (level, registry.name_for(level)),
                level=level))

    # -- unassigned atoms (warning only) -------------------------------
    for atom_id in sorted(set(atom_ids) - set(snapshot)):
        violations.append(Violation(
            code="UNASSIGNED_ATOM", severity=SEVERITY_WARNING,
            message="atom %s has no ladder assignment" % atom_id,
            atom_id=atom_id))

    # -- the 12 -> 1000 gap: open, never an error ----------------------
    # C-671: the intermediate level set between 12 and 1000 is
    # missing/contested. Named intermediates (19, 31, 50 under the
    # Oct 15 rulings) do NOT close it — they are named rungs, not a
    # settled complete set — so the item is reported whenever the
    # definition spans 12 to 1000.
    keys = registry.level_keys()
    if 12 in keys and 1000 in keys:
        between = [k for k in keys
                   if isinstance(k, int) and 12 < k < 1000]
        violations.append(Violation(
            code="GAP_12_1000_OPEN", severity=SEVERITY_OPEN,
            message="12 -> 1000 intermediate level set is "
                    "missing/contested (C-671); named intermediates "
                    "present: %s — the complete set is still open, "
                    "no levels invented"
                    % (", ".join(repr(k) for k in between) or "none"),
            level=1000))

    return ValidationReport(
        violations=violations,
        definition_family=registry.definition.family_id,
        atoms_checked=len(atom_ids),
        atoms_assigned=len(snapshot),
    )
