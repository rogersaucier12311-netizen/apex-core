"""AMACG storage adapters — the storage locations, behind the gateway.

Spelling / interface ruling (owner, Dec 8 ~14:00 EST): "interphase"
is a TYPO for "interface". There are TWO distinct interfaces, never
merged: (a) the SIDED/SIDID interface, part of the Tri-Ladderal
system; (b) the gateway/continuity interface — how Roger's assets
(AI tools) access and work with the mechanisms and the storage
locations. This package is (b). The spelling "interface" is used
everywhere in this package's docs.

THE ORIGINAL FOUR (in-assignment — worker-B inventory B1–B20, tiers
§2.2):

* ``supabase`` — Supabase AGIOS-CONTINUITY-CORE (B1), the PRIMARY
  authoritative store. No adapter in this package: the gateway
  itself is its interface (a SupabaseBackend is a future, gated
  step).
* ``local``   — local SQLite stores: one-store ``agios_store.db`` (B3)
  and the processing-run dual-DB pairs (B5). Tier 1 in §2.2.
* ``dropbox`` — Dropbox (B9): corpus custody + the target of every
  Supabase ``artifact_registry.storage_uri``. 221.99% full, sync
  paused, uploads blocked. Read/pointer role only; never a backup
  destination until the owner confirms headroom (§2.2).
* ``drive``   — Google Drive, main account (B10) and second account
  ``apexoverlord147`` (B11): corpus custody, read-mostly; the Nov 18
  Takeout set is incomplete. Never delete.

EXPANSIONS (Batch 2 — PROPOSED, pending owner approval; adapters
staged only, never presented as approved or live):

* ``github`` — GitHub repos as code/staged-payload stores: apex-core
  (B14) and proof-of-work (B15). Stage-only, never push.
* ``staged_payloads`` — staged payload JSON files (B13). New files
  only, never overwrite; a staging file, not a backup.
* ``takeout`` — Takeout archives (B12). Frozen snapshot, read-only.
* ``phone_lenovo`` — live phone/Lenovo DBs (B7, 10.57 GB + 3.05 GB).
  Not on this VM: unreachable is skip-and-record, never a block.
* ``second_supabase`` — second Supabase project (B20). UNKNOWN,
  unreviewed: NO adapter, never a target until reviewed.

Design goal (owner ruling): maximum access paths — any asset keeps
working from whichever location it can reach, work from, and
update/upload into. Each location formats data per its own
method/asset (SQLite rows; canonical-JSON files; staged payload
JSON; zip members; repo files). New locations join through the
registry: :func:`amacg.storage.common.register_location` adds a
location record (provenance + approval status), and
:func:`amacg.storage.registry.register_backend` binds an adapter
instance to it. See ``amacg/docs/STORAGE_ADAPTERS_2026-12-08.md``.

Rules that hold for every adapter in this package:

* Stdlib only. No network calls. No live credentials. No live writes
  anywhere: cloud adapters talk only to an injected facade object
  (``FakeDropboxFacade`` / ``FakeDriveFacade`` in tests); a live
  backend is a future, owner-approved step, not this batch.
* Every record carries provenance (see :mod:`amacg.storage.common`):
  location, inventory row, adapter + version, content sha256, and the
  idempotency key when one was supplied.
* Idempotency reuses the gateway's own mechanism
  (``amacg.gateway.service`` idempotency tables) — no second key
  scheme is invented. See :mod:`amacg.storage.dispatch`.
* Failure is recorded, never silent, and never blocks the continuity
  write: a quota/unreachable cloud target yields a ``skipped`` outcome
  in the manifest, not an exception.
* Local SQLite snapshots use the SQLite online-backup API
  (``Connection.backup()``) — never ``cp`` on a live WAL-mode DB,
  which silently drops committed transactions still in ``-wal``.
* Nothing in this package deletes. There is no delete path for Drive
  or Dropbox records, and a corrupt snapshot is quarantined
  (renamed), never deleted.

Wiring: this package does NOT modify ``amacg/gateway/service.py``.
:func:`amacg.storage.dispatch.storage_dispatch` is a parallel entry
point for the four ``storage.*`` operations, mirroring
``service.dispatch`` (permission check, idempotency replay, one audit
entry per call). Backends are registered with
:mod:`amacg.storage.registry`.

Status: STAGED CODE ONLY. Exercised by ``amacg/tests/test_storage_*.py``
against scratch SQLite copies in tmp and fake cloud facades. Not
deployed, not connected to any live account.
"""

from amacg.storage.common import (
    ADAPTER_VERSION,
    LOCATIONS,
    StorageError,
    build_provenance,
    location_record,
    register_location,
)
from amacg.storage.registry import (
    clear_backends,
    get_backend,
    list_backends,
    register_backend,
)

__all__ = [
    "ADAPTER_VERSION",
    "LOCATIONS",
    "StorageError",
    "build_provenance",
    "clear_backends",
    "get_backend",
    "list_backends",
    "location_record",
    "register_backend",
    "register_location",
]
