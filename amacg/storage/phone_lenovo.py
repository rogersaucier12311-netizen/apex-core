"""Phone / Lenovo live-DB adapter (inventory B7) — EXPANSION, PROPOSED.

The live pair: ``apex_phone_build.db`` (**10.57 GB**) +
``continuity.db`` (**3.05 GB**) (RSOS dual DB, 42,704 atomic units
claimed), plus ``vevo.db`` / ``continuity_engine.py`` / Tri-Ladderal
spec in ``APEX_MASTER/00_raw_logs/``. They live on the Moto G 2026
and were moved to the **Lenovo AIO over Syncthing**; they are **NOT
on this VM**. Live as of the phone audit (Nov 29, 2026) — the newest
atom/ledger state anywhere outside Supabase, but **unverified**:
the Lenovo audit script (built Nov 29) has still not been run.
Worker-B §1: never backed up, never restore-tested; single-device
risk — if the Lenovo disk fails before the audit lands, this is the
largest single loss in the corpus.

This adapter is an EXPANSION (Batch 2, PROPOSED — pending owner
approval). It subclasses :class:`amacg.storage.local_sqlite.LocalSqliteAdapter`
— the same SQLite mechanics (online-backup snapshots, never ``cp``,
append-only ``storage_records``, idempotent writes) — with one
difference, which is the whole point of a separate adapter: **the
files are not here**. From this VM the location is unreachable by
default, so:

* **Read path** — reports ``storage_unavailable`` when the store
  file is absent (reads report; they do not invent data).
* **Write / snapshot paths** — when the store file is absent, the
  operation is **skipped and recorded** (``phone_lenovo_unreachable``)
  and returns a ``skipped`` outcome — never an exception, never a
  block on the continuity write. When a fixture copy IS present
  (tests, or a future Syncthing-synced copy on owner approval),
  writes and snapshots behave exactly like the local adapter.
* **Verify** — FAIL when the store is absent (with the reason
  stated); otherwise the local adapter's verdict rules.

Data format per this location's method: SQLite, same as the local
stores (B3/B5) — rows in ``storage_records``; snapshots via the
online backup API. The adapter does NOT merge phone/Lenovo state
into any other store: the single-writer-vs-append-only-merge
decision for these DBs is still open (worker-B §2.9), so this
adapter records and snapshots, never merges.
"""

import os

from amacg.storage.common import manifest_entry
from amacg.storage.local_sqlite import LocalSqliteAdapter


class PhoneLenovoAdapter(LocalSqliteAdapter):
    """Adapter for the phone/Lenovo live DB pair (B7).

    EXPANSION — PROPOSED, pending owner approval.
    """

    location = "phone_lenovo"
    VALID_INVENTORY_REFS = ("B7",)

    def __init__(self, store_path, manifest_path=None):
        super().__init__(store_path, manifest_path=manifest_path,
                         inventory_ref="B7")

    def _skip(self, kind, record_id, reason, detail=None):
        entry = manifest_entry(
            kind, "phone_lenovo", record_id, "skipped", reason=reason,
            detail=detail or {"note": "store file not on this VM; "
                              "Lenovo audit not run (B7)"})
        self._record_manifest(entry)
        return {"outcome": "skipped", "reason": reason,
                "record_id": record_id,
                "detail": entry["detail"]}

    # -- write path: skip-and-record when unreachable -------------------

    def write(self, record, idempotency_key=None):
        """Append a record — or skip and record when unreachable.

        When the store file is absent (the normal state on this VM),
        returns ``{"outcome": "skipped", "reason":
        "phone_lenovo_unreachable"}`` and records the skip in the
        manifest. The continuity write that asked for the replication
        proceeds. When a fixture/synced copy is present, behaves
        exactly like the local adapter.
        """
        if not os.path.exists(self.store_path):
            record_id = record.get("record_id") if isinstance(
                record, dict) else None
            return self._skip("write", record_id or "unknown",
                              "phone_lenovo_unreachable")
        return super().write(record, idempotency_key=idempotency_key)

    # -- snapshot path: skip-and-record when unreachable ----------------

    def snapshot(self, dest_dir, label=None):
        """Snapshot via the backup API — or skip when unreachable."""
        if not os.path.exists(self.store_path):
            return self._skip(
                "snapshot",
                os.path.basename(self.store_path),
                "phone_lenovo_unreachable",
                detail={"dest_dir": os.path.abspath(dest_dir),
                        "note": "no snapshot taken; store file not on "
                        "this VM (B7)"})
        return super().snapshot(dest_dir, label=label)

    # -- verify: FAIL when absent, local rules otherwise -----------------

    def verify(self):
        """Verify the phone/Lenovo store (FAIL when absent)."""
        if not os.path.exists(self.store_path):
            return {"location": "phone_lenovo",
                    "inventory_ref": "B7",
                    "verdict": "FAIL",
                    "checks": [{"name": "store_exists", "ok": False,
                                "detail": "store file not on this VM; "
                                "Lenovo audit not run (B7)"}]}
        return super().verify()
