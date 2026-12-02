"""Tri-Ladderal binding — ladder definitions.

A ladder definition is the parameterizable unit of this module. Roger's
Oct 15 rulings fix the *canonical* level set (see :data:`OCT15_RULINGS`),
but the corpus attests >= eight further definition families (C-202:
F-1 .. F-8, plus F-9 .. F-12 kept separate) and no owner decision names
one of them canonical. So a definition is data, not code: the registry
and validator below take whichever definition is supplied, and the
Oct 15 rulings are simply the default instance.

Canonical facts baked into :data:`OCT15_RULINGS` (A2 brief,
``QUESTIONS_ANSWERED_FROM_DUAL_DB_2026-12-01.md``):

* Named levels: 1, 2, 3, 4, 5, 6, 12, 19, 31, 50, 1000, T1, T2, T3, DNA.
* No levels between 6 and 12 (Roger's ruling).
* Lines 1-6 attested on paper: 1 DATA dot, 2 Arrow, 3 Triad, 4 X-Factor,
  5 Pentagram, 6 Hexagon / Hexagram. Line 4 is in the master file
  section 14.2 and in the Photos burst (page A31); Lines 5-6 on pages
  A32-A33.
* Level-3 names owner-confirmed: SIDED, SIDID, TRIAD — with the
  expansions resolved (A3 brief): SIDED = Sided Interphase Dynamic
  Efficient Directed; SIDID = Sided Interphase Dynamic Interlinking
  Directed; TRIAD = Transactional Recursive Intuitive Adaptive
  Distributor ("distruter" is Roger's spelling in the export).
* The 12 -> 1000 intermediate set is missing / contested (C-671).
  It is reported by the validator as OPEN, never invented.

Still open (parameterized, not hard-coded here):

* Which of the >= 8 definition families is canonical (Roger's call).
* The X-Factor word: "Transitional" (Roger's handwriting) vs
  "Transcendental" (generated spec + P-12 code) — B4, Roger's ruling.
* The DATA expansion: "Transcribable" vs "Transferable" — B5.
* The spelling fork "Tri-Ladderal" vs "Tri-Ladderral" (double-r).
* F-2 vs F-4: possibly one family restated, explicitly NOT merged.
* TETRAN / TETRINE order (C-672), "Sira" stage vs Sahasrara (C-675).
"""

from __future__ import annotations

from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Level keys
# ---------------------------------------------------------------------------
# Numeric levels are ints; post-1000 levels are strings, in canonical
# order: T1, T2, T3 above Sahasrara Lily (1000), before DNA.

LEVEL_ORDER = [1, 2, 3, 4, 5, 6, 12, 19, 31, 50, 1000, "T1", "T2", "T3", "DNA"]

# Attestation kinds. "paper" = attested on paper (handwriting / photos);
# "ruling" = Roger's Oct 15 ruling; "doctrine" = doctrine-level, not
# paper-attested (Lines 1-2 dot/arrow and the 12/1000/T-levels per A2).
ATTESTATION_PAPER = "paper"
ATTESTATION_RULING = "ruling"
ATTESTATION_DOCTRINE = "doctrine"


@dataclass(frozen=True)
class LevelSpec:
    """One rung of a ladder definition.

    ``key`` is the level identifier (int, or "T1"/"T2"/"T3"/"DNA").
    ``name`` is the level's canonical name under this definition.
    ``shapes`` is the tuple of shape names allowed at this level; an
    empty tuple means "shape unspecified for this level" (the shape
    register only covers levels 3 and 6 — see :mod:`registry`).
    ``attestation`` records how the level is evidenced.
    ``line`` is the Line number (1-6) where one applies, else None.
    ``required`` marks levels the validator demands at least one atom
    for. Default: the paper-attested Lines 1-6.
    ``aliases`` carries owner-confirmed alternate names for the level
    (e.g. the three Level-3 names).
    """

    key: object
    name: str
    shapes: tuple = ()
    attestation: str = ATTESTATION_DOCTRINE
    line: int | None = None
    required: bool = False
    aliases: tuple = ()


@dataclass(frozen=True)
class LadderDefinition:
    """A complete, pluggable Tri-Ladderal definition.

    ``family_id`` names the definition family: "oct15-rulings" for the
    canonical default, or "F-1" .. "F-12" (and beyond) for the corpus
    families. ``levels`` is the ordered rung list; order is the ladder
    order, not sorted order. ``notes`` records provenance and open
    questions attached to the definition.
    """

    family_id: str
    name: str
    levels: tuple
    notes: tuple = ()

    def level_keys(self):
        """Level keys in ladder order."""
        return [spec.key for spec in self.levels]

    def spec_for(self, key):
        """The :class:`LevelSpec` for ``key``, or None."""
        for spec in self.levels:
            if spec.key == key:
                return spec
        return None

    def has_level(self, key):
        return self.spec_for(key) is not None


# ---------------------------------------------------------------------------
# The canonical default: Roger's Oct 15 rulings
# ---------------------------------------------------------------------------

OCT15_RULINGS = LadderDefinition(
    family_id="oct15-rulings",
    name="Roger's Oct 15 rulings (canonical default)",
    levels=(
        LevelSpec(1, "DATA", shapes=("DOT",), attestation=ATTESTATION_DOCTRINE,
                  line=1, required=True),
        LevelSpec(2, "ARROW", shapes=("ARROW",), attestation=ATTESTATION_DOCTRINE,
                  line=2, required=True),
        LevelSpec(3, "TRIAD", shapes=("TRIAD",), attestation=ATTESTATION_PAPER,
                  line=3, required=True,
                  aliases=("SIDED", "SIDID", "TRIAD")),
        LevelSpec(4, "X-FACTOR", shapes=("X-FACTOR",),
                  attestation=ATTESTATION_PAPER, line=4, required=True),
        LevelSpec(5, "PENTAGRAM", shapes=("PENTAGRAM",),
                  attestation=ATTESTATION_PAPER, line=5, required=True),
        LevelSpec(6, "HEXAGON", shapes=("HEXAGON", "HEXAGRAM"),
                  attestation=ATTESTATION_PAPER, line=6, required=True,
                  aliases=("HEXAGON", "HEXAGRAM")),
        LevelSpec(12, "ANAHATA", shapes=(), attestation=ATTESTATION_DOCTRINE),
        LevelSpec(19, "LEVEL-19", shapes=(), attestation=ATTESTATION_RULING),
        LevelSpec(31, "LEVEL-31", shapes=(), attestation=ATTESTATION_RULING),
        LevelSpec(50, "LEVEL-50", shapes=(), attestation=ATTESTATION_RULING),
        LevelSpec(1000, "SAHASRARA", shapes=("SAHASRARA",),
                  attestation=ATTESTATION_DOCTRINE),
        LevelSpec("T1", "T1", shapes=(), attestation=ATTESTATION_RULING),
        LevelSpec("T2", "T2", shapes=(), attestation=ATTESTATION_RULING),
        LevelSpec("T3", "T3", shapes=(), attestation=ATTESTATION_RULING),
        LevelSpec("DNA", "DNA", shapes=(), attestation=ATTESTATION_RULING),
    ),
    notes=(
        "Named levels 1, 2, 3, 4, 5, 6, 12, 19, 31, 50, 1000, T1, T2, "
        "T3, DNA (Roger, Oct 15).",
        "No levels between 6 and 12 (Roger, Oct 15).",
        "Lines 3-6 on paper (Line 4: master file s14.2, Photos burst "
        "A31; Lines 5-6: pages A32-A33). Lines 1-2 (dot/arrow) and the "
        "12/1000/T-levels remain doctrine-level.",
        "12 -> 1000 intermediate set missing/contested (C-671): open, "
        "not invented.",
        "Level-3 expansions resolved: SIDED = Sided Interphase Dynamic "
        "Efficient Directed; SIDID = Sided Interphase Dynamic "
        "Interlinking Directed; TRIAD = Transactional Recursive "
        "Intuitive Adaptive Distributor.",
        "Open: X-Factor word (Transitional vs Transcendental, B4); "
        "DATA expansion (Transcribable vs Transferable, B5); "
        "Tri-Ladderal vs Tri-Ladderral spelling; F-2 vs F-4 merge.",
    ),
)

# The default definition used when none is supplied.
DEFAULT_DEFINITION = OCT15_RULINGS

# Level-3 name -> resolved expansion (owner-confirmed, A3 brief).
LEVEL3_EXPANSIONS = {
    "SIDED": "Sided Interphase Dynamic Efficient Directed",
    "SIDID": "Sided Interphase Dynamic Interlinking Directed",
    "TRIAD": "Transactional Recursive Intuitive Adaptive Distributor",
}

# ---------------------------------------------------------------------------
# The >= 8 definition families (C-202) — known by name only
# ---------------------------------------------------------------------------
# These families are attested in the corpus but no owner decision names
# one canonical, and none of them ships here with a level list. They are
# catalogued so a definition choice plugs in later; constructing a
# LadderDefinition for one of them is the parameterized path (see
# custom_definition() below). "specified" is False for every family:
# no level data for it exists in this module.

FAMILY_CATALOG = {
    "F-1": "config-list three ladders",
    "F-2": "Ricci / Topos / Amplituhedron tiers",
    "F-3": "9-level shape ladder",
    "F-4": "idx 241 three-tier design paper",
    "F-5": "11-anchor ladder",
    "F-6": "6-level recursive ladder",
    "F-7": "5-shape registry",
    "F-8": "B009 idx 081 prose definition",
    "F-9": "B004 new 8-level Topology Ladder",
    "F-10": "P-12 ladders-as-data with 15-entry algorithm ladder",
    "F-11": "DRV-B007 6-level cubic ladder",
    "F-12": "SymbolLadder 13 bands",
}

# F-2 vs F-4 may be one family restated in two batches (same tier
# content) — explicitly NOT merged here; the merge is Roger's call.
FAMILY_MERGE_OPEN = ("F-2", "F-4")


def family_is_specified(family_id):
    """True only if this module carries level data for the family.

    Today only "oct15-rulings" is specified. Every F-1 .. F-12 family
    is known by name and description only.
    """
    return family_id == OCT15_RULINGS.family_id


def custom_definition(family_id, name, levels, notes=()):
    """Build a pluggable definition for any family or new proposal.

    ``levels`` is an iterable of :class:`LevelSpec` (or of
    ``(key, name)`` / ``(key, name, shapes)`` tuples, converted here).
    This is the parameterized path: a definition choice plugs in by
    constructing one of these and passing it to
    :class:`registry.LadderRegistry` and :func:`validator.validate`,
    instead of hard-coding one family.
    """
    specs = []
    for item in levels:
        if isinstance(item, LevelSpec):
            specs.append(item)
        elif isinstance(item, tuple) and len(item) == 2:
            key, level_name = item
            specs.append(LevelSpec(key, level_name))
        elif isinstance(item, tuple) and len(item) == 3:
            key, level_name, shapes = item
            specs.append(LevelSpec(key, level_name, shapes=tuple(shapes)))
        else:
            raise ValueError("bad level entry %r (want LevelSpec or "
                             "(key, name) / (key, name, shapes) tuple)" % (item,))
    return LadderDefinition(family_id=family_id, name=name,
                            levels=tuple(specs), notes=tuple(notes))
