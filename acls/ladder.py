"""Continuity check for ACLS: validate a sequence of ladder steps.

The canonical topology ladder (Link 23 levels + Codex ladder, per the
dual-DB report brief A2; Roger's Oct 15 rulings: no levels between 6
and 12)::

    DATA (1) -> ARROW (2) -> TRIAD (3) -> X_FACTOR (4) -> PENTAGRAM (5)
    -> HEXAGON (6) -> HEXAGRAM (6) -> ANAHATA (12) -> SAHASRARA (1000)

Rules:

- Every step must be a known ladder step (registered in the registry
  with a level). Unknown steps are errors.
- Levels must be non-decreasing along the sequence. HEXAGON and
  HEXAGRAM share level 6, so equal levels are allowed; a step whose
  level is LOWER than the previous step's level is out of order.
- A repeated step is an error.
- A gap is reported when a known ladder level is skipped between two
  consecutive steps — i.e. a level present in the canonical ladder
  lies strictly between the previous step's level and the next step's
  level. Because Roger's ruling states there are no levels between 6
  and 12, HEXAGRAM (6) -> ANAHATA (12) is NOT a gap. Gaps are reported
  as issues but do not by themselves make the sequence out of order;
  ``valid`` is True only when there are no issues at all.

``validate_ladder`` never invents levels: the known-level set is exactly
the levels of the canonical ladder below.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .registry import get_entry

# Canonical topology-ladder sequence, in order. Steps at the same level
# (HEXAGON / HEXAGRAM, level 6) appear in their attested order.
TOPOLOGY_LADDER: tuple[str, ...] = (
    "DATA",
    "ARROW",
    "TRIAD",
    "X_FACTOR",
    "PENTAGRAM",
    "HEXAGON",
    "HEXAGRAM",
    "ANAHATA",
    "SAHASRARA",
)

# Levels of the canonical ladder, in ascending order. Used for gap
# detection: a level is "skipped" only if it is in this set.
_KNOWN_LEVELS: tuple[int, ...] = tuple(
    sorted({get_entry(step).level for step in TOPOLOGY_LADDER})  # type: ignore[union-attr]
)


@dataclass(frozen=True)
class LadderIssue:
    """One problem found in a ladder sequence.

    ``kind`` is one of ``"unknown_step"``, ``"out_of_order"``,
    ``"repeated_step"``, ``"gap"``. ``position`` is the 0-based index
    of the offending step in the input sequence.
    """

    kind: str
    position: int
    step: str
    detail: str


@dataclass(frozen=True)
class LadderValidation:
    """Result of validating a ladder sequence.

    ``valid`` is True only when there are no issues of any kind.
    ``ordered`` is True when no step is out of order or repeated
    (a sequence can be ordered yet have gaps, or contain an unknown
    step — those are separate issue kinds).
    """

    steps: tuple[str, ...]
    valid: bool
    ordered: bool
    issues: tuple[LadderIssue, ...] = ()
    gaps: tuple[LadderIssue, ...] = ()

    @property
    def errors(self) -> tuple[LadderIssue, ...]:
        """Issues that are not gaps (unknown, out-of-order, repeated)."""
        return tuple(i for i in self.issues if i.kind != "gap")


def validate_ladder(steps: list[str] | tuple[str, ...]) -> LadderValidation:
    """Validate ``steps`` against the canonical topology ladder."""
    normalized = tuple(s.strip().upper() for s in steps)
    issues: list[LadderIssue] = []
    gaps: list[LadderIssue] = []
    seen: set[str] = set()
    prev_level: int | None = None
    prev_step: str | None = None

    for pos, step in enumerate(normalized):
        entry = get_entry(step)
        if entry is None or entry.level is None:
            issues.append(
                LadderIssue(
                    kind="unknown_step",
                    position=pos,
                    step=step,
                    detail=f"{step!r} is not a known ladder step.",
                )
            )
            # Keep prev_level/prev_step from the last known step, so
            # ordering is still checked across the unknown step.
            continue

        if step in seen:
            issues.append(
                LadderIssue(
                    kind="repeated_step",
                    position=pos,
                    step=step,
                    detail=f"{step!r} already appeared earlier in the sequence.",
                )
            )
        seen.add(step)

        level = entry.level
        if prev_level is not None:
            if level < prev_level:
                issues.append(
                    LadderIssue(
                        kind="out_of_order",
                        position=pos,
                        step=step,
                        detail=(
                            f"{step!r} is level {level}, below the "
                            f"previous step {prev_step!r} at level "
                            f"{prev_level}."
                        ),
                    )
                )
            else:
                skipped = [
                    lv
                    for lv in _KNOWN_LEVELS
                    if prev_level < lv < level
                ]
                if skipped:
                    gap = LadderIssue(
                        kind="gap",
                        position=pos,
                        step=step,
                        detail=(
                            f"Level(s) {skipped} skipped between "
                            f"{prev_step!r} (level {prev_level}) and "
                            f"{step!r} (level {level})."
                        ),
                    )
                    gaps.append(gap)
                    issues.append(gap)
        prev_level = level
        prev_step = step

    ordered = not any(
        i.kind in ("out_of_order", "repeated_step") for i in issues
    )
    return LadderValidation(
        steps=normalized,
        valid=len(issues) == 0,
        ordered=ordered,
        issues=tuple(issues),
        gaps=tuple(gaps),
    )
