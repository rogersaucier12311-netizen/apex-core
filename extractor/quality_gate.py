#!/usr/bin/env python3
"""AGIOS atomic extractor — producer-boundary quality gate (F5 follow-on).

Validates every atom at the producer boundary, BEFORE it is written to
the atom library or handed to the store. An atom that fails the gate is
never stored as an atom: it goes to quarantine (see
:mod:`extractor.quarantine`) with its failure reasons, so it can be
inspected and re-extracted after a fix instead of silently dropped.

The gate checks exactly three things (F5):

* required fields present (id, content, content_hash, atom_type,
  source_path, source_sha256, run_id, extracted_at, extractor_version,
  confidence);
* source pointer present — a non-empty ``source_path`` AND a 64-hex
  ``source_sha256`` (an atom with no source cannot be re-extracted or
  audited, so it is not an atom);
* confidence present and in range — a number in [0, 1].

It also checks the two shape facts the gate can verify cheaply without
re-hashing: ``id`` starts with ``atom_`` and ``content_hash`` is 64 hex
chars. It does NOT re-verify that the id/hash match the content — that
is the store's contract check (``dual_db.validate_atom``), which
recomputes both. The gate's job is "is this record well-formed enough
to leave the producer", not "is this content correct".

``EXTRACTOR_VERSION`` is stamped on every atom the extractor emits, so
a bad version's atoms can be listed (and re-extracted) in one query —
``dual_db.list_by_version`` / ``dual_db list-version`` on the store
side. Bump the version whenever the extraction, splitting, typing, or
quality logic changes in a way that could change atom content.
"""

import re

__all__ = [
    "EXTRACTOR_VERSION",
    "REQUIRED_FIELDS",
    "validate_atom_record",
    "compute_confidence",
    "gate_atom",
]

# Bump on any change to extraction / splitting / typing / quality that
# could change atom content. Must match
# ``dual_db.CURRENT_EXTRACTOR_VERSION`` (the two modules duplicate the
# string by design — same pattern as ``canonical_text`` — with this
# comment as the contract).
EXTRACTOR_VERSION = "extractor/1.1"

REQUIRED_FIELDS = (
    "id",
    "content",
    "content_hash",
    "atom_type",
    "source_path",
    "source_sha256",
    "run_id",
    "extracted_at",
    "extractor_version",
    "confidence",
)

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


def validate_atom_record(raw) -> list:
    """Validate one atom record at the producer boundary.

    Returns a list of error strings; empty means the record passes.
    Every failure is a reason to quarantine, never a reason to store
    the record anyway.
    """
    errors = []
    if not isinstance(raw, dict):
        return ["atom is not a JSON object: %s" % repr(raw)[:120]]
    for field in REQUIRED_FIELDS:
        if field not in raw:
            errors.append("missing required field: %s" % field)
    if errors:
        # Missing fields make the remaining checks meaningless; report
        # the missing fields only, so the quarantine reason stays clean.
        return errors
    for field in ("id", "content", "content_hash", "atom_type",
                  "source_path", "source_sha256", "run_id",
                  "extracted_at", "extractor_version"):
        if not isinstance(raw[field], str) or not raw[field]:
            errors.append("%s: must be a non-empty string" % field)
    if isinstance(raw.get("id"), str) and not raw["id"].startswith("atom_"):
        errors.append("id: must start with 'atom_'")
    sha = raw.get("content_hash")
    if isinstance(sha, str) and not _HEX64_RE.match(sha):
        errors.append("content_hash: must be 64 hex chars")
    # Source pointer: both halves must be present and well-formed.
    src_sha = raw.get("source_sha256")
    if isinstance(src_sha, str) and not _HEX64_RE.match(src_sha):
        errors.append("source_sha256: must be 64 hex chars")
    # Confidence: present and in range.
    conf = raw.get("confidence")
    if isinstance(conf, bool) or not isinstance(conf, (int, float)):
        errors.append("confidence: must be a number in [0, 1]")
    elif not 0.0 <= conf <= 1.0:
        errors.append("confidence: %r out of range [0, 1]" % (conf,))
    return errors


def compute_confidence(detail: dict, defensive: bool) -> float:
    """Extraction-fidelity confidence for one atom, in [0, 1].

    v1 heuristic, stated not calibrated: 1.0 when the source read
    cleanly; PDF streams that failed to decode lower it by 0.05 each
    (floor 0.5) — part of the source text is provably missing. A
    ``defensive`` quality flag does NOT lower confidence: it is a
    content-quality signal (garbage / boilerplate / symbol soup), not
    an extraction-fidelity signal, and it already travels in the
    atom's ``quality`` field. A confidence of 1.0 on a defensive atom
    therefore means "we read the garbage faithfully", which is true.
    """
    failed = 0
    if isinstance(detail, dict):
        pdf = detail.get("pdf")
        if isinstance(pdf, dict):
            failed = int(pdf.get("streams_failed") or 0)
    if failed:
        return max(0.5, 1.0 - 0.05 * failed)
    return 1.0


def gate_atom(raw) -> tuple:
    """Gate one atom record. Returns ``(ok, errors)``.

    ``ok`` is True only when :func:`validate_atom_record` finds no
    errors. The caller quarantines on False and stores on True.
    """
    errors = validate_atom_record(raw)
    return (not errors, errors)
