"""Resolver for ACLS: acronym (+ optional context/level) -> expansion.

Contract:

- ``resolve(acronym)`` returns a :class:`Resolution`.
- Known acronym with a settled expansion -> ``found=True``,
  ``expansion`` set, ``level`` and ``role`` from the registry.
- Known acronym with an UNSETTLED expansion (status ``"unresolved"``
  or ``"founder_required"``) -> ``found=True``, ``expansion=None``,
  ``candidates`` listing the attested variants (if any), and a reason
  stating whose ruling is pending. The candidates are corpus variants,
  never a pick.
- Unknown acronym -> ``found=False``, ``expansion=None``, and a reason
  stating no expansion is registered. The resolver NEVER invents an
  expansion.
- Optional ``level``: when supplied, the returned level must match the
  registry level, otherwise the resolution is a mismatch
  (``found=False``, reason states the expected level). This is how a
  caller disambiguates a homonym by ladder position.
- Optional ``context``: a free-text hint recorded on the result for
  audit purposes; it does not change the lookup (no context-dependent
  expansion is attested in the corpus, so none is implemented).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .registry import RegistryEntry, get_entry


@dataclass(frozen=True)
class Resolution:
    """The result of resolving one acronym.

    ``found`` is False for unknown acronyms AND for level mismatches.
    ``expansion`` is None whenever no expansion is settled — unknown,
    unresolved, or founder-required. Check ``status`` to tell those
    apart: ``"unknown"`` / ``"level_mismatch"`` (not found) versus the
    registry statuses (found, expansion pending).
    """

    acronym: str
    found: bool
    expansion: str | None
    level: int | None
    role: str | None
    status: str
    candidates: tuple[str, ...] = ()
    reason: str = ""
    context: str | None = None


def resolve(
    acronym: str,
    context: str | None = None,
    level: int | None = None,
) -> Resolution:
    """Resolve ``acronym`` to its expansion and ladder level.

    ``context`` is recorded on the result only. ``level``, when given,
    must match the registry level or the resolution is a mismatch.
    """
    key = acronym.strip().upper()
    entry: RegistryEntry | None = get_entry(acronym)

    if entry is None:
        return Resolution(
            acronym=key,
            found=False,
            expansion=None,
            level=None,
            role=None,
            status="unknown",
            reason=(
                f"No expansion registered for {key!r}. The resolver does "
                "not invent expansions; founder input is required."
            ),
            context=context,
        )

    if level is not None and entry.level != level:
        return Resolution(
            acronym=key,
            found=False,
            expansion=None,
            level=entry.level,
            role=entry.role,
            status="level_mismatch",
            reason=(
                f"{key!r} is registered at level {entry.level}, not "
                f"level {level}."
            ),
            context=context,
        )

    if entry.expansion is None:
        if entry.status == "unresolved":
            reason = (
                f"{key!r} is known but its expansion is unresolved — "
                "Roger's ruling is pending. Attested candidates are "
                "listed; none is picked."
            )
        else:  # founder_required
            reason = (
                f"{key!r} is known but has no attested expansion; "
                "founder input is required."
            )
        return Resolution(
            acronym=key,
            found=True,
            expansion=None,
            level=entry.level,
            role=entry.role,
            status=entry.status,
            candidates=entry.candidates,
            reason=reason,
            context=context,
        )

    return Resolution(
        acronym=key,
        found=True,
        expansion=entry.expansion,
        level=entry.level,
        role=entry.role,
        status=entry.status,
        reason=f"{key!r} resolved from the registry ({entry.status}).",
        context=context,
    )
