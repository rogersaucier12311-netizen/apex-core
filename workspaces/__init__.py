"""AGIOS workspaces — lab and review workspaces with workers and
sandboxes (Batch 2, WF2-05).

* :mod:`workspaces.factory` — create workspaces from a spec.
* :mod:`workspaces.roles` — the 14 workforce roles (spec §2, copied
  verbatim, not redefined).
* :mod:`workspaces.workers` — the worker record store the factory
  consumes (generation belongs to WF2-02).
* :mod:`workspaces.registry` — the JSON workspace registry beside
  the root, plus the four ``wf_*`` tables.
* :mod:`workspaces.clearance` — default-deny clearance checks.
* :mod:`workspaces.membership` — join/leave as recorded changes.
* :mod:`workspaces.sandbox` — the T1 sandbox facility (Q7 contract).
* :mod:`workspaces.handoff` — handoff records, the only thing that
  crosses a workspace boundary.

Stdlib only. See ``README.md`` in this directory.
"""

from .factory import create_workspace, load_manifest, workspace_path
from .roles import ROLES, get_role, role_ids

__all__ = [
    "create_workspace",
    "load_manifest",
    "workspace_path",
    "ROLES",
    "get_role",
    "role_ids",
]
