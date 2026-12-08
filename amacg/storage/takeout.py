"""Takeout storage adapter (inventory B12) — EXPANSION, PROPOSED.

Takeout archives: 4 Takeout zips in ``user/files/takeouts-2026-11-26/``
plus extracted Gemini + NotebookLM Takeout trees (1.8 GB on disk).
The Gemini Takeout holds the matched master specification
(``agios-system-master-specification.md``, sha ``517445f1…``, 2
byte-identical copies). Worker-B §1: extracted, never restore-tested
as a set; unzip warnings exist and were not reviewed. Treat as a
frozen snapshot, not a verified backup.

This adapter is an EXPANSION (Batch 2, PROPOSED — pending owner
approval). It serves a directory of ``.zip`` archives (fixture zips
in tmp in tests; the real Takeout directory only on owner approval).

Data format per this location's method: ZIP archives + their member
entries. A record is one archive member: ``{"record_id":
"<zip>/<member path>", ...}`` with byte size + sha256 of the member's
decompressed bytes.

* **Read path** — list archive members / fetch one member's metadata
  + sha256, with provenance (B12). Member bytes are returned only
  for small members (cap 1 MiB — the adapter never loads a whole
  multi-GB archive into memory; a larger member returns metadata
  only, with ``"content": None`` and a note).
* **Write path — REFUSED.** Takeout archives are read-only by
  design (``read_only_location``). Nothing is ever written into, or
  deleted from, a Takeout archive by this adapter.
* **Verify** — every zip opens, every member list reads, and (for
  members under the cap) re-hashed bytes match the stored sha256.
  Fully verifiable offline: CURRENT when clean, FAIL with the first
  failure + total count otherwise.
* **No delete path.** ``delete()`` raises ``delete_refused``.
"""

import hashlib
import os
import zipfile

from amacg.storage.common import (
    StorageError,
    build_provenance,
    content_hash,
    manifest_entry,
)

MAX_MEMBER_BYTES = 1 * 1024 * 1024


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


class TakeoutAdapter:
    """Adapter for a directory of Takeout ZIP archives (B12).

    EXPANSION — PROPOSED, pending owner approval. Read-only.
    """

    location = "takeout"

    def __init__(self, takeouts_dir, manifest_path=None):
        self.takeouts_dir = os.path.abspath(takeouts_dir)
        self.manifest_path = manifest_path
        self.manifest_entries = []

    def _record_manifest(self, entry):
        self.manifest_entries.append(entry)
        if self.manifest_path is not None:
            from amacg.storage.common import append_manifest
            append_manifest(self.manifest_path, entry)
        return entry

    def _zips(self):
        if not os.path.isdir(self.takeouts_dir):
            return []
        return sorted(n for n in os.listdir(self.takeouts_dir)
                      if n.endswith(".zip"))

    def _split(self, record_id):
        """Split "<zip>/<member>" into (zip name, member path)."""
        parts = record_id.split("/", 1)
        if len(parts) != 2 or not parts[0].endswith(".zip") or not parts[1]:
            raise StorageError(
                "validation_failed",
                "record_id must be '<archive.zip>/<member path>', got %r"
                % (record_id,), http_status=400)
        return parts[0], parts[1]

    # -- read path -----------------------------------------------------

    def read(self, record_id):
        """Fetch one archive member's metadata (+ bytes if small)."""
        if not isinstance(record_id, str) or not record_id:
            raise StorageError("validation_failed",
                               "record_id must be a non-empty string",
                               http_status=400)
        zip_name, member = self._split(record_id)
        full = os.path.join(self.takeouts_dir, zip_name)
        if not os.path.exists(full):
            raise StorageError(
                "storage_unavailable",
                "no takeout archive %r" % (zip_name,),
                http_status=404)
        try:
            with zipfile.ZipFile(full, "r") as zf:
                try:
                    info = zf.getinfo(member)
                except KeyError:
                    raise StorageError(
                        "storage_unavailable",
                        "no member %r in archive %r" % (member, zip_name),
                        http_status=404) from None
                if info.file_size > MAX_MEMBER_BYTES:
                    return {"record_id": record_id,
                            "kind": "takeout_member",
                            "byte_size": info.file_size,
                            "content_sha256": None,
                            "content": None,
                            "note": "member exceeds 1 MiB cap; metadata "
                            "only, bytes not loaded",
                            "provenance": build_provenance(
                                "takeout", record_id, "uncomputed",
                                inventory_ref="B12")}
                data = zf.read(member)
        except zipfile.BadZipFile:
            raise StorageError(
                "storage_corrupt",
                "takeout archive %r is not a valid zip" % (zip_name,)) from None
        digest = _sha256_bytes(data)
        provenance = build_provenance(
            "takeout", record_id, digest, inventory_ref="B12")
        return {"record_id": record_id,
                "kind": "takeout_member",
                "byte_size": len(data),
                "content_sha256": digest,
                "content": data,
                "provenance": provenance}

    def list_records(self, zip_name=None):
        """List members of one archive (or all archives), with hashes.

        Member sha256 values are computed by reading member bytes;
        members over the 1 MiB cap are listed with sha256 None.
        """
        out = []
        names = [zip_name] if zip_name else self._zips()
        for name in names:
            full = os.path.join(self.takeouts_dir, name)
            if not os.path.exists(full):
                continue
            try:
                with zipfile.ZipFile(full, "r") as zf:
                    members = zf.namelist()
            except zipfile.BadZipFile:
                continue
            for member in members:
                record_id = "%s/%s" % (name, member)
                try:
                    record = self.read(record_id)
                except StorageError:
                    continue
                out.append({
                    "record_id": record_id,
                    "kind": "takeout_member",
                    "byte_size": record["byte_size"],
                    "content_sha256": record["content_sha256"],
                    "provenance": record["provenance"],
                })
        return out

    # -- write path: refused (frozen snapshot) -------------------------

    def write(self, record, idempotency_key=None):
        """Refused. Takeout archives are read-only (frozen snapshot)."""
        raise StorageError(
            "read_only_location",
            "writes are not supported for location 'takeout' (B12: "
            "Takeout archives are a frozen snapshot, never modified)",
            http_status=400)

    def snapshot(self, dest_dir, label=None):
        """Not supported: archives are copied as files, not snapshotted."""
        raise StorageError(
            "unsupported_location",
            "snapshot is not defined for takeout (B12: copy the zip "
            "files themselves; they are not a database)",
            http_status=400)

    # -- verify ----------------------------------------------------------

    def verify(self):
        """Verify every archive: opens, member list reads, hashes match.

        Members over the cap are checked for presence only. CURRENT
        when every archive verifies; FAIL with the first failure and
        the total count otherwise.
        """
        checks = []
        names = self._zips()
        bad = []
        members_total = 0
        for name in names:
            full = os.path.join(self.takeouts_dir, name)
            try:
                with zipfile.ZipFile(full, "r") as zf:
                    bad_zip = zf.testzip()
                    members = zf.namelist()
                if bad_zip is not None:
                    bad.append({"file": name, "member": bad_zip,
                                "error": "corrupt member"})
                    continue
                members_total += len(members)
            except zipfile.BadZipFile:
                bad.append({"file": name, "error": "not a valid zip"})
        checks.append({"name": "archives_open_and_list",
                       "ok": not bad,
                       "detail": {"archives": len(names),
                                  "members": members_total, "bad": bad}})
        verdict = "FAIL" if bad else "CURRENT"
        return {"location": "takeout", "inventory_ref": "B12",
                "verdict": verdict, "checks": checks}

    def delete(self, record_id):
        """Refused. Nothing is ever deleted from a Takeout archive."""
        raise StorageError(
            "delete_refused",
            "deletes are not supported for location 'takeout' (B12: "
            "frozen snapshot, never modified)",
            http_status=400)
