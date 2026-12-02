"""Acronym ladder registry for ACLS.

An entry maps an acronym to its expansion, its level on the topology
ladder (when it has one), and its role. Entries carry a ``status`` so that
resolved (owner-ruled), attested-but-unconfirmed, and unresolved
(Roger's ruling pending) acronyms are never confused with each other:

- ``"owner_confirmed"`` — expansion ruled by Roger (Oct 15 rulings).
- ``"attested"`` — expansion attested in the corpus, not owner-confirmed.
- ``"unresolved"`` — acronym is known, expansion is NOT settled; the
  ``candidates`` list holds the attested variants and no pick is made.
- ``"founder_required"`` — the null-shell status: no expansion exists
  anywhere; only the founder can supply one.

Only entries with ``status == "owner_confirmed"`` or ``"attested"`` carry
a non-null ``expansion``. ``"unresolved"`` / ``"founder_required"``
entries always have ``expansion=None`` — the registry records the gap
instead of filling it.

Sources for the entries below (dual-DB report, 2026-12-01, briefs A2/A3/B4/B5):

- SIDED / SIDID / TRIAD expansions: Architecture Report Q12, RESOLVED
  (Roger, Oct 15, via the DeepSeek export); corroborated by the
  owner-confirmed Level-3 names atom.
- SIDED / SIDID / TRIAD level 3: Link 23 topology levels (T3 Triad) and
  Roger's Oct 15 rulings ("Level 3 names owner-confirmed").
- DATA / ARROW / X_FACTOR / PENTAGRAM / HEXAGON / HEXAGRAM / ANAHATA /
  SAHASRARA levels: Link 23 topology levels (T1 DATA dot, T2 ARROW,
  T3 Triad, T4 X-Factor, T5 Pentagon/Pentagram, T6 Hexagon and Hexagram)
  and the Codex ladder (Level 1 DATA -> Level 12 ANAHATA NEXUS ->
  Level 1000 SAHASRARA LILY). Roger's Oct 15 rulings: no levels between
  6 and 12; named levels 1, 2, 3, 4, 5, 6, 12, 19, 31, 50, 1000, T1, T2,
  T3, DNA.
- DATA expansion: STILL OPEN (brief B5) — three-way, Roger's call.
  Candidates recorded, no pick.
- X_FACTOR expansion word: STILL OPEN (brief B4) — "Transitional"
  (Roger's handwriting) vs "Transcendental" (generated spec + P-12 code).
  Candidates recorded, no pick.
- ACLS expansion: attested in one glossary sample (DRV-B005);
  "ACLS" appears in only 7 atoms and is elsewhere "named as [a]
  dependency and never defined". Attested, not owner-confirmed.
- PENTAGRAM vs PENTAGON at T5: the topology ladder attests T5 as
  "Pentagon/Pentagram" — the step is registered as PENTAGRAM (the form
  used in the canonical ladder sequence) with PENTAGON recorded as an
  unresolved alias. The choice is Roger's, not this module's.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Statuses an entry may carry. See module docstring.
STATUS_OWNER_CONFIRMED = "owner_confirmed"
STATUS_ATTESTED = "attested"
STATUS_UNRESOLVED = "unresolved"
STATUS_FOUNDER_REQUIRED = "founder_required"

STATUSES = (
    STATUS_OWNER_CONFIRMED,
    STATUS_ATTESTED,
    STATUS_UNRESOLVED,
    STATUS_FOUNDER_REQUIRED,
)


@dataclass(frozen=True)
class RegistryEntry:
    """One acronym in the ladder registry.

    ``expansion`` is the full expansion string, or ``None`` when no
    expansion is settled (``status`` ``"unresolved"`` /
    ``"founder_required"``). ``level`` is the topology-ladder level
    (``None`` when the acronym has no ladder level). ``role`` is a
    short plain-language role. ``candidates`` holds attested expansion
    variants for unresolved entries — recorded, never picked.
    ``provenance`` names the corpus evidence for the entry.
    """

    acronym: str
    expansion: str | None
    level: int | None
    role: str
    status: str
    candidates: tuple[str, ...] = ()
    provenance: str = ""

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise ValueError(f"unknown registry status: {self.status!r}")
        if self.status in (STATUS_UNRESOLVED, STATUS_FOUNDER_REQUIRED):
            if self.expansion is not None:
                raise ValueError(
                    f"{self.acronym}: status {self.status!r} must not "
                    "carry an expansion"
                )
        if self.status in (STATUS_OWNER_CONFIRMED, STATUS_ATTESTED):
            if not self.expansion:
                raise ValueError(
                    f"{self.acronym}: status {self.status!r} requires "
                    "an expansion"
                )


def _entry(
    acronym: str,
    expansion: str | None,
    level: int | None,
    role: str,
    status: str,
    candidates: tuple[str, ...] = (),
    provenance: str = "",
) -> RegistryEntry:
    return RegistryEntry(
        acronym=acronym,
        expansion=expansion,
        level=level,
        role=role,
        status=status,
        candidates=candidates,
        provenance=provenance,
    )


# ---------------------------------------------------------------------------
# The registry. Keys are uppercase acronyms.
# ---------------------------------------------------------------------------

ACRONYM_REGISTRY: dict[str, RegistryEntry] = {
    # --- Level 3, owner-confirmed (Roger's Oct 15 rulings, Q12 RESOLVED) ---
    "SIDED": _entry(
        acronym="SIDED",
        expansion="Sided Interphase Dynamic Efficient Directed",
        level=3,
        role="level-3 topology-ladder step; three-sided / sided form",
        status=STATUS_OWNER_CONFIRMED,
        provenance=(
            "Architecture Report Q12 RESOLVED (Roger, Oct 15, via DeepSeek "
            "export); owner-confirmed Level-3 names atom."
        ),
    ),
    "SIDID": _entry(
        acronym="SIDID",
        expansion="Sided Interphase Dynamic Interlinking Directed",
        level=3,
        role="level-3 topology-ladder step; three-sided / sided form",
        status=STATUS_OWNER_CONFIRMED,
        provenance=(
            "Architecture Report Q12 RESOLVED (Roger, Oct 15, via DeepSeek "
            "export); owner-confirmed Level-3 names atom."
        ),
    ),
    "TRIAD": _entry(
        acronym="TRIAD",
        expansion="Transactional Recursive Intuitive Adaptive Distruter",
        level=3,
        role="level-3 topology-ladder step; three-sided form",
        status=STATUS_OWNER_CONFIRMED,
        provenance=(
            "Architecture Report Q12 RESOLVED (Roger, Oct 15, via DeepSeek "
            "export); 'distruter' is Roger's spelling in the export. The "
            "corpus also records 'Distributor' as the corrected form — "
            "see README.md, 'Known divergences'."
        ),
    ),
    # --- Ladder steps whose expansions are NOT settled (Roger's call) ---
    "DATA": _entry(
        acronym="DATA",
        expansion=None,
        level=1,
        role="level-1 topology-ladder step (dot / monad)",
        status=STATUS_UNRESOLVED,
        candidates=(
            "Digital Atomic Transcribable Application",
            "Digital Atom Transcribable Application",
            "Digital Atom Transferable Application",
        ),
        provenance=(
            "Brief B5: DATA expansion three-way, STILL OPEN (R-REC-04). "
            "Candidates are the three attested variants; no pick made."
        ),
    ),
    "ARROW": _entry(
        acronym="ARROW",
        expansion=None,
        level=2,
        role="level-2 topology-ladder step",
        status=STATUS_FOUNDER_REQUIRED,
        provenance=(
            "Link 23 topology level T2; no expansion attested in the "
            "processed slice. Founder input required."
        ),
    ),
    "X_FACTOR": _entry(
        acronym="X_FACTOR",
        expansion=None,
        level=4,
        role="level-4 topology-ladder step (X-Factor)",
        status=STATUS_UNRESOLVED,
        candidates=(
            "Xeno-connected Fractal Autocatalytic Cascading Transitional "
            "Output Resonator",
            "Xeno-connected Fractal Autocatalytic Cascading Transcendental "
            "Output Resonator",
        ),
        provenance=(
            "Brief B4: X-Factor word STILL OPEN (R-REC-03). "
            "'Transitional' is Roger's handwriting; 'Transcendental' is "
            "the generated spec + P-12 code form. No pick made."
        ),
    ),
    "PENTAGRAM": _entry(
        acronym="PENTAGRAM",
        expansion=None,
        level=5,
        role="level-5 topology-ladder step",
        status=STATUS_UNRESOLVED,
        candidates=("Pentagon", "Pentagram"),
        provenance=(
            "Link 23 topology level T5 attested as 'Pentagon/Pentagram'. "
            "Registered under PENTAGRAM (the form used in the canonical "
            "ladder sequence); the Pentagon-vs-Pentagram choice is open."
        ),
    ),
    "HEXAGON": _entry(
        acronym="HEXAGON",
        expansion=None,
        level=6,
        role="level-6 topology-ladder step (six-point form)",
        status=STATUS_FOUNDER_REQUIRED,
        provenance=(
            "Link 23 topology level T6 (Hexagon and Hexagram share level "
            "6); no expansion attested in the processed slice."
        ),
    ),
    "HEXAGRAM": _entry(
        acronym="HEXAGRAM",
        expansion=None,
        level=6,
        role="level-6 topology-ladder step (six-point star form)",
        status=STATUS_FOUNDER_REQUIRED,
        provenance=(
            "Link 23 topology level T6 (Hexagon and Hexagram share level "
            "6); no expansion attested in the processed slice."
        ),
    ),
    "ANAHATA": _entry(
        acronym="ANAHATA",
        expansion=None,
        level=12,
        role="level-12 topology-ladder step (Anahata Nexus / Matrix)",
        status=STATUS_FOUNDER_REQUIRED,
        provenance=(
            "Codex ladder Level 12 (ANAHATA NEXUS); no expansion attested "
            "in the processed slice."
        ),
    ),
    "SAHASRARA": _entry(
        acronym="SAHASRARA",
        expansion=None,
        level=1000,
        role="level-1000 topology-ladder step (Sahasrara Lily)",
        status=STATUS_FOUNDER_REQUIRED,
        provenance=(
            "Codex ladder Level 1000 (SAHASRARA LILY); no expansion "
            "attested in the processed slice."
        ),
    ),
    # --- The system itself ---
    "ACLS": _entry(
        acronym="ACLS",
        expansion="Acronym Continuity Ladder System",
        level=None,
        role="the acronym-continuity system itself (this module's subject)",
        status=STATUS_ATTESTED,
        provenance=(
            "Attested in the DRV-B005 acronym glossary sample. 'ACLS' "
            "appears in only 7 atoms and is elsewhere named as a "
            "dependency and never defined — attested, not owner-confirmed."
        ),
    ),
}


def _normalize(acronym: str) -> str:
    """Normalize an acronym for lookup: strip, uppercase, collapse spaces.

    Hyphens and underscores are both accepted as separators (``X-FACTOR``
    and ``X_FACTOR`` resolve to the same entry); internal whitespace is
    collapsed to a single underscore.
    """
    return "_".join(acronym.strip().upper().replace("-", "_").split())


def get_entry(acronym: str) -> RegistryEntry | None:
    """Return the registry entry for ``acronym``, or ``None`` if unknown."""
    return ACRONYM_REGISTRY.get(_normalize(acronym))


def list_acronyms() -> list[str]:
    """Return all registered acronyms, sorted."""
    return sorted(ACRONYM_REGISTRY)


def register_entry(entry: RegistryEntry) -> None:
    """Register a new acronym (founder seeding path).

    Refuses to overwrite an existing entry: corrections go through an
    explicit removal + re-registration by the caller, so no silent
    overwrite can erase an owner-confirmed expansion. Only use this for
    founder-supplied expansions — never to guess one.
    """
    key = _normalize(entry.acronym)
    if key in ACRONYM_REGISTRY:
        raise ValueError(
            f"{entry.acronym!r} is already registered; refusing to "
            "overwrite. Remove it explicitly first if a correction is "
            "intended."
        )
    ACRONYM_REGISTRY[key] = entry
