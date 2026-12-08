"""Dropbox storage adapter (inventory B9).

Dropbox is corpus custody + the target of every Supabase
``artifact_registry.storage_uri`` (2,076 entries in
``dropbox_files.json``). Live state per the inventory (B9): Dropbox
Basic is **221.99% full**, syncing is **paused**, uploads are
**blocked**, and Dropbox warned some files will be deleted in 2027
if the account stays over limit. Worker-B §2.2 therefore rules
Dropbox OUT as a backup destination until the owner confirms
headroom; it stays a *source* to be read and a *pointer* to be
recorded.

This adapter therefore implements exactly two behaviours:

* **Read path** — fetch file metadata / content through the injected
  facade, with provenance (inventory ref B9) attached. A read never
  writes anything, anywhere.
* **Write path (replicate)** — attempted only through the facade;
  when the facade reports over-quota or unreachable, the write is
  **skipped and recorded** in the manifest
  (``dropbox_over_quota`` / ``dropbox_unreachable``) and the call
  returns a ``skipped`` outcome — it never raises, never retries in
  a tight loop, and never blocks the continuity write that asked for
  the replication. When the facade accepts the write (quota ok in a
  future, owner-confirmed state), the outcome is ``written``.

No live credentials, no network calls: the adapter talks only to a
facade object implementing::

    facade.quota() -> {"used_percent": float, "sync_paused": bool,
                       "uploads_blocked": bool}
    facade.list(path) -> [{"path", "byte_size", "sha256", ...}]
    facade.get(path) -> {"path", "byte_size", "sha256", "content": bytes}
    facade.put(path, content: bytes) -> {"path", "byte_size", "sha256"}
    facade.is_reachable() -> bool

``FakeDropboxFacade`` below is the test double. A live backend
(real Dropbox API client) is a future, owner-approved step — it
would implement the same five methods and nothing else in this
module would change.

There is no delete path: ``delete()`` raises ``delete_refused``.
Nothing is ever deleted from Dropbox to make room (worker-B §2.5:
deletion is an owner decision, D4).
"""

from amacg.storage.common import (
    StorageError,
    append_manifest,
    build_provenance,
    content_hash,
    manifest_entry,
)


class FakeDropboxFacade:
    """Test double for the Dropbox backend (no network, no credentials).

    ``files`` maps path -> bytes. ``used_percent`` defaults to 221.99
    (the live over-quota state, B9) so tests exercise the
    skip-and-record path by default; set it below 100 to simulate a
    future state with headroom. ``reachable=False`` simulates the
    account being unreachable. ``sync_paused`` / ``uploads_blocked``
    mirror the live degraded state.
    """

    def __init__(self, files=None, used_percent=221.99,
                 sync_paused=True, uploads_blocked=True, reachable=True):
        self.files = dict(files or {})
        self.used_percent = used_percent
        self.sync_paused = sync_paused
        self.uploads_blocked = uploads_blocked
        self.reachable = reachable
        self.put_calls = 0

    def quota(self):
        if not self.reachable:
            raise ConnectionError("dropbox facade unreachable")
        return {"used_percent": self.used_percent,
                "sync_paused": self.sync_paused,
                "uploads_blocked": self.uploads_blocked}

    def is_reachable(self):
        return self.reachable

    def list(self, path=""):
        if not self.reachable:
            raise ConnectionError("dropbox facade unreachable")
        prefix = path.rstrip("/") + "/" if path else ""
        return [{"path": p,
                 "byte_size": len(content),
                 "sha256": content_hash(content)}
                for p, content in sorted(self.files.items())
                if p.startswith(prefix)]

    def get(self, path):
        if not self.reachable:
            raise ConnectionError("dropbox facade unreachable")
        if path not in self.files:
            raise KeyError("no such dropbox path: %r" % (path,))
        content = self.files[path]
        return {"path": path, "byte_size": len(content),
                "sha256": content_hash(content), "content": content}

    def put(self, path, content):
        self.put_calls += 1
        if not self.reachable:
            raise ConnectionError("dropbox facade unreachable")
        if self.uploads_blocked or self.used_percent >= 100.0:
            raise IOError("dropbox over quota: uploads blocked "
                          "(used %.2f%%)" % (self.used_percent,))
        self.files[path] = bytes(content)
        return {"path": path, "byte_size": len(content),
                "sha256": content_hash(content)}


class DropboxAdapter:
    """Adapter for Dropbox (B9) behind an injected facade."""

    location = "dropbox"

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

    # -- read path -----------------------------------------------------

    def read(self, record_id):
        """Fetch one file's metadata + content hash via the facade.

        ``record_id`` is the Dropbox path. Content bytes are returned
        (facade-held only); the provenance carries the content sha256.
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
                "dropbox_unreachable",
                "dropbox facade unreachable while reading %r"
                % (record_id,)) from None
        except KeyError:
            raise StorageError(
                "storage_unavailable",
                "no dropbox path %r" % (record_id,),
                http_status=404) from None
        provenance = build_provenance(
            "dropbox", record_id, got["sha256"], inventory_ref="B9")
        return {"record_id": record_id,
                "kind": "dropbox_file",
                "byte_size": got["byte_size"],
                "content_sha256": got["sha256"],
                "content": got["content"],
                "provenance": provenance}

    def list_records(self, path=""):
        """List files under *path* via the facade, with provenance."""
        try:
            entries = self.facade.list(path)
        except ConnectionError:
            raise StorageError(
                "dropbox_unreachable",
                "dropbox facade unreachable while listing %r"
                % (path,)) from None
        out = []
        for entry in entries:
            out.append({
                "record_id": entry["path"],
                "kind": "dropbox_file",
                "byte_size": entry["byte_size"],
                "content_sha256": entry["sha256"],
                "provenance": build_provenance(
                    "dropbox", entry["path"], entry["sha256"],
                    inventory_ref="B9"),
            })
        return out

    # -- write path: skip-and-record, never block ----------------------

    def write(self, record, idempotency_key=None):
        """Replicate one record to Dropbox — or skip and record.

        ``record`` is ``{"record_id": <dropbox path>, "kind": str,
        "payload": dict}``; the payload is stored as canonical JSON
        bytes. When the facade reports over-quota / uploads blocked /
        unreachable, the write is SKIPPED: a manifest entry records
        ``dropbox_over_quota`` or ``dropbox_unreachable``, and the
        returned outcome is ``{"outcome": "skipped", ...}`` — the
        caller (the continuity write) proceeds normally. No retry
        loop, no exception, no deletion to make room.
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
        from amacg.canonical import canonical_json
        content = canonical_json(payload).encode("utf-8")
        digest = content_hash(content)
        try:
            quota = self.facade.quota()
        except ConnectionError:
            quota = None
        if quota is None or not self.facade.is_reachable():
            self._record_manifest(manifest_entry(
                "write", "dropbox", record_id, "skipped",
                reason="dropbox_unreachable", content_sha256=digest,
                idempotency_key=idempotency_key))
            return {"outcome": "skipped", "reason": "dropbox_unreachable",
                    "record_id": record_id,
                    "content_sha256": digest}
        if quota.get("uploads_blocked") or quota.get("used_percent", 0) >= 100:
            self._record_manifest(manifest_entry(
                "write", "dropbox", record_id, "skipped",
                reason="dropbox_over_quota", content_sha256=digest,
                idempotency_key=idempotency_key,
                detail={"used_percent": quota.get("used_percent"),
                        "sync_paused": quota.get("sync_paused")}))
            return {"outcome": "skipped", "reason": "dropbox_over_quota",
                    "record_id": record_id,
                    "content_sha256": digest,
                    "used_percent": quota.get("used_percent")}
        try:
            stored = self.facade.put(record_id, content)
        except (IOError, ConnectionError):
            self._record_manifest(manifest_entry(
                "write", "dropbox", record_id, "skipped",
                reason="dropbox_over_quota", content_sha256=digest,
                idempotency_key=idempotency_key))
            return {"outcome": "skipped", "reason": "dropbox_over_quota",
                    "record_id": record_id,
                    "content_sha256": digest}
        provenance = build_provenance(
            "dropbox", record_id, stored["sha256"],
            idempotency_key=idempotency_key, inventory_ref="B9")
        self._record_manifest(manifest_entry(
            "write", "dropbox", record_id, "written",
            content_sha256=stored["sha256"],
            idempotency_key=idempotency_key))
        return {"outcome": "written", "replayed": False,
                "record": {"record_id": record_id,
                           "kind": record.get("kind", "dropbox_file"),
                           "payload": payload,
                           "content_sha256": stored["sha256"],
                           "provenance": provenance}}

    # -- snapshot is not defined for Dropbox ---------------------------

    def snapshot(self, dest_dir, label=None):
        """Not supported: Dropbox is not a snapshot destination (§2.2)."""
        raise StorageError(
            "unsupported_location",
            "snapshot is not defined for dropbox (B9: over-full, "
            "sync paused — never a backup destination until the owner "
            "confirms headroom)",
            http_status=400)

    # -- verify ----------------------------------------------------------

    def verify(self):
        """Verify Dropbox state: reachability + quota, nothing more.

        A live Dropbox copy is never reported CURRENT here: no restore
        drill exists for any Dropbox copy (worker-B §6.2), and the
        account is over-full. Verdicts: FAIL when unreachable,
        UNVERIFIED otherwise (with the quota state in the checks, so
        the over-quota condition stays visible).
        """
        checks = []
        try:
            reachable = self.facade.is_reachable()
            quota = self.facade.quota() if reachable else None
        except ConnectionError:
            reachable, quota = False, None
        checks.append({"name": "reachable", "ok": bool(reachable),
                       "detail": "reachable" if reachable
                       else "facade unreachable"})
        if quota is not None:
            over = quota.get("used_percent", 0) >= 100
            checks.append({"name": "quota", "ok": not over,
                           "detail": quota})
        verdict = "FAIL" if not reachable else "UNVERIFIED"
        return {"location": "dropbox", "inventory_ref": "B9",
                "verdict": verdict, "checks": checks}

    # -- no delete path --------------------------------------------------

    def delete(self, record_id):
        """Refused. Nothing is ever deleted from Dropbox by this adapter."""
        raise StorageError(
            "delete_refused",
            "deletes are not supported for location 'dropbox' "
            "(B9: deletion is an owner decision, D4)",
            http_status=400)
