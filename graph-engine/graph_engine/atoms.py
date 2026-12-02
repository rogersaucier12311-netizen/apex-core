"""Atom contract for the AGIOS V1 graph engine.

Fixed atom contract (shared with the extractor and dual-DB agents):

    Atom JSON:
        id            "atom_" + sha256_hex(canonical_text)[:16]
                      (composite chain atoms use "chain_" + sha256_hex(...)[:16];
                      see graph_engine.chains)
        content       str
        content_hash  str (sha256 hex of content)
        atom_type     str
        source_path   str
        source_sha256 str
        source_offset int
        run_id        str
        extracted_at  str (ISO-8601)
        quality       {"defensive": bool, "reason": str | null}

This module validates atoms in that shape, mints stable ids, and provides
a tiny in-memory store implementing the store protocol the engine requires:

    any object with get_atom(id) -> dict | None
                    and all_atoms() -> iterable of dicts

The engine never hard-depends on another agent's store code; it only
depends on that protocol.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

REQUIRED_FIELDS = (
    "id",
    "content",
    "content_hash",
    "atom_type",
    "source_path",
    "source_sha256",
    "source_offset",
    "run_id",
    "extracted_at",
    "quality",
)


def sha256_hex(text: str) -> str:
    """SHA-256 hex digest of a UTF-8 string."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_text(text: str) -> str:
    """The extractor's canonical form: stripped, internal whitespace
    (including newlines) collapsed to single spaces. The extractor
    hashes this form for both ``id`` and ``content_hash``, so real
    extractor output has ``content_hash == sha256(canonical(content))``
    while ``sha256(raw content)`` differs whenever the content holds
    newlines or runs of spaces (6,544/7,615 atoms in the 2026-12-01
    integration run). Must match ``extractor.canonical_text``."""
    return re.sub(r"\s+", " ", text).strip()


def mint_atom_id(canonical_text: str) -> str:
    """Stable atom id: ``"atom_" + sha256_hex(canonical_text)[:16]``.

    Same canonical text always mints the same id. This is the RC-2 fix
    pattern (stable ids, not random UUIDs): a second extraction run of
    unchanged content produces the same atom, not a duplicate.
    """
    return "atom_" + sha256_hex(canonical_text)[:16]


def content_hash(content: str) -> str:
    """Full SHA-256 hex of an atom's content."""
    return sha256_hex(content)


def utc_now_iso() -> str:
    """Current UTC time as ISO-8601 (``...Z``)."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def make_atom(content, atom_type, source_path, source_sha256,
              source_offset=0, run_id="", extracted_at=None,
              canonical_text=None, defensive=False, reason=None):
    """Build a contract-shaped atom dict, minting its stable id.

    ``canonical_text`` defaults to ``content``. ``content_hash`` is always
    the SHA-256 of ``content`` itself; the id is the SHA-256 of the
    canonical text. When the two differ (e.g. canonicalisation strips
    whitespace), two atoms can share a ``content_hash`` with different
    ids -- that is exactly what the engine's ``duplicate_of`` rule detects.
    """
    canonical_text = content if canonical_text is None else canonical_text
    return {
        "id": mint_atom_id(canonical_text),
        "content": content,
        "content_hash": content_hash(content),
        "atom_type": atom_type,
        "source_path": source_path,
        "source_sha256": source_sha256,
        "source_offset": int(source_offset),
        "run_id": run_id,
        "extracted_at": extracted_at or utc_now_iso(),
        "quality": {"defensive": bool(defensive), "reason": reason},
    }


def validate_atom(atom):
    """Validate an atom dict against the fixed contract.

    Raises ValueError with a specific message on the first problem found.
    Returns the atom unchanged on success.
    """
    if not isinstance(atom, dict):
        raise ValueError("atom must be a dict, got %s" % type(atom).__name__)
    for field in REQUIRED_FIELDS:
        if field not in atom:
            raise ValueError("atom %r missing required field %r"
                             % (atom.get("id"), field))
    if not isinstance(atom["id"], str) \
            or not (atom["id"].startswith("atom_")
                    or atom["id"].startswith("chain_")):
        raise ValueError(
            "atom id must be a str starting with 'atom_' or 'chain_'")
    if not isinstance(atom["content"], str):
        raise ValueError("atom %s: content must be a str" % atom["id"])
    # Accept both hash shapes: the extractor hashes the canonical form
    # (whitespace-collapsed), while this module's own fixtures hash the
    # raw content. Either is a valid content_hash for the same content.
    if atom["content_hash"] not in (
            content_hash(atom["content"]),
            sha256_hex(canonical_text(atom["content"]))):
        raise ValueError("atom %s: content_hash does not match content"
                         % atom["id"])
    if atom["source_offset"] is not None \
            and not isinstance(atom["source_offset"], int):
        raise ValueError("atom %s: source_offset must be an int or null"
                         % atom["id"])
    quality = atom["quality"]
    if not isinstance(quality, dict) or "defensive" not in quality \
            or not isinstance(quality["defensive"], bool):
        raise ValueError("atom %s: quality.defensive must be a bool"
                         % atom["id"])
    return atom


def atom_from_json(line):
    """Parse one JSON line/object into a validated atom dict."""
    if isinstance(line, (bytes, bytearray)):
        line = line.decode("utf-8")
    if isinstance(line, str):
        atom = json.loads(line)
    else:
        atom = line
    return validate_atom(atom)


class InMemoryAtomStore:
    """Tiny in-memory store implementing the store protocol.

    Used by the engine's own tests and CLI. Production stores (the
    dual-DB agent's SQLite store, the extractor's output) only need to
    expose the same two methods.
    """

    def __init__(self, atoms=()):
        self._atoms = {}
        for atom in atoms:
            self.add(atom)

    def add(self, atom):
        validate_atom(atom)
        self._atoms[atom["id"]] = atom
        return atom

    def get_atom(self, atom_id):
        return self._atoms.get(atom_id)

    def all_atoms(self):
        return [self._atoms[k] for k in sorted(self._atoms)]
