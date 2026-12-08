#!/usr/bin/env python3
"""AGIOS V1 — self-orienting continuity bootstrap + review-to-execution loop.

Owner requirement (Supabase continuity events 94/95, Dec 8, 2026):
continuity as self-orientation / discovery / autonomous continuation.
This module implements that requirement against LOCAL continuity state
(the one-store file / dual-db pair), which have real hash-chained
ledgers. It does NOT touch Supabase, and it does NOT backfill or
claim anything about the Supabase event hash chain (which is declared,
not implemented, there — hash fields NULL everywhere).

Two parts:

(a) ORIENTATION — :func:`orient` reads a local store and returns a
    structured orientation brief: ledger validity + head hash + event
    count, latest checkpoint, open tasks by status, needs_review counts
    + oldest item, uncalibrated components, and pending decisions.
    Anything it could not determine is listed under ``undetermined`` —
    state is never invented.

(b) REVIEW-TO-EXECUTION LOOP — :func:`review_proposals` scans a brief
    and proposes ranked next actions, each with reasons and the
    evidence behind it. :class:`Loop` holds proposals, explicit human
    approvals (:meth:`Loop.approve`), and executions
    (:meth:`Loop.execute`). Execution is HUMAN-GATED: executing a
    proposal without a prior approval record is refused with
    :class:`ApprovalRequiredError`, never executed. Approvals are
    human acts — actor + rationale + timestamp — never auto-granted
    (a XOVEI score, a calibration state, or a proposal's rank never
    grants permission; see apex-core AGENTS.md).

How execution outcomes are recorded — the seam, stated exactly:
the one-store module exposes NO public generic ledger-append API.
``one_store._append_event`` is private, and the only public writer,
``one_store.record_extraction``, is kind-locked to ``"extraction"``
events — misusing it to log a bootstrap run would write a FALSE
event kind into the hash chain. So bootstrap does NOT write into the
store's ledger. Outcomes are appended to ``bootstrap_runs.jsonl``,
an append-only JSONL run log beside the store (one line per executed
proposal: proposal id, approval record, executor, outcome,
ledger head at run time). If a future public
``record_event(store_path, kind, payload)`` API lands in one-store,
outcomes can additionally be ledger-recorded under a
``bootstrap_executed`` event kind through it — until then, the run
log is the record, and no hash is ever forged and no fake event is
ever written into the chain.

Executors are callables registered in-process. Shipped: ``noop``
(records intent, changes nothing) and ``digest`` (writes the
orientation brief / a report slice to a file). The registry is open:
:meth:`register_executor` adds more.

Stdlib only. Read-only against existing modules: one-store,
dual-db, and calibration are imported as libraries and never edited.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

BOOTSTRAP_VERSION = "bootstrap/0.1"
RUNS_FILENAME = "bootstrap_runs.jsonl"
STATE_FILENAME = "bootstrap_state.json"

_REPO_ROOT = Path(__file__).resolve().parent.parent
_ONE_STORE_DIR = _REPO_ROOT / "one-store"
_DUAL_DB_DIR = _REPO_ROOT / "dual-db"

# Statuses that count as "open" for tasks (anything not closed).
_CLOSED_TASK_STATUSES = frozenset(
    {"done", "completed", "closed", "cancelled", "dropped"})
# Task statuses that are also pending decisions for a human.
_DECISION_TASK_STATUSES = frozenset(
    {"blocked", "needs_decision", "awaiting_approval", "awaiting-decision"})

_MISSING = object()


class BootstrapError(Exception):
    """Base error for this module."""


class ApprovalRequiredError(BootstrapError):
    """Execution was attempted without a prior human approval record."""


class UnknownProposalError(BootstrapError):
    """A proposal id is not known to this loop."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def now_iso() -> str:
    """UTC ISO-8601 timestamp with ``Z`` suffix."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def canonical_json(value) -> str:
    """Canonical JSON: sorted keys, tight separators, UTF-8 text."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write_json(path, data) -> Path:
    """Write JSON atomically (temp file + os.replace)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(canonical_json(data))
        fh.write("\n")
    os.replace(tmp, path)
    return path


def _load_json_input(value, what: str):
    """Accept a path (str/Path) to a JSON file, or an already-loaded
    list/dict. Returns the loaded value, or None when ``value`` is None."""
    if value is None:
        return None
    if isinstance(value, (str, os.PathLike)):
        p = Path(value).expanduser()
        if not p.exists():
            raise BootstrapError(f"{what} input not found: {p}")
        with open(p, "r", encoding="utf-8") as fh:
            return json.load(fh)
    return value


# ---------------------------------------------------------------------------
# Loading the existing libraries read-only
# ---------------------------------------------------------------------------
#
# one-store/dual-db do top-level ``import entities`` / ``import near_dup``,
# and the two directories carry DIFFERENT copies of those helpers. Loading
# both libraries through plain sys.path imports would silently bind one
# library to the other's helpers. So each library is loaded by file
# location under a unique module name, with its OWN helpers pre-seeded in
# sys.modules for the duration of the load only; the loaded module keeps
# its own references afterwards and sys.modules is restored.

_LIBRARY_CACHE: dict[str, object] = {}


def _load_library(lib_dir, filename: str, unique_name: str):
    """Load one repo library file as a uniquely-named module.

    Returns the module. Cached: a second load returns the same module.
    """
    if unique_name in _LIBRARY_CACHE:
        return _LIBRARY_CACHE[unique_name]
    lib_dir = Path(lib_dir)
    saved = {}
    for helper in ("entities", "near_dup"):
        helper_path = lib_dir / f"{helper}.py"
        if not helper_path.exists():
            continue
        spec = importlib.util.spec_from_file_location(
            f"{unique_name}_{helper}", helper_path)
        mod = importlib.util.module_from_spec(spec)
        saved[helper] = sys.modules.get(helper, _MISSING)
        sys.modules[helper] = mod
        spec.loader.exec_module(mod)
    try:
        spec = importlib.util.spec_from_file_location(
            unique_name, lib_dir / filename)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[unique_name] = mod
        spec.loader.exec_module(mod)
    finally:
        for helper, prev in saved.items():
            if prev is _MISSING:
                sys.modules.pop(helper, None)
            else:
                sys.modules[helper] = prev
    _LIBRARY_CACHE[unique_name] = mod
    return mod


def _load_one_store():
    return _load_library(_ONE_STORE_DIR, "one_store.py", "_bootstrap_one_store")


def _load_dual_db():
    return _load_library(_DUAL_DB_DIR, "dual_db.py", "_bootstrap_dual_db")


def _load_calibration():
    """Import the calibration package (repo root on sys.path).

    Raises ImportError when the package cannot be imported; the caller
    turns that into an honest 'unreadable' calibration report.
    """
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from calibration import components as cal_components  # noqa: E402
    from calibration import store as cal_store  # noqa: E402
    return cal_store, cal_components


# ---------------------------------------------------------------------------
# Store detection
# ---------------------------------------------------------------------------

def detect_store(store_path) -> dict:
    """Detect what ``store_path`` is.

    Returns ``{"kind": "one-store"|"dual-db", "path": str,
    "store_file": str|None, "dir": str}`` where ``dir`` is the
    directory beside which bootstrap state/run files live. Raises
    :class:`BootstrapError` when the path is not a recognisable store.
    """
    p = Path(store_path).expanduser()
    if p.is_dir():
        lib = p / "atomic_library.db"
        cont = p / "continuity.db"
        if lib.exists() and cont.exists():
            return {"kind": "dual-db", "path": str(p),
                    "store_file": None, "dir": str(p),
                    "lib_path": str(lib), "cont_path": str(cont)}
        single = p / "agios_store.db"
        if single.exists():
            return {"kind": "one-store", "path": str(single),
                    "store_file": str(single), "dir": str(p)}
        raise BootstrapError(
            f"directory {p} holds neither a dual-db pair"
            " (atomic_library.db + continuity.db) nor agios_store.db")
    if p.is_file():
        return {"kind": "one-store", "path": str(p),
                "store_file": str(p), "dir": str(p.parent)}
    raise BootstrapError(f"store not found: {p}")


def _table_exists(db_path, table: str) -> bool:
    """Read-only probe: does ``table`` exist in the SQLite file?"""
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT 1 FROM sqlite_master"
                " WHERE type='table' AND name=?", (table,)).fetchone()
            return row is not None
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def _read_table_rows(db_path, table: str) -> list:
    """Read every row of ``table`` (read-only connection). Raises
    :class:`BootstrapError` when the table cannot be read."""
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute(
                f"SELECT * FROM {table}")]  # table name is internal, not user input
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise BootstrapError(
            f"cannot read table {table!r} in {db_path}: {exc}") from None


# ---------------------------------------------------------------------------
# (a) ORIENTATION
# ---------------------------------------------------------------------------

def _read_tasks(tasks_input, detected) -> dict:
    """Open tasks by status.

    Sources, in order: an explicit tasks input (path or loaded list),
    a ``tasks`` table in the store if one exists. Otherwise the tasks
    picture is honestly unknown — never invented.
    """
    loaded = _load_json_input(tasks_input, "tasks")
    rows = None
    source = None
    if loaded is not None:
        if isinstance(loaded, dict):
            rows = loaded.get("tasks", [])
        else:
            rows = loaded
        source = "input"
    else:
        db_paths = ([detected["store_file"]] if detected["kind"] == "one-store"
                    else [detected["cont_path"]])
        for db_path in db_paths:
            if _table_exists(db_path, "tasks"):
                rows = _read_table_rows(db_path, "tasks")
                source = f"store-table:{db_path}"
                break
    if rows is None:
        return {"source": None, "total": None, "by_status": {},
                "open": [], "open_count": 0,
                "determined": False}
    by_status: dict[str, int] = {}
    open_tasks = []
    for row in rows:
        status = str(row.get("status", "unknown"))
        by_status[status] = by_status.get(status, 0) + 1
        if status not in _CLOSED_TASK_STATUSES:
            open_tasks.append({"id": row.get("id"),
                               "title": row.get("title"),
                               "status": status})
    open_tasks.sort(key=lambda t: (str(t["status"]), str(t["id"])))
    return {"source": source, "total": len(rows), "by_status": by_status,
            "open": open_tasks[:20], "open_count": len(open_tasks),
            "open_truncated": len(open_tasks) > 20,
            "determined": True}


def _read_checkpoints(checkpoints_input, detected, ledger_events_db) -> dict:
    """Latest checkpoint (name/version).

    Sources, in order: an explicit checkpoints input, a ``checkpoints``
    table in the store if one exists, the latest checkpoint-kind event
    in the local ledger. Otherwise unknown — the checkpoint
    capture/restore contract is a separate active task; this step
    READS checkpoints, it does not define that contract.
    """
    loaded = _load_json_input(checkpoints_input, "checkpoints")
    if loaded is not None:
        if isinstance(loaded, dict):
            rows = loaded.get("checkpoints", [])
        else:
            rows = loaded
        if rows:
            latest = _pick_latest_checkpoint(rows)
            return {"name": latest.get("name"),
                    "version": latest.get("version"),
                    "source": "input",
                    "detail": latest,
                    "determined": True}
        return {"name": None, "version": None, "source": "input",
                "detail": None,
                "determined": True, "note": "input supplied no checkpoints"}
    db_paths = ([detected["store_file"]] if detected["kind"] == "one-store"
                else [detected["cont_path"]])
    for db_path in db_paths:
        if _table_exists(db_path, "checkpoints"):
            rows = _read_table_rows(db_path, "checkpoints")
            if rows:
                latest = _pick_latest_checkpoint(rows)
                return {"name": latest.get("name"),
                        "version": latest.get("version"),
                        "source": f"store-table:{db_path}",
                        "detail": latest,
                        "determined": True}
            return {"name": None, "version": None,
                    "source": f"store-table:{db_path}",
                    "detail": None, "determined": True,
                    "note": "checkpoints table exists but is empty"}
    # Last resort: the local ledger itself — a checkpoint-kind event.
    try:
        conn = sqlite3.connect(
            f"file:{ledger_events_db}?mode=ro", uri=True)
        try:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM events WHERE kind LIKE '%checkpoint%'"
                " ORDER BY seq DESC LIMIT 1").fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        row = None
    if row is not None:
        try:
            payload = json.loads(row["payload"])
        except (ValueError, TypeError):
            payload = {}
        if isinstance(payload, dict) and payload:
            return {"name": payload.get("name")
                    or payload.get("checkpoint_name"),
                    "version": payload.get("version")
                    or payload.get("checkpoint_version"),
                    "source": "ledger-event",
                    "detail": {"kind": row["kind"], "seq": row["seq"],
                               "ts": row["ts"], "payload": payload},
                    "determined": True}
    return {"name": None, "version": None, "source": None,
            "detail": None, "determined": False}


def _pick_latest_checkpoint(rows: list) -> dict:
    """Latest checkpoint row: max by created_at/ts if present, else the
    last row in the order supplied."""
    def _key(row):
        for field in ("created_at", "ts", "created", "seq"):
            if row.get(field) is not None:
                return str(row[field])
        return ""
    keyed = [( _key(r), i, r) for i, r in enumerate(rows)]
    keyed.sort(key=lambda t: (t[0], t[1]))
    return dict(keyed[-1][2])


def _read_calibration(calibration_db) -> dict:
    """Uncalibrated components.

    Reads the calibration DB (``calibration.store.list_component_states``)
    when one is supplied. A component is uncalibrated when it has no
    ``last_calibration_id``. Known components absent from the DB are
    listed separately as not present — not silently treated as
    calibrated. With no DB supplied, the state is honestly "unknown".
    """
    if calibration_db is None:
        return {"status": "unknown", "uncalibrated": [],
                "not_present": [], "components": {},
                "detail": "no calibration DB supplied"}
    db_path = Path(calibration_db).expanduser()
    if not db_path.exists():
        return {"status": "unreadable", "uncalibrated": [],
                "not_present": [], "components": {},
                "detail": f"calibration DB not found: {db_path}"}
    try:
        cal_store, cal_components = _load_calibration()
        states = cal_store.list_component_states(str(db_path))
        known = list(cal_components.list_components())
    except Exception as exc:  # noqa: BLE001 — report, never invent
        return {"status": "unreadable", "uncalibrated": [],
                "not_present": [], "components": {},
                "detail": f"calibration DB unreadable: {exc}"}
    components = {}
    uncalibrated = []
    for cid, st in states.items():
        calibrated = bool(st.get("last_calibration_id"))
        components[cid] = {
            "calibrated": calibrated,
            "last_calibration_id": st.get("last_calibration_id"),
            "frozen": bool(st.get("frozen")),
            "killed": bool(st.get("killed")),
        }
        if not calibrated:
            uncalibrated.append(cid)
    not_present = [cid for cid in known if cid not in states]
    return {"status": "read",
            "uncalibrated": sorted(uncalibrated),
            "not_present": sorted(not_present),
            "components": components,
            "detail": (f"{len(states)} component states read; "
                       f"{len(uncalibrated)} uncalibrated; "
                       f"{len(not_present)} known components not present")}


def orient(store_path, tasks=None, checkpoints=None,
           calibration_db=None) -> dict:
    """Build the orientation brief for a local store.

    ``store_path`` is a one-store ``.db`` file, a directory holding a
    dual-db pair (``atomic_library.db`` + ``continuity.db``), or a
    directory holding ``agios_store.db``. ``tasks`` / ``checkpoints``
    are optional inputs (JSON path or loaded list); ``calibration_db``
    is an optional path to a calibration DB. Anything that could not
    be determined is listed under ``undetermined`` — never invented.
    """
    detected = detect_store(store_path)
    undetermined: list[str] = []
    if detected["kind"] == "one-store":
        lib = _load_one_store()
        store_file = detected["store_file"]
        try:
            chain = lib.verify_chain(store_file)
            st = lib.stats(store_file)
            needs = lib.list_needs_review(store_file)
            schema_version = lib.schema_version(store_file)
        except Exception as exc:  # noqa: BLE001 — unreadable store
            raise BootstrapError(
                f"one-store at {store_file} is unreadable: {exc}") from None
        atoms_total = st.get("atoms", 0)
        by_status = st.get("by_status", {})
        sources = st.get("sources", 0)
        ledger_events_db = store_file
    else:
        lib = _load_dual_db()
        lib_path, cont_path = detected["lib_path"], detected["cont_path"]
        try:
            chain = lib.verify_chain(cont_path)
            st = lib.stats(lib_path, cont_path)
            needs = lib.list_needs_review(lib_path)
            schema_version = lib.schema_version(cont_path) \
                if hasattr(lib, "schema_version") else None
        except Exception as exc:  # noqa: BLE001 — unreadable store
            raise BootstrapError(
                f"dual-db pair at {detected['path']} is unreadable:"
                f" {exc}") from None
        atoms_total = st.get("atomic_library", {}).get("atoms", 0)
        by_status = st.get("atomic_library", {}).get("by_status", {})
        sources = st.get("atomic_library", {}).get("sources", 0)
        ledger_events_db = cont_path
        if schema_version is None:
            try:
                schema_version = lib.schema_version(lib_path)
            except Exception:  # noqa: BLE001
                schema_version = None

    ledger = {"valid": bool(chain.get("valid")),
              "events": int(chain.get("events", 0)),
              "head": chain.get("head"),
              "failed_seq": chain.get("failed_seq"),
              "reason": chain.get("reason")}
    if not ledger["valid"]:
        undetermined.append(
            "ledger head is untrustworthy: chain invalid at seq"
            f" {ledger['failed_seq']} ({ledger['reason']}) — no execution"
            " may proceed from this brief")

    needs_items = []
    for row in needs:
        needs_items.append({
            "id": row.get("id"),
            "extracted_at": row.get("extracted_at"),
            "atom_type": row.get("atom_type"),
            "content_preview": (row.get("content") or "")[:120],
        })
    needs_items.sort(key=lambda r: (str(r["extracted_at"] or ""),
                                    str(r["id"])))
    needs_review = {"count": len(needs_items),
                    "oldest": needs_items[0] if needs_items else None,
                    "items": needs_items[:10],
                    "items_truncated": len(needs_items) > 10}

    checkpoint = _read_checkpoints(checkpoints, detected, ledger_events_db)
    if not checkpoint["determined"]:
        undetermined.append(
            "latest checkpoint: no checkpoints table in the local store,"
            " no checkpoints input supplied, and no checkpoint event in"
            " the local ledger")

    task_info = _read_tasks(tasks, detected)
    if not task_info["determined"]:
        undetermined.append(
            "open tasks: no tasks table in the local store and no tasks"
            " input supplied")

    calibration = _read_calibration(calibration_db)
    if calibration["status"] == "unknown":
        undetermined.append(
            "calibration state: no calibration DB supplied")
    elif calibration["status"] == "unreadable":
        undetermined.append(
            f"calibration state: {calibration['detail']}")

    pending_decisions: list[dict] = []
    for item in needs_items:
        pending_decisions.append({
            "kind": "needs_review_atom",
            "id": item["id"],
            "detail": "atom flagged needs_review (near-duplicate);"
                      " a human decides merge / keep / contradict",
        })
    if task_info["determined"]:
        for t in task_info["open"]:
            if t["status"] in _DECISION_TASK_STATUSES:
                pending_decisions.append({
                    "kind": "task_awaiting_decision",
                    "id": t["id"],
                    "detail": f"task {t['id']!r} is {t['status']};"
                              " a human decision is required",
                })

    return {
        "bootstrap_version": BOOTSTRAP_VERSION,
        "generated_at": now_iso(),
        "store": {"kind": detected["kind"], "path": detected["path"],
                  "schema_version": schema_version},
        "ledger": ledger,
        "atoms": {"total": atoms_total, "by_status": by_status,
                  "sources": sources},
        "needs_review": needs_review,
        "checkpoint": checkpoint,
        "tasks": task_info,
        "calibration": calibration,
        "pending_decisions": pending_decisions,
        "undetermined": undetermined,
    }


# ---------------------------------------------------------------------------
# (b) REVIEW — propose ranked next actions from a brief
# ---------------------------------------------------------------------------

def _proposal_id(kind: str, target: str, head) -> str:
    """Deterministic proposal id: same brief head + same kind/target
    is the same proposal, so a re-review never re-proposes an item
    that was already executed."""
    digest = _sha256_hex(canonical_json(
        {"kind": kind, "target": target, "head": head}).encode("utf-8"))[:16]
    return f"prop_{kind}_{digest}"


def review_proposals(brief: dict, executed_ids=None) -> list:
    """Scan a brief and propose ranked next actions.

    Each proposal carries ``reason`` and ``evidence``. ``executable``
    is False for human-only actions (advisories) — those are listed
    so a human sees them, but the loop can never execute them.
    Proposals whose id is in ``executed_ids`` are not re-proposed.
    Returns proposals sorted by rank (1 = first).
    """
    executed_ids = set(executed_ids or [])
    ledger = brief.get("ledger", {})
    head = ledger.get("head")
    proposals: list[dict] = []

    def _add(kind, target, title, reason, evidence, executor,
             executor_args, executable, rank):
        pid = _proposal_id(kind, target, head)
        if pid in executed_ids:
            return
        proposals.append({
            "id": pid, "kind": kind, "title": title, "reason": reason,
            "evidence": evidence, "executor": executor,
            "executor_args": executor_args, "executable": executable,
            "rank": rank, "created_at": now_iso(),
        })

    if not ledger.get("valid", False):
        _add("ledger_invalid", "ledger",
             "Ledger chain is invalid — human repair required",
             "The local ledger hash chain fails verification, so no"
             " state derived from it can be trusted and nothing may"
             " be executed from this brief.",
             {"failed_seq": ledger.get("failed_seq"),
              "reason": ledger.get("reason"),
              "events": ledger.get("events"),
              "head": head},
             executor="noop", executor_args={}, executable=False, rank=1)
        return sorted(proposals, key=lambda p: p["rank"])

    atoms_total = brief.get("atoms", {}).get("total", 0)
    events = ledger.get("events", 0)
    if atoms_total == 0 and events == 0:
        _add("empty_store", "store",
             "Store is empty — ingest atoms first",
             "The store holds no atoms and no ledger events, so there"
             " is nothing to review, summarise, or execute.",
             {"atoms": 0, "events": 0},
             executor="noop", executor_args={}, executable=False, rank=1)
        return sorted(proposals, key=lambda p: p["rank"])

    needs = brief.get("needs_review", {})
    if needs.get("count", 0) > 0:
        oldest = needs.get("oldest") or {}
        _add("digest_needs_review", "needs_review",
             f"Write a needs-review digest for {needs['count']} flagged atom(s)",
             f"{needs['count']} atom(s) are flagged needs_review and"
             " await a human merge/keep/contradict decision; a digest"
             " file lists them oldest-first so the review can start"
             " with the stalest item.",
             {"count": needs["count"],
              "oldest_id": oldest.get("id"),
              "oldest_extracted_at": oldest.get("extracted_at")},
             executor="digest",
             executor_args={"report": "needs_review"},
             executable=True, rank=1)

    task_info = brief.get("tasks", {})
    if task_info.get("determined") and task_info.get("open_count", 0) > 0:
        _add("digest_open_tasks", "tasks",
             f"Write an open-tasks digest ({task_info['open_count']} open)",
             "Open tasks exist in the continuity state; a digest file"
             " lists them by status so the next work item can be"
             " picked without re-reading the store.",
             {"open_count": task_info["open_count"],
              "by_status": task_info.get("by_status", {})},
             executor="digest",
             executor_args={"report": "open_tasks"},
             executable=True, rank=2)

    if events > 0:
        _add("write_orientation_digest", "orientation",
             "Write the orientation digest to a file",
             "The ledger is valid and non-empty; persisting this"
             " orientation brief beside the store gives the next"
             " session (or the next agent) a starting point without"
             " re-reading the store.",
             {"head": head, "events": events, "atoms": atoms_total},
             executor="digest",
             executor_args={"report": "orientation"},
             executable=True, rank=3)

    calibration = brief.get("calibration", {})
    if calibration.get("status") == "unknown":
        _add("calibration_unknown", "calibration",
             "Calibration state is unknown — supply a calibration DB",
             "No calibration DB was supplied, so whether any component"
             " is calibrated could not be determined. This is a human"
             " step: point orient at the calibration DB.",
             {"status": "unknown"},
             executor="noop", executor_args={}, executable=False, rank=4)
    elif calibration.get("status") == "read" \
            and calibration.get("uncalibrated"):
        _add("calibration_uncalibrated", "calibration",
             f"{len(calibration['uncalibrated'])} component(s) uncalibrated"
             " — human calibration step required",
             "Components with no calibration record cannot be trusted"
             " for routing decisions; calibration is a human-run step"
             " (see calibration/), not something this loop executes.",
             {"uncalibrated": calibration["uncalibrated"]},
             executor="noop", executor_args={}, executable=False, rank=4)

    pending = brief.get("pending_decisions", [])
    human_decisions = [d for d in pending
                       if d.get("kind") == "task_awaiting_decision"]
    if human_decisions:
        _add("pending_decisions", "decisions",
             f"{len(human_decisions)} task(s) await a human decision",
             "These tasks are blocked or awaiting approval; only a"
             " human can resolve them — the loop lists them, it does"
             " not decide them.",
             {"decisions": human_decisions},
             executor="noop", executor_args={}, executable=False, rank=5)

    return sorted(proposals, key=lambda p: p["rank"])


# ---------------------------------------------------------------------------
# Executors
# ---------------------------------------------------------------------------

def noop_executor(proposal: dict, context: dict) -> dict:
    """Record intent only; change nothing."""
    return {"status": "noop",
            "detail": "no-op executor: recorded the intent, changed nothing",
            "proposal_id": proposal["id"]}


def digest_executor(proposal: dict, context: dict) -> dict:
    """Write the orientation brief (or a report slice of it) to a file
    beside the store. Atomic write; returns the path."""
    brief = context.get("brief") or {}
    store_dir = Path(context.get("store_dir") or ".")
    report = (proposal.get("executor_args") or {}).get("report", "orientation")
    out_path = (proposal.get("executor_args") or {}).get("out_path")
    if not out_path:
        short = proposal["id"].split("_")[-1]
        out_path = store_dir / f"bootstrap_digest_{report}_{short}.json"
    else:
        out_path = Path(out_path)
    if report == "needs_review":
        content = {"report": "needs_review",
                   "generated_at": now_iso(),
                   "bootstrap_version": BOOTSTRAP_VERSION,
                   "store": brief.get("store"),
                   "ledger_head": brief.get("ledger", {}).get("head"),
                   "needs_review": brief.get("needs_review")}
    elif report == "open_tasks":
        content = {"report": "open_tasks",
                   "generated_at": now_iso(),
                   "bootstrap_version": BOOTSTRAP_VERSION,
                   "store": brief.get("store"),
                   "ledger_head": brief.get("ledger", {}).get("head"),
                   "tasks": brief.get("tasks")}
    else:
        content = {"report": "orientation", "brief": brief}
    _atomic_write_json(out_path, content)
    return {"status": "written", "path": str(out_path),
            "report": report,
            "bytes": Path(out_path).stat().st_size}


# The registry is open: register_executor adds more. An executor is a
# callable ``fn(proposal, context) -> dict``; ``context`` carries at
# least ``brief`` and ``store_dir``.
EXECUTORS: dict[str, object] = {
    "noop": noop_executor,
    "digest": digest_executor,
}


def register_executor(name: str, fn) -> None:
    """Register (or replace) an executor in the global registry."""
    if not callable(fn):
        raise BootstrapError(f"executor {name!r} is not callable")
    EXECUTORS[name] = fn


# ---------------------------------------------------------------------------
# The loop — proposals, approvals, executions
# ---------------------------------------------------------------------------

class Loop:
    """In-memory review-to-execution loop state for one store.

    Proposals, approvals, and executions live in memory; they are also
    persisted to ``bootstrap_state.json`` beside the store so the CLI
    (separate processes per command) can carry the loop across
    invocations. Execution outcomes are appended to
    ``bootstrap_runs.jsonl`` beside the store — see the module
    docstring for why outcomes are NOT written into the store's
    hash-chained ledger.
    """

    def __init__(self, store_path, state_path=None, runs_path=None):
        self.store_path = str(store_path)
        self.detected = detect_store(store_path)
        store_dir = Path(self.detected["dir"])
        self.state_path = Path(state_path) if state_path \
            else store_dir / STATE_FILENAME
        self.runs_path = Path(runs_path) if runs_path \
            else store_dir / RUNS_FILENAME
        self.proposals: dict[str, dict] = {}
        self.approvals: dict[str, dict] = {}
        self.executions: dict[str, dict] = {}
        self.state_load_error: str | None = None
        self._load_state()

    # -- persistence ---------------------------------------------------
    def _load_state(self) -> None:
        if not self.state_path.exists():
            return
        try:
            with open(self.state_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            self.proposals = data.get("proposals", {})
            self.approvals = data.get("approvals", {})
            self.executions = data.get("executions", {})
        except (ValueError, OSError) as exc:
            self.state_load_error = (
                f"state file {self.state_path} unreadable ({exc});"
                " starting with an empty loop")
            self.proposals, self.approvals, self.executions = {}, {}, {}

    def _persist_state(self) -> None:
        _atomic_write_json(self.state_path, {
            "bootstrap_version": BOOTSTRAP_VERSION,
            "store": self.detected,
            "updated_at": now_iso(),
            "proposals": self.proposals,
            "approvals": self.approvals,
            "executions": self.executions,
        })

    # -- review / approve / execute ------------------------------------
    def review(self, brief: dict) -> list:
        """Propose ranked actions for ``brief`` (see
        :func:`review_proposals`). Already-executed proposals are not
        re-proposed, so a re-review after execution surfaces the next
        item (or nothing new)."""
        proposals = review_proposals(
            brief, executed_ids=set(self.executions))
        for p in proposals:
            self.proposals.setdefault(p["id"], p)
        self._persist_state()
        return proposals

    def approve(self, proposal_id: str, actor: str, rationale: str) -> dict:
        """Record an explicit HUMAN approval.

        ``actor`` and ``rationale`` are required — an approval with no
        named human and no stated reason is not an approval. Approval
        is never auto-granted: nothing in this module approves on its
        own, and a proposal's rank, a score, or a prior approval of a
        different proposal does not approve this one.
        """
        if proposal_id not in self.proposals:
            raise UnknownProposalError(
                f"unknown proposal: {proposal_id!r} — run review first")
        if not actor or not str(actor).strip():
            raise BootstrapError("approval needs a named human actor")
        if not rationale or not str(rationale).strip():
            raise BootstrapError("approval needs a rationale")
        record = {"proposal_id": proposal_id, "actor": str(actor),
                  "rationale": str(rationale), "approved_at": now_iso()}
        self.approvals[proposal_id] = record
        self._persist_state()
        return record

    def execute(self, proposal_id: str, executors=None,
                brief=None) -> dict:
        """Run an APPROVED proposal through a registered executor.

        Raises :class:`ApprovalRequiredError` when no approval record
        exists for the proposal, and :class:`BootstrapError` when the
        proposal was already executed or its executor is unknown.
        The outcome (ok or failed) is appended to
        ``bootstrap_runs.jsonl`` beside the store.
        """
        if proposal_id not in self.proposals:
            raise UnknownProposalError(
                f"unknown proposal: {proposal_id!r} — run review first")
        if proposal_id not in self.approvals:
            raise ApprovalRequiredError(
                f"proposal {proposal_id!r} has no approval record —"
                " execution refused. A human must approve it first"
                " (approve --proposal <id> --actor <name>"
                " --rationale <text>).")
        if proposal_id in self.executions:
            raise BootstrapError(
                f"proposal {proposal_id!r} was already executed —"
                " re-execution is refused")
        proposal = self.proposals[proposal_id]
        if not proposal.get("executable", False):
            raise BootstrapError(
                f"proposal {proposal_id!r} is advisory (not executable):"
                f" {proposal.get('title')}")
        registry = dict(EXECUTORS)
        if executors:
            registry.update(executors)
        fn = registry.get(proposal.get("executor"))
        if fn is None:
            raise BootstrapError(
                f"no executor registered for"
                f" {proposal.get('executor')!r}")
        context = {"brief": brief or {},
                   "store_dir": self.detected["dir"],
                   "store_path": self.store_path}
        started = now_iso()
        try:
            result = fn(proposal, context)
            status, error = "ok", None
        except Exception as exc:  # noqa: BLE001 — failed runs are recorded
            result, status, error = None, "failed", str(exc)
        outcome = {
            "run_id": "run_" + uuid.uuid4().hex[:16],
            "proposal_id": proposal_id,
            "proposal_kind": proposal.get("kind"),
            "executor": proposal.get("executor"),
            "approval": self.approvals[proposal_id],
            "started_at": started,
            "finished_at": now_iso(),
            "status": status,
            "result": result,
            "error": error,
            "ledger_head_at_run": (brief or {}).get("ledger", {}).get("head"),
        }
        self.executions[proposal_id] = outcome
        self._append_run(outcome)
        self._persist_state()
        if status == "failed":
            raise BootstrapError(
                f"executor {proposal.get('executor')!r} failed for"
                f" {proposal_id!r}: {error}")
        return outcome

    def _append_run(self, outcome: dict) -> None:
        self.runs_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.runs_path, "a", encoding="utf-8") as fh:
            fh.write(canonical_json(outcome) + "\n")

    def status(self) -> dict:
        """Loop state: proposals open / approved / executed."""
        open_ids, approved_ids, executed_ids = [], [], []
        for pid in self.proposals:
            if pid in self.executions:
                executed_ids.append(pid)
            elif pid in self.approvals:
                approved_ids.append(pid)
            else:
                open_ids.append(pid)
        return {
            "bootstrap_version": BOOTSTRAP_VERSION,
            "store": self.detected,
            "state_path": str(self.state_path),
            "runs_path": str(self.runs_path),
            "state_load_error": self.state_load_error,
            "counts": {"open": len(open_ids),
                       "approved": len(approved_ids),
                       "executed": len(executed_ids),
                       "proposals": len(self.proposals)},
            "open": open_ids, "approved": approved_ids,
            "executed": executed_ids,
            "proposals": self.proposals,
            "approvals": self.approvals,
            "executions": self.executions,
        }
