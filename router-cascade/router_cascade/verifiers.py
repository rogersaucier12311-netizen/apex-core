#!/usr/bin/env python3
"""Output verifiers for the cascade (C1).

A verifier is a callable ``verify(result) -> (accepted: bool, reason: str)``.
The cascade escalates to the next candidate ONLY when the verifier
rejects the output (or the call itself fails). Built-ins are stdlib
checks — no model, no network, no LLM-as-judge (the research report
defers LLM-as-judge as the SOLE checker; a human + sentinel stay the
anchor).

Built-ins:
  schema_verifier(required_keys, types=None)
      result must be a dict with the keys present (and, when given,
      of the stated types).
  confidence_verifier(min_confidence=0.7, key="confidence")
      a numeric confidence field on the result must clear the bar.
  nonempty_verifier()
      the result must not be empty (dict / str / list / set).
  forbidden_pattern_verifier(patterns)
      reject when any regex matches the stringified result.
  all_of(*verifiers) / any_of(*verifiers)
      combine verifiers; reasons joined with "; ".

``verify_all`` runs a list and returns the first rejection (or
acceptance with all reasons). A verifier that raises is treated as a
rejection — a broken check must never silently pass an output.
"""

import re


def schema_verifier(required_keys, types=None):
    """Require dict keys (and optional types)."""
    required = tuple(required_keys)
    type_map = dict(types or {})

    def verify(result):
        if not isinstance(result, dict):
            return False, "schema: result is %s, not a dict" % type(result).__name__
        for key in required:
            if key not in result:
                return False, "schema: missing key %r" % key
            if key in type_map and not isinstance(result[key], type_map[key]):
                return False, "schema: key %r is %s, expected %s" % (
                    key, type(result[key]).__name__,
                    getattr(type_map[key], "__name__", type_map[key]))
        return True, "schema: all %d required keys present" % len(required)

    verify.__name__ = "schema_verifier(%s)" % (", ".join(required),)
    return verify


def confidence_verifier(min_confidence=0.7, key="confidence"):
    """Require a numeric confidence field >= the bar (default 0.7)."""

    def verify(result):
        if not isinstance(result, dict):
            return False, "confidence: result is not a dict"
        if key not in result:
            return False, "confidence: missing key %r" % key
        value = result[key]
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return False, "confidence: %r is not numeric" % key
        if value < min_confidence:
            return False, "confidence: %.3f < %.3f" % (value, min_confidence)
        return True, "confidence: %.3f >= %.3f" % (value, min_confidence)

    verify.__name__ = "confidence_verifier(>=%.2f)" % min_confidence
    return verify


def nonempty_verifier():
    """Reject empty results."""

    def verify(result):
        if result is None:
            return False, "nonempty: result is None"
        if hasattr(result, "__len__") and len(result) == 0:
            return False, "nonempty: result is empty"
        return True, "nonempty: result present"

    verify.__name__ = "nonempty_verifier"
    return verify


def forbidden_pattern_verifier(patterns):
    """Reject when any regex matches the stringified result."""
    compiled = [re.compile(p) for p in patterns]

    def verify(result):
        text = result if isinstance(result, str) else str(result)
        for pattern in compiled:
            if pattern.search(text):
                return False, "forbidden pattern matched: %r" % pattern.pattern
        return True, "forbidden patterns: no match"

    verify.__name__ = "forbidden_pattern_verifier(%d patterns)" % len(compiled)
    return verify


def all_of(*verifiers):
    """Every verifier must accept; first rejection wins."""

    def verify(result):
        reasons = []
        for fn in verifiers:
            accepted, reason = fn(result)
            reasons.append(reason)
            if not accepted:
                return False, "; ".join(reasons)
        return True, "; ".join(reasons)

    verify.__name__ = "all_of(%d)" % len(verifiers)
    return verify


def any_of(*verifiers):
    """At least one verifier must accept."""

    def verify(result):
        reasons = []
        for fn in verifiers:
            accepted, reason = fn(result)
            reasons.append(reason)
            if accepted:
                return True, "; ".join(reasons)
        return False, "; ".join(reasons)

    verify.__name__ = "any_of(%d)" % len(verifiers)
    return verify


def verify_all(verifiers, result):
    """Run a list of verifiers; first rejection (or acceptance).

    A verifier that raises is a rejection, never a silent pass.
    """
    reasons = []
    for fn in verifiers:
        try:
            accepted, reason = fn(result)
        except Exception as exc:  # noqa: BLE001 - a broken check rejects
            return False, "verifier %s raised %s: %s" % (
                getattr(fn, "__name__", fn), type(exc).__name__, exc)
        reasons.append(reason)
        if not accepted:
            return False, "; ".join(reasons)
    return True, "; ".join(reasons) if reasons else "no verifiers: accepted"
