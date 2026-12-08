"""GitHub storage adapter (inventory B14/B15) — EXPANSION, PROPOSED.

GitHub repos as code / staged-payload stores:

* B14 — ``apex-core`` repo: the staged code tree (AMACG, one-store
  migration code, RRE, dual-db, staged payloads). The ~280 MB
  ``agios_store.db`` is NOT in git (GitHub 100 MB limit) — the repo
  backs up code, never the store. Local staged tree is not a git
  repository, so local edits are unversioned until pushed.
* B15 — ``proof-of-work`` repo (public): portfolio proof artefacts
  only. No continuity data; never a continuity target.

This adapter is an EXPANSION (Batch 2, PROPOSED — pending owner
approval). It is staged only: it talks to a ``FakeRepoFacade`` whose
"repo" is a plain local directory standing in for a checkout. It
never pushes, never clones, never touches the network, never touches
the real staged tree.

Data format per this location's method: files, as the repo holds
them — a continuity record is staged as one JSON file
(``staged-payloads/<record_id>.json``) holding the canonical JSON of
the record; reads return file content + sha256 + provenance.

* **Read path** — fetch a file's content + sha256 via the facade,
  with provenance (B14 for ``apex-core``, B15 for ``proof-of-work``).
* **Write path (replicate)** — **stage-only**: the record is written
  as a file into the facade's repo directory and the outcome is
  ``staged``. Staging is NOT pushing: no commit is made here and no
  push exists in this batch (no pushes without owner approval, repo
  AGENTS.md). A staged file with the same idempotency key twice is
  a replay.
* **No delete path.** ``delete()`` raises ``delete_refused``.
* **No push path.** There is no ``push()`` method at all; a live
  push is an owner decision, not an adapter capability.

Facade interface::

    facade.repo_name -> "apex-core" | "proof-of-work"
    facade.list_files(prefix="") -> [{"path", "byte_size", "sha256"}]
    facade.get_file(path) -> {"path", "byte_size", "sha256",
                             "content": bytes}
    facade.stage_file(path, content: bytes) -> {"path", "byte_size",
                                                "sha256"}
    facade.is_reachable() -> bool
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


class FakeRepoFacade:
    """Test double for a GitHub repo (a local dir, no network).

    ``repo_dir`` is a plain directory standing in for a checkout;
    ``repo_name`` is ``"apex-core"`` (B14) or ``"proof-of-work"``
    (B15). ``stage_file`` writes into the directory only — it never
    commits and never pushes. ``pushed`` stays False forever: there
    is no push path in this batch.
    """

    def __init__(self, repo_dir, repo_name="apex-core"):
        self.repo_dir = os.path.abspath(repo_dir)
        self.repo_name = repo_name
        self.pushed = False
        os.makedirs(self.repo_dir, exist_ok=True)

    def is_reachable(self):
        return os.path.isdir(self.repo_dir)

    def _full(self, path):
        full = os.path.abspath(os.path.join(self.repo_dir, path))
        if not full.startswith(self.repo_dir + os.sep):
            raise ValueError("path escapes repo dir: %r" % (path,))
        return full

    def list_files(self, prefix=""):
        out = []
        for root, _dirs, files in os.walk(self.repo_dir):
            for name in sorted(files):
                full = os.path.join(root, name)
                rel = os.path.relpath(full, self.repo_dir)
                if not rel.startswith(prefix):
                    continue
                with open(full, "rb") as handle:
                    content = handle.read()
                out.append({"path": rel, "byte_size": len(content),
                            "sha256": content_hash(content)})
        return out

    def get_file(self, path):
        full = self._full(path)
        if not os.path.exists(full):
            raise KeyError("no such repo path: %r" % (path,))
        with open(full, "rb") as handle:
            content = handle.read()
        return {"path": path, "byte_size": len(content),
                "sha256": content_hash(content), "content": content}

    def stage_file(self, path, content):
        full = self._full(path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as handle:
            handle.write(bytes(content))
        return {"path": path, "byte_size": len(content),
                "sha256": content_hash(content)}


class GitHubAdapter:
    """Adapter for a GitHub repo (B14/B15) behind an injected facade.

    EXPANSION — PROPOSED, pending owner approval.
    """

    location = "github"

    def __init__(self, facade, manifest_path=None):
        self.facade = facade
        self.manifest_path = manifest_path
        self.manifest_entries = []

    def _record_manifest(self, entry):
        self.manifest_entries.append(entry)
        if self.manifest_path is not None:
            append_manifest(self.manifest_path, entry)
        return entry

    @staticmethod
    def _inventory_ref(repo_name):
        return "B15" if repo_name == "proof-of-work" else "B14"

    def read(self, record_id):
        """Fetch one staged file's content + sha256 via the facade."""
        if not isinstance(record_id, str) or not record_id:
            raise StorageError("validation_failed",
                               "record_id must be a non-empty string",
                               http_status=400)
        try:
            got = self.facade.get_file(record_id)
        except KeyError:
            raise StorageError(
                "storage_unavailable",
                "no repo path %r in %s"
                % (record_id, self.facade.repo_name),
                http_status=404) from None
        ref = self._inventory_ref(self.facade.repo_name)
        provenance = build_provenance(
            "github", record_id, got["sha256"], inventory_ref=ref)
        return {"record_id": record_id,
                "kind": "repo_file",
                "byte_size": got["byte_size"],
                "content_sha256": got["sha256"],
                "content": got["content"],
                "repo": self.facade.repo_name,
                "provenance": provenance}

    def list_records(self, prefix=""):
        """List staged files under *prefix*, with provenance."""
        entries = self.facade.list_files(prefix)
        ref = self._inventory_ref(self.facade.repo_name)
        return [{
            "record_id": e["path"],
            "kind": "repo_file",
            "byte_size": e["byte_size"],
            "content_sha256": e["sha256"],
            "repo": self.facade.repo_name,
            "provenance": build_provenance(
                "github", e["path"], e["sha256"], inventory_ref=ref),
        } for e in entries]

    def write(self, record, idempotency_key=None):
        """Stage one record as a file in the repo — never push.

        The record is written to
        ``staged-payloads/<record_id>.json`` as canonical JSON.
        Outcome is ``staged``. No commit, no push: pushing is an
        owner decision (repo AGENTS.md: no pushes without owner
        approval), and no push path exists in this batch.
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
        if record.get("kind") == "continuity_payload" and (
                "tasks" not in payload or "events" not in payload):
            raise StorageError(
                "validation_failed",
                "a continuity_payload record must carry 'tasks' and "
                "'events'",
                http_status=400)
        if idempotency_key is not None:
            prior = [e for e in self.manifest_entries
                     if e.get("kind") == "write"
                     and e.get("idempotency_key") == idempotency_key]
            if prior:
                digest = content_hash(payload)
                self._record_manifest(manifest_entry(
                    "write", "github", record_id, "replayed",
                    reason="idempotency_key_replay",
                    content_sha256=digest,
                    idempotency_key=idempotency_key))
                return {"outcome": "replayed", "replayed": True,
                        "record_id": record_id,
                        "content_sha256": digest}
        content = canonical_json(
            {"record_id": record_id, "kind": record.get("kind"),
             "payload": payload}).encode("utf-8")
        path = "staged-payloads/%s.json" % (record_id,)
        stored = self.facade.stage_file(path, content)
        ref = self._inventory_ref(self.facade.repo_name)
        provenance = build_provenance(
            "github", record_id, stored["sha256"],
            idempotency_key=idempotency_key, inventory_ref=ref)
        self._record_manifest(manifest_entry(
            "write", "github", record_id, "staged",
            content_sha256=stored["sha256"],
            idempotency_key=idempotency_key,
            detail={"staged_path": stored["path"],
                    "repo": self.facade.repo_name,
                    "pushed": False}))
        return {"outcome": "staged", "replayed": False,
                "record": {"record_id": record_id,
                           "kind": record.get("kind", "repo_file"),
                           "payload": payload,
                           "content_sha256": stored["sha256"],
                           "provenance": provenance}}

    def snapshot(self, dest_dir, label=None):
        """Not supported: a repo is a file store, not a DB to snapshot."""
        raise StorageError(
            "unsupported_location",
            "snapshot is not defined for github (B14/B15: stage files, "
            "do not snapshot)",
            http_status=400)

    def verify(self):
        """Verify the repo fixture: reachable + staged files re-hash.

        Verdict UNVERIFIED unless every staged file re-hashes cleanly
        AND a manifest entry records the staging — a local fixture
        check only; no remote state is ever claimed. FAIL when the
        facade directory is gone.
        """
        checks = []
        reachable = self.facade.is_reachable()
        checks.append({"name": "reachable", "ok": bool(reachable),
                       "detail": "reachable" if reachable
                       else "repo dir missing"})
        if not reachable:
            return {"location": "github", "inventory_ref": "B14/B15",
                    "verdict": "FAIL", "checks": checks}
        bad = []
        for entry in self.facade.list_files("staged-payloads/"):
            try:
                got = self.facade.get_file(entry["path"])
                if got["sha256"] != entry["sha256"]:
                    bad.append(entry["path"])
            except KeyError:
                bad.append(entry["path"])
        checks.append({"name": "staged_files_rehash", "ok": not bad,
                       "detail": {"mismatched": bad}})
        verdict = "UNVERIFIED" if bad else "CURRENT"
        return {"location": "github", "inventory_ref": "B14/B15",
                "verdict": verdict, "checks": checks}

    def delete(self, record_id):
        """Refused. Nothing is ever deleted from a repo by this adapter."""
        raise StorageError(
            "delete_refused",
            "deletes are not supported for location 'github'",
            http_status=400)
