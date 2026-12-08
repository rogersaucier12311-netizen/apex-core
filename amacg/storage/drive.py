"""Google Drive storage adapter (inventory B10/B11).

Google Drive is corpus custody, read-mostly:

* B10 — main account (``roger.saucier12311@gmail.com``): 1,142
  entries in ``drive_files.json``; holds the Nov 18 Takeout set,
  which is **incomplete** (archive 3 missing parts 001, 002, 004).
  Roadmap R-10: do not delete any Drive Takeout until a complete
  copy exists elsewhere.
* B11 — second account (``apexoverlord147@gmail.com``, "apex Drive"):
  ~900–950 items, 5.44 GB of 15 GB used, completely flat — NO
  folders anywhere — and **no .db or .sqlite files anywhere**. It
  holds no continuity state; it is a second copy of corpus material.

This adapter therefore implements:

* **Read path** — list / fetch file metadata + content hash through
  the injected facade, with provenance (inventory ref B10 or B11)
  attached. Reads of Takeout paths carry ``takeout_complete: false``
  when the facade reports the set incomplete, so a consumer never
  mistakes a partial Takeout for a complete one.
* **Write path (replicate)** — **stage-only**. A record is written
  to the facade's staging area (a local scratch dir in tests), never
  straight into Drive, and the outcome is ``staged``. Staging is the
  deliberate holding pattern: the staged copy is verifiable before
  any owner-approved upload, and nothing in this batch performs a
  live Drive upload.
* **No delete path.** ``delete()`` raises ``delete_refused``. Drive
  Takeouts are never deleted by this adapter (R-10).

No live credentials, no network calls: the adapter talks only to a
facade object implementing::

    facade.list(path) -> [{"path", "byte_size", "sha256", "account"}]
    facade.get(path) -> {"path", "byte_size", "sha256", "content": bytes,
                         "account": "main" | "apex"}
    facade.stage(path, content: bytes) -> {"path", "byte_size", "sha256",
                                           "staged_at": ...}
    facade.takeout_complete() -> bool
    facade.is_reachable() -> bool

``FakeDriveFacade`` below is the test double. A live backend
(real Drive API client) is a future, owner-approved step — it would
implement the same five methods and nothing else in this module
would change.
"""

import os

from amacg.canonical import canonical_json
from amacg.storage.common import (
    StorageError,
    append_manifest,
    build_provenance,
    content_hash,
    manifest_entry,
)


class FakeDriveFacade:
    """Test double for the Drive backend (no network, no credentials).

    ``files`` maps path -> (bytes, account) with account ``"main"``
    (B10) or ``"apex"`` (B11). ``takeout_complete`` defaults to
    False (the live Nov 18 Takeout set is incomplete, B10).
    ``staged`` records everything written through ``stage()``.
    """

    def __init__(self, files=None, takeout_complete=False, reachable=True):
        self.files = dict(files or {})
        self._takeout_complete = takeout_complete
        self.reachable = reachable
        self.staged = {}

    def is_reachable(self):
        return self.reachable

    def takeout_complete(self):
        return self._takeout_complete

    def list(self, path=""):
        if not self.reachable:
            raise ConnectionError("drive facade unreachable")
        prefix = path.rstrip("/") + "/" if path else ""
        return [{"path": p, "byte_size": len(content),
                 "sha256": content_hash(content), "account": account}
                for p, (content, account) in sorted(self.files.items())
                if p.startswith(prefix)]

    def get(self, path):
        if not self.reachable:
            raise ConnectionError("drive facade unreachable")
        if path not in self.files:
            raise KeyError("no such drive path: %r" % (path,))
        content, account = self.files[path]
        return {"path": path, "byte_size": len(content),
                "sha256": content_hash(content), "content": content,
                "account": account}

    def stage(self, path, content):
        if not self.reachable:
            raise ConnectionError("drive facade unreachable")
        self.staged[path] = bytes(content)
        return {"path": path, "byte_size": len(content),
                "sha256": content_hash(content), "staged_at": "test"}


class DriveAdapter:
    """Adapter for Google Drive (B10/B11) behind an injected facade."""

    location = "drive"

    def __init__(self, facade, manifest_path=None):
        self.facade = facade
        self.manifest_path = manifest_path
        self.manifest_entries = []

    # -- manifest ------------------------------------------------------

    def _record_manifest(self, entry):
        self.manifest_entries.append(entry)
        if self.manifest_path is not None:
            append_manifest(self.manifest_path, entry)
        return entry

    @staticmethod
    def _inventory_ref(account):
        return "B11" if account == "apex" else "B10"

    # -- read path -----------------------------------------------------

    def read(self, record_id):
        """Fetch one file's metadata + content hash via the facade.

        ``record_id`` is the Drive path. Takeout paths carry
        ``takeout_complete`` in the returned record so a partial
        Takeout is never mistaken for a complete one.
        Raises ``storage_unavailable`` (404) for a missing path or an
        unreachable facade.
        """
        if not isinstance(record_id, str) or not record_id:
            raise StorageError("validation_failed",
                               "record_id must be a non-empty string",
                               http_status=400)
        try:
            got = self.facade.get(record_id)
        except ConnectionError:
            raise StorageError(
                "storage_unavailable",
                "drive facade unreachable while reading %r"
                % (record_id,)) from None
        except KeyError:
            raise StorageError(
                "storage_unavailable",
                "no drive path %r" % (record_id,),
                http_status=404) from None
        ref = self._inventory_ref(got.get("account", "main"))
        provenance = build_provenance(
            "drive", record_id, got["sha256"], inventory_ref=ref)
        record = {"record_id": record_id,
                  "kind": "drive_file",
                  "byte_size": got["byte_size"],
                  "content_sha256": got["sha256"],
                  "content": got["content"],
                  "account": got.get("account", "main"),
                  "provenance": provenance}
        if "takeout" in record_id.lower():
            record["takeout_complete"] = self.facade.takeout_complete()
        return record

    def list_records(self, path=""):
        """List files under *path* via the facade, with provenance."""
        try:
            entries = self.facade.list(path)
        except ConnectionError:
            raise StorageError(
                "storage_unavailable",
                "drive facade unreachable while listing %r"
                % (path,)) from None
        out = []
        for entry in entries:
            ref = self._inventory_ref(entry.get("account", "main"))
            out.append({
                "record_id": entry["path"],
                "kind": "drive_file",
                "byte_size": entry["byte_size"],
                "content_sha256": entry["sha256"],
                "account": entry.get("account", "main"),
                "provenance": build_provenance(
                    "drive", entry["path"], entry["sha256"],
                    inventory_ref=ref),
            })
        return out

    # -- write path: stage-only, never a live upload -------------------

    def write(self, record, idempotency_key=None):
        """Stage one record for Drive — never upload live.

        ``record`` is ``{"record_id": <drive path>, "kind": str,
        "payload": dict}``; the payload is staged as canonical JSON
        bytes through ``facade.stage()``. Outcome is ``staged``; the
        staged copy is verifiable before any owner-approved upload,
        and no upload happens in this batch. A staged copy with the
        same idempotency key twice is a replay (no second staging).
        """
        if not isinstance(record, dict):
            raise StorageError("validation_failed",
                               "record must be a JSON object",
                               http_status=400)
        record_id = record.get("record_id")
        payload = record.get("payload")
        if not isinstance(record_id, str) or not record_id:
            raise StorageError("validation_failed",
                               "record.record_id must be a non-empty string",
                               http_status=400)
        if not isinstance(payload, dict):
            raise StorageError("validation_failed",
                               "record.payload must be a JSON object",
                               http_status=400)
        content = canonical_json(payload).encode("utf-8")
        digest = content_hash(content)
        if idempotency_key is not None:
            prior = [e for e in self.manifest_entries
                     if e.get("kind") == "write"
                     and e.get("idempotency_key") == idempotency_key]
            if prior:
                self._record_manifest(manifest_entry(
                    "write", "drive", record_id, "replayed",
                    reason="idempotency_key_replay",
                    content_sha256=digest,
                    idempotency_key=idempotency_key))
                return {"outcome": "replayed", "replayed": True,
                        "record_id": record_id,
                        "content_sha256": digest}
        try:
            stored = self.facade.stage(record_id, content)
        except ConnectionError:
            raise StorageError(
                "storage_unavailable",
                "drive facade unreachable while staging %r"
                % (record_id,)) from None
        provenance = build_provenance(
            "drive", record_id, stored["sha256"],
            idempotency_key=idempotency_key, inventory_ref="B10")
        self._record_manifest(manifest_entry(
            "write", "drive", record_id, "staged",
            content_sha256=stored["sha256"],
            idempotency_key=idempotency_key,
            detail={"staged_path": stored["path"]}))
        return {"outcome": "staged", "replayed": False,
                "record": {"record_id": record_id,
                           "kind": record.get("kind", "drive_file"),
                           "payload": payload,
                           "content_sha256": stored["sha256"],
                           "provenance": provenance}}

    # -- snapshot is not defined for Drive -----------------------------

    def snapshot(self, dest_dir, label=None):
        """Not supported: Drive is a read-mostly corpus store, not a
        snapshot destination in this batch."""
        raise StorageError(
            "unsupported_location",
            "snapshot is not defined for drive (B10/B11: read-mostly "
            "corpus custody; bulk copy is a Phase 2 decision after "
            "content-hash dedup, worker-B §2.2 Tier 3)",
            http_status=400)

    # -- verify ----------------------------------------------------------

    def verify(self):
        """Verify Drive state: reachability + Takeout completeness.

        Never reported CURRENT: no restore drill exists for any Drive
        copy (worker-B §6.2), and the Nov 18 Takeout set is
        incomplete. Verdicts: FAIL when unreachable, UNVERIFIED
        otherwise, with ``takeout_complete`` in the checks.
        """
        checks = []
        try:
            reachable = self.facade.is_reachable()
            complete = (self.facade.takeout_complete()
                        if reachable else None)
        except ConnectionError:
            reachable, complete = False, None
        checks.append({"name": "reachable", "ok": bool(reachable),
                       "detail": "reachable" if reachable
                       else "facade unreachable"})
        checks.append({"name": "takeout_complete", "ok": bool(complete),
                       "detail": {"takeout_complete": complete}})
        verdict = "FAIL" if not reachable else "UNVERIFIED"
        return {"location": "drive",
                "inventory_ref": "B10/B11",
                "verdict": verdict, "checks": checks}

    # -- no delete path --------------------------------------------------

    def delete(self, record_id):
        """Refused. Drive Takeouts are never deleted (roadmap R-10)."""
        raise StorageError(
            "delete_refused",
            "deletes are not supported for location 'drive' "
            "(B10: do not delete any Drive Takeout until a complete "
            "copy exists elsewhere)",
            http_status=400)
