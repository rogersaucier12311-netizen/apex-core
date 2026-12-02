"""Linkage into the Handoff Core hash-linked event ledger.

Every calibration record (decision, outcome, evidence, calibration,
proposal, rollback) is appended to the same SQLite file's ``events``
table through ``handoff-core/agios/events.py`` ``append_event``. The
ledger row's ``event_id`` and ``event_hash`` are stored alongside the
calibration row, so any calibration claim can be traced to a hash-linked
ledger entry and the whole chain verified with
``verify_event_chain``.

Linkage, exactly:
* One ledger event per calibration record, appended AFTER the record is
  committed, with the record's id as the event's ``subject_id`` and an
  idempotency key of ``"<table>:<record_id>"``. Re-recording the same
  record replays (returns the original event id) instead of appending a
  duplicate.
* The event payload is a small summary (kind, ids, before/after values),
  never the full record — the record itself lives in its own table.
* If the handoff-core package cannot be imported (the module is being
  run outside the apex-core tree), the store raises a clear error when
  linkage is required, or records with ``linkage: "none"`` when the
  caller explicitly passes ``link_ledger=False``. Calibration data is
  never silently presented as ledgered when it is not.

The handoff-core package is resolved relative to this file:
``../handoff-core`` (the apex-core repo layout). Nothing in
handoff-core is modified by this module.
"""

import sys
from pathlib import Path

HANDOFF_CORE_DIR = Path(__file__).resolve().parent.parent / "handoff-core"


def load_ledger():
    """Import (append_event, verify_event_chain) from handoff-core.

    Raises RuntimeError with a plain-English explanation if the package
    cannot be found.
    """
    if str(HANDOFF_CORE_DIR) not in sys.path:
        sys.path.insert(0, str(HANDOFF_CORE_DIR))
    try:
        from agios.events import append_event, verify_event_chain
        return append_event, verify_event_chain
    except ImportError as exc:
        raise RuntimeError(
            "handoff-core package not found at %s — run from the "
            "apex-core repo (calibration/ beside handoff-core/) or pass "
            "link_ledger=False to record without ledger linkage"
            % HANDOFF_CORE_DIR) from exc


def append_linked_event(db_path, table, record_id, event_type, payload):
    """Append one ledger event for a calibration record.

    Returns {"event_id", "event_hash", "replayed"} as returned by
    ``append_event``. The idempotency key is ``"<table>:<record_id>"``,
    so a retry replays instead of double-appending.
    """
    append_event, _verify = load_ledger()
    return append_event(
        db_path, event_type, record_id, "calibration", payload,
        idempotency_key="%s:%s" % (table, record_id))


def verify_chain(db_path):
    """Verify the ledger chain of the database at ``db_path``."""
    _append, verify_event_chain = load_ledger()
    return verify_event_chain(db_path)
