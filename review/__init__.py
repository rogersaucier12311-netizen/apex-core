"""Hardware-change review mechanism (WF2-04, Batch 2).

No hardware / operating-capability change is applied without the
same triple-check the workers use. This package is that mechanism.

What it is
-----------
* :mod:`review.proposal` — the hardware-change proposal record and
  its status state machine (transitions only, never delete).
* :mod:`review.clearance` — default-deny clearance registry for the
  review workspace (``review.enter`` / ``review.move`` /
  ``review.hw`` / ``review.restricted``).
* :mod:`review.workspace` — review workspace layout + clearance-
  checked entry; hardware cases live in the ``hw/`` sub-workspace.
* :mod:`review.sandbox` — thin T1 sandbox adapter (fresh scratch
  dir, inputs only, scrubbed env, timeout, 1 MiB output cap, JSONL
  run log). Convergence point with WF2-05's workspace-factory
  sandbox is recorded in that module's docstring and in the design
  note — Batch 3 unifies them.
* :mod:`review.checks` — named, evidence-carrying review checks.
* :mod:`review.approval` — exact-plan approval records. A proposal
  with a failed check cannot be approved; enforced in code.
* :mod:`review.triple_check` — the orchestrator: two independent
  reviewers (neither the proposer) + the human/owner gate, mirroring
  workforce spec §4.

What it is NOT — the deliberate non-feature
------------------------------------------------
There is NO ``apply()`` path in this package. No function, method,
or executor applies a hardware change, executes a change, or writes
to any host. An ``approved`` proposal is a reviewed proposal
awaiting a later, owner-approved application step that does not
exist in this batch. This is an explicit design decision, recorded
in ``HARDWARE_CHANGE_REVIEW_DESIGN_2026-12-08.md`` — not an
omission. ``tests/test_no_apply.py`` asserts it: no ``apply``
callable exists anywhere in this package (outside the tests).
"""

from __future__ import annotations

REVIEW_VERSION = "review/0.1"

__all__ = ["REVIEW_VERSION"]
