"""Shared types, provenance, manifest, and error helpers for storage adapters.

Every adapter in :mod:`amacg.storage` uses these helpers so that a
record read from any of the three locations carries the same
provenance shape and every write / skip / snapshot leaves the same
manifest entry shape.

Provenance (attached to every record, read or written)::

    {"location": "local" | "dropbox" | "drive",
     "inventory_ref": "B3" | "B5" | "B9" | "B10" | "B11",
     "inventory_note": "<one line naming the inventory row>",
     "adapter": "local_sqlite" | "dropbox" | "drive",
     "adapter_version": "0.1",
     "approval_status": "in-assignment" | "proposed" | "unknown",
     "record_id": "<id>",
     "content_sha256": "<hex of canonical JSON of the payload>",
     "idempotency_key": "<uuid>" | None,
     "at": "<UTC ISO-8601>"}

Manifest entries (one JSON object per line, canonical JSON, append-only)
record every write, skip, snapshot, and verification outcome::

    {"kind": "write" | "skip" | "snapshot" | "verify" | "quarantine",
     "location": ..., "record_id": ..., "outcome": "written" | "skipped" |
     "snapshotted" | "verified" | "failed" | "quarantined",
     "reason": "<machine code>" | None,
     "content_sha256": ..., "idempotency_key": ...,
     "detail": {...}, "at": "<UTC ISO-8601>"}

Failure kinds (machine codes, shared across adapters):

* ``storage_unavailable`` — the location cannot be reached (missing
  file, facade unreachable). Read paths report this; write paths
  record a skip instead of raising where the design says so.
* ``storage_corrupt`` — integrity check / hash mismatch on a local
  copy. The copy is quarantined, never deleted, never trusted.
* ``dropbox_over_quota`` — Dropbox refuses the write (B9: 221.99%
  full, sync paused). Skip-and-record; never retry in a tight loop.
* ``dropbox_unreachable`` — the Dropbox facade cannot be reached.
  Skip-and-record, same as quota.
* ``drive_read_only`` — a write was attempted against a Drive path
  that is read-only in this adapter (Drive is read-mostly).
* ``read_only_location`` — a write was attempted against a location
  that is read-only by design (Takeout archives, B12: a frozen
  snapshot that is never modified).
* ``delete_refused`` — a delete was attempted. There is no delete
  path in this package, for any location.
* ``unsupported_location`` — the operation is not defined for this
  location (e.g. ``snapshot`` on a cloud location).
"""

import json
import os
from datetime import datetime, timezone

from amacg.canonical import canonical_json, sha256_hex

ADAPTER_VERSION = "0.1"

# The storage locations, with their authoritative inventory provenance
# (worker-B backup integration, inventory table B1–B20) and their
# approval status. This is the location registry: one record per
# location. Use :func:`register_location` to add a new location —
# do not edit this dict from adapter code.
#
# Approval statuses (owner ruling, Dec 8 ~14:00 EST):
# * "in-assignment" — the ORIGINAL FOUR (Supabase + the 3 others
#   determined from worker-B's inventory). In scope for this batch.
# * "proposed" — EXPANSIONS identified in Batch 2. PROPOSED, pending
#   owner approval. Do NOT present them as approved, and do not
#   treat a staged adapter for one as a live connection.
# * "unknown" — the second Supabase project (B20): unreviewed, no
#   adapter, never a target until reviewed.
#
# Spelling note (same owner ruling): "interphase" is a TYPO for
# "interface". There are TWO distinct interfaces, never merged:
# (a) the SIDED/SIDID interface, part of the Tri-Ladderal system;
# (b) the gateway/continuity interface — how Roger's assets (AI
# tools) access and work with the mechanisms and the storage
# locations. This package is (b): the gateway/continuity interface
# to the storage locations. The spelling "interface" is used
# everywhere in this package's docs.
LOCATIONS = {
    "supabase": {
        "adapter": "gateway_backend",
        "inventory_refs": ("B1",),
        "inventory_note": (
            "B1 Supabase AGIOS-CONTINUITY-CORE: authoritative shared "
            "continuity state (6 agios tables, 229 rows Dec 8); no "
            "backups configured; RLS deny-all. PRIMARY store — the "
            "gateway itself is its interface; no adapter in this "
            "package (SupabaseBackend is a future, gated step)"),
        "approval_status": "in-assignment",
    },
    "local": {
        "adapter": "local_sqlite",
        "inventory_refs": ("B3", "B5"),
        "inventory_note": (
            "B3 one-store agios_store.db (canonical local atom+ledger "
            "store) and B5 processing-run dual-DB pairs; Tier 1 (§2.2)"),
        "approval_status": "in-assignment",
    },
    "dropbox": {
        "adapter": "dropbox",
        "inventory_refs": ("B9",),
        "inventory_note": (
            "B9 Dropbox: corpus custody, 2,076 entries, artifact URIs "
            "point here; 221.99% full, sync paused, uploads blocked"),
        "approval_status": "in-assignment",
    },
    "drive": {
        "adapter": "drive",
        "inventory_refs": ("B10", "B11"),
        "inventory_note": (
            "B10 Drive main account (1,142 entries; Nov 18 Takeout "
            "incomplete) and B11 Drive apexoverlord147 (~900-950 items, "
            "flat, no .db files); read-mostly, never delete"),
        "approval_status": "in-assignment",
    },
    # --- EXPANSIONS (Batch 2; PROPOSED, pending owner approval) ---
    "github": {
        "adapter": "github",
        "inventory_refs": ("B14", "B15"),
        "inventory_note": (
            "B14 GitHub apex-core repo (code + staged payloads; the "
            "~280 MB agios_store.db is NOT in git) and B15 public "
            "proof-of-work repo (portfolio proof only, no continuity "
            "data). EXPANSION — proposed"),
        "approval_status": "proposed",
    },
    "staged_payloads": {
        "adapter": "staged_payloads",
        "inventory_refs": ("B13",),
        "inventory_note": (
            "B13 staged payload JSON files (tasks + events, hashes "
            "TO_BE_COMPUTED_AT_INSERT): staging files, not a backup. "
            "EXPANSION — proposed"),
        "approval_status": "proposed",
    },
    "takeout": {
        "adapter": "takeout",
        "inventory_refs": ("B12",),
        "inventory_note": (
            "B12 Takeout zips + extracted Gemini/NotebookLM trees "
            "(1.8 GB on disk); frozen snapshot, read-only. "
            "EXPANSION — proposed"),
        "approval_status": "proposed",
    },
    "phone_lenovo": {
        "adapter": "phone_lenovo",
        "inventory_refs": ("B7",),
        "inventory_note": (
            "B7 live phone + Lenovo DBs (apex_phone_build.db 10.57 GB "
            "+ continuity.db 3.05 GB, RSOS dual DB); NOT on this VM; "
            "unverified — Lenovo audit not run. EXPANSION — proposed"),
        "approval_status": "proposed",
    },
    "second_supabase": {
        "adapter": None,
        "inventory_refs": ("B20",),
        "inventory_note": (
            "B20 second Supabase project jsmsnrhumbpiqfklnvih: "
            "UNKNOWN, unreviewed, different account. NO adapter — "
            "never a target until reviewed"),
        "approval_status": "unknown",
    },
}


def register_location(name, adapter, inventory_refs, inventory_note,
                      approval_status="proposed"):
    """Add a new location record to the registry.

    This is how the location set expands: one record per location,
    with inventory provenance and an explicit approval status. A new
    location is ``"proposed"`` by default — an expansion is never
    "in-assignment" unless the owner (or the batch assignment) says
    so. ``adapter`` is the adapter module name, or None when no
    adapter exists yet (e.g. an unreviewed location). Raises
    ``ValueError`` for a duplicate name or malformed refs.
    Returns the stored record dict.
    """
    if not isinstance(name, str) or not name:
        raise ValueError("location name must be a non-empty string")
    if name in LOCATIONS:
        raise ValueError("location %r is already registered" % (name,))
    if not isinstance(adapter, str) and adapter is not None:
        raise ValueError("adapter must be a string or None")
    refs = tuple(inventory_refs)
    if not refs or not all(
            isinstance(r, str) and r.startswith("B") for r in refs):
        raise ValueError(
            "inventory_refs must be a non-empty list of inventory rows "
            "(e.g. ['B14'])")
    if approval_status not in ("in-assignment", "proposed", "unknown"):
        raise ValueError(
            "approval_status must be 'in-assignment', 'proposed', or "
            "'unknown', got %r" % (approval_status,))
    record = {
        "adapter": adapter,
        "inventory_refs": refs,
        "inventory_note": inventory_note,
        "approval_status": approval_status,
    }
    LOCATIONS[name] = record
    return record


def location_record(name):
    """Return the registry record for *name* (KeyError if unknown)."""
    return LOCATIONS[name]

# Verdict vocabulary for storage.verify (worker-B §2.7, fixed so any
# asset can parse it).
VERDICT_CURRENT = "CURRENT"
VERDICT_BEHIND = "BEHIND"
VERDICT_STALE_DUMP = "STALE-DUMP"
VERDICT_UNVERIFIED = "UNVERIFIED"
VERDICT_FAIL = "FAIL"


class StorageError(Exception):
    """A storage failure with a machine-readable code.

    ``code`` is one of the failure kinds in the module docstring;
    ``http_status`` mirrors the gateway's error mapping (400
    validation, 404 not found, 503 integrity/unavailable).
    """

    def __init__(self, code, message, http_status=503):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


def _now():
    return datetime.now(timezone.utc).isoformat()


def build_provenance(location, record_id, content_sha256,
                     idempotency_key=None, inventory_ref=None):
    """Build the provenance dict attached to every storage record."""
    info = LOCATIONS[location]
    refs = info["inventory_refs"]
    ref = inventory_ref or refs[0]
    if ref not in refs:
        raise ValueError(
            "inventory_ref %r is not valid for location %r (valid: %s)"
            % (ref, location, ", ".join(refs)))
    return {
        "location": location,
        "inventory_ref": ref,
        "inventory_note": info["inventory_note"],
        "adapter": info["adapter"],
        "adapter_version": ADAPTER_VERSION,
        "approval_status": info["approval_status"],
        "record_id": record_id,
        "content_sha256": content_sha256,
        "idempotency_key": idempotency_key,
        "at": _now(),
    }


def content_hash(payload):
    """sha256 of the canonical JSON of *payload* (dict or bytes)."""
    if isinstance(payload, bytes):
        return sha256_hex(payload)
    return sha256_hex(canonical_json(payload))


def append_manifest(manifest_path, entry):
    """Append one manifest entry (canonical JSON line) to *manifest_path*.

    Creates parent directories. The file is append-only by discipline:
    entries are never rewritten or deleted. Returns the entry dict.
    """
    entry = dict(entry)
    entry.setdefault("at", _now())
    parent = os.path.dirname(os.path.abspath(manifest_path))
    os.makedirs(parent, exist_ok=True)
    with open(manifest_path, "a", encoding="utf-8") as handle:
        handle.write(canonical_json(entry) + "\n")
    return entry


def manifest_entry(kind, location, record_id, outcome, reason=None,
                   content_sha256=None, idempotency_key=None, detail=None):
    """Build one manifest entry dict (not yet written)."""
    return {
        "kind": kind,
        "location": location,
        "record_id": record_id,
        "outcome": outcome,
        "reason": reason,
        "content_sha256": content_sha256,
        "idempotency_key": idempotency_key,
        "detail": detail or {},
        "at": _now(),
    }


def read_manifest(manifest_path):
    """Read back a manifest file as a list of entry dicts."""
    entries = []
    with open(manifest_path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                entries.append(json.loads(line))
    return entries
