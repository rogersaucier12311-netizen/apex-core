"""Review checks for hardware-change proposals (WF2-04, Batch 2).

Each check is a small, named, testable function returning::

    {"name": str, "result": "pass"|"fail", "evidence": str}

Checks are mechanical and evidence-carrying: a ``fail`` names the
exact defect (which field, what was wrong), so the failure can go
back to the producer with the failure written down (spec §4,
no-silent-fix). A check never mutates the proposal and never
approves anything — checks are evidence for the approval record,
not permission (scores/checks never grant permission; see
``approvals.py``).

Checks in this module (all run against the proposal record itself):

* ``schema`` — all required fields present, non-empty, right types.
* ``target_known`` — ``target_host`` names a host (non-empty; no
  placeholder wording such as "TBD"/"unknown").
* ``risk_stated`` — ``risk`` is substantive (>= 20 chars) and does
  not dismiss itself ("none", "no risk").
* ``rollback_present`` — ``rollback`` names a concrete undo
  (contains a revert/restore/undo word and is >= 20 chars).
* ``refs_present`` — at least one research ref, each a non-empty
  string (the schema already enforces this; the check re-verifies
  it as an independent review step, because the reviewer must not
  trust the submission pipeline's word).

A sandboxed check (``sandbox_smoke``) is run by the triple-check
orchestrator, not here: it proves the case sandbox can execute the
reviewer's verification command at all, and its run id is recorded
on the verdict.
"""

from __future__ import annotations

import re

_PLACEHOLDERS = ("tbd", "todo", "unknown", "n/a", "none", "tbc")
_DISMISSALS = ("none", "no risk", "no risks", "n/a", "nothing")
_UNDO_WORDS = ("revert", "restore", "undo", "roll back", "rollback",
               "reinstall", "re-image", "reimage", "swap back")


def _check(name, passed, evidence):
    return {"name": name,
            "result": "pass" if passed else "fail",
            "evidence": evidence}


def check_schema(proposal: dict) -> dict:
    """All required fields present, non-empty, right types."""
    required = ("proposal_id", "change", "target_host", "rationale",
                "expected_benefit", "risk", "rollback", "research_refs",
                "status", "submitted_by", "submitted_at")
    missing = [f for f in required if f not in proposal]
    if missing:
        return _check("schema", False,
                      "missing fields: %s" % ", ".join(missing))
    bad = [f for f in required
           if f != "research_refs"
           and (not isinstance(proposal[f], str)
                or not proposal[f].strip())]
    if bad:
        return _check("schema", False,
                      "empty or non-string fields: %s" % ", ".join(bad))
    if not isinstance(proposal["research_refs"], list) \
            or not proposal["research_refs"]:
        return _check("schema", False,
                      "research_refs must be a non-empty list")
    return _check("schema", True,
                  "all %d required fields present and non-empty"
                  % len(required))


def check_target_known(proposal: dict) -> dict:
    """target_host names a real host, not a placeholder."""
    target = str(proposal.get("target_host") or "").strip()
    if not target:
        return _check("target_known", False, "target_host is empty")
    if target.lower() in _PLACEHOLDERS:
        return _check("target_known", False,
                      "target_host is a placeholder: %r" % target)
    return _check("target_known", True,
                  "target_host names %r" % target)


def check_risk_stated(proposal: dict) -> dict:
    """risk is substantive, not a dismissal."""
    risk = str(proposal.get("risk") or "").strip()
    if len(risk) < 20:
        return _check("risk_stated", False,
                      "risk is %d chars (needs >= 20): %r"
                      % (len(risk), risk))
    if risk.lower() in _DISMISSALS:
        return _check("risk_stated", False,
                      "risk dismisses itself: %r" % risk)
    return _check("risk_stated", True,
                  "risk stated (%d chars)" % len(risk))


def check_rollback_present(proposal: dict) -> dict:
    """rollback names a concrete undo path."""
    rollback = str(proposal.get("rollback") or "").strip()
    if len(rollback) < 20:
        return _check("rollback_present", False,
                      "rollback is %d chars (needs >= 20): %r"
                      % (len(rollback), rollback))
    lowered = rollback.lower()
    if not any(word in lowered for word in _UNDO_WORDS):
        return _check("rollback_present", False,
                      "rollback names no undo action (revert/restore/undo/"
                      "swap back): %r" % rollback)
    return _check("rollback_present", True,
                  "rollback names an undo path (%d chars)" % len(rollback))


def check_refs_present(proposal: dict) -> dict:
    """At least one research ref, each a non-empty string."""
    refs = proposal.get("research_refs")
    if not isinstance(refs, list) or not refs:
        return _check("refs_present", False,
                      "research_refs is empty or not a list")
    bad = [r for r in refs
           if not isinstance(r, str) or not r.strip()]
    if bad:
        return _check("refs_present", False,
                      "%d research_refs entries are empty/non-string"
                      % len(bad))
    return _check("refs_present", True,
                  "%d research ref(s) cited" % len(refs))


CHECKS = (check_schema, check_target_known, check_risk_stated,
          check_rollback_present, check_refs_present)


def run_all_checks(proposal: dict) -> list:
    """Run every check in :data:`CHECKS` against ``proposal``."""
    return [fn(proposal) for fn in CHECKS]


def all_passed(checks: list) -> bool:
    """True only when every check result is ``pass``."""
    return bool(checks) and all(c.get("result") == "pass" for c in checks)
