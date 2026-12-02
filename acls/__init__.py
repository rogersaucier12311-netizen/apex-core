"""ACLS — Acronym Continuity Ladder System (registry/resolver layer).

Skeleton only: this module is the registry + resolver + ladder-validation
layer for acronym continuity. It is NOT the full continuity mechanism.

Design basis (Roger's Oct 15 rulings, resolved — see
``~/workspace/goals/agios-v1-core-build/QUESTIONS_ANSWERED_FROM_DUAL_DB_2026-12-01.md``,
briefs A3/B5, and the A3 evidence atoms):

- SIDED = "Sided Interphase Dynamic Efficient Directed"
- SIDID = "Sided Interphase Dynamic Interlinking Directed"
- TRIAD = "Transactional Recursive Intuitive Adaptive Distruter"
  ("distruter" is Roger's spelling in the export; the corpus also records
  "Distributor" as the corrected form — see README.md, "Known divergences".)
- SIDID is level 3 on the topology ladder.

Status: SKELETON, REGISTRY/RESOLVER ONLY. The mechanism choice for ACLS
itself is STILL OPEN (brief A3): five specified shapes, one verified null
shell, zero implementations — null shell + founder seeding, CLES, IPCL,
P-12 static table + P-13 substring match, FILE 20 flat list. This module
implements the registry/resolver layer shared by all five options; it does
not pick one.

Safety property: the resolver NEVER invents an expansion. An acronym with
no registered expansion returns an explicit unknown result
(``found=False``, ``expansion=None``). A known acronym whose expansion is
unresolved (Roger's ruling pending) returns ``found=True`` with
``expansion=None`` and the candidate expansions listed — the candidates are
attested corpus variants, not a pick. Nothing this module returns authorizes
anything; expansion is lookup, not permission.

Stdlib only.
"""

from .ladder import (
    TOPOLOGY_LADDER,
    LadderIssue,
    LadderValidation,
    validate_ladder,
)
from .registry import (
    ACRONYM_REGISTRY,
    RegistryEntry,
    get_entry,
    list_acronyms,
    register_entry,
)
from .resolver import Resolution, resolve

__all__ = [
    "ACRONYM_REGISTRY",
    "TOPOLOGY_LADDER",
    "LadderIssue",
    "LadderValidation",
    "RegistryEntry",
    "Resolution",
    "get_entry",
    "list_acronyms",
    "register_entry",
    "resolve",
    "validate_ladder",
]

MODULE_VERSION = "acls/0.1.0-skeleton"
