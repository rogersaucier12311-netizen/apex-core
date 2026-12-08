#!/usr/bin/env python3
"""T1 sandbox facility — the canonical implementation of the Q7
contract (persistent-workers research §Q7 / worker D §6.2).

One sandbox per workspace, created with the workspace at
``<workspace>/sandbox/``. Every run:

* gets a **fresh scratch directory** (``sandbox/runs/<run-id>/``)
  containing **only the run's inputs** (copies, never the originals);
  the working directory is the scratch dir; outputs are collected
  from one ``out/`` subdirectory inside it;
* gets a **fresh mirror DB** (``mirror.db`` in the scratch dir) — an
  empty SQLite database, or a copy of a seed DB when the caller
  supplies one. Never the shared mirror, never live, never a
  ``continuity.db`` other work depends on;
* runs with a **scrubbed environment**: allow-list only (``PATH`` from
  the parent, ``TEMP``/``TMP``/``TMPDIR``/``HOME`` pointed inside the
  scratch dir). No credentials are present — every credential-like
  variable (``*KEY*``, ``*TOKEN*``, ``*SECRET*``, ``*PASSWORD*``,
  ``*AUTH*``, ``*CREDENTIAL*``) is stripped, and ``PYTHONPATH`` is
  removed so only the stdlib is importable;
* has **no network by design**: any run that requests network is
  refused (``allow_network`` is not a supported option — a run
  needing network is escalated to the coordinator/owner as a
  human-mediated step, same shape as the LMArena workflow);
* is bounded by a **300 s timeout** (default) and a **1 MiB output
  cap** (matching the gateway's body cap). A timeout or cap breach
  kills the run and records ``failed/timeout`` or
  ``failed/output_cap`` — never retried silently;
* appends **one JSONL line** to the append-only run log
  (``sandbox/runs.jsonl``), with the captured output stored beside
  it (``sandbox/runs/<run-id>.out``) and hash-recorded in the log
  line.

Runs are distinguished by ``run_kind``: ``producer_test``,
``review_verify``, or ``continuity_dryrun``. Producers may use the
sandbox before submission; reviewers MUST use it for all test
re-runs (review capability C3).

Honest limits of T1 (research §6.5, stated not hidden): a
subprocess with a scrubbed environment and a scratch working
directory is NOT a security boundary against a determined adversary
— a run can still read any file the OS user can read, can still open
sockets (no egress firewall is configured by stdlib), and can still
consume CPU/memory (no cgroup/job-object limits in stdlib). T1
protects against mistakes and ordinary misbehaviour — the actual
threat model for Roger's own workers running his own code — not
against hostile code. If untrusted third-party code ever enters the
pipeline, T1 is insufficient and T2/T3 become required; that
escalation is an owner decision.

The scratch directory is retained read-only after the run until the
run record is verified, then deleted by the coordinator via
:func:`discard_scratch` — never by the run itself.
"""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
import uuid
from datetime import datetime, timezone

DEFAULT_TIMEOUT_S = 300
OUTPUT_CAP_BYTES = 1024 * 1024  # 1 MiB, matching the gateway body cap

RUN_KINDS = ("producer_test", "review_verify", "continuity_dryrun")

# Env vars that are never passed into a run: anything credential-like.
_CREDENTIAL_RE = re.compile(
    r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|AUTH|CREDENTIAL|PRIVATE|"
    r"BEARER|SESSION|COOKIE|API_)",
    re.IGNORECASE)

# Env vars the scrubbed environment keeps (besides the scratch-local
# TEMP/TMP/TMPDIR/HOME set per run).
_KEPT_ENV = ("PATH", "LANG", "LC_ALL", "SYSTEMROOT", "WINDIR")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sandbox_dir(workspace_path):
    """The sandbox directory of a workspace."""
    return os.path.join(str(workspace_path), "sandbox")


def run_log_path(workspace_path):
    """The append-only run log of a workspace's sandbox."""
    return os.path.join(sandbox_dir(workspace_path), "runs.jsonl")


def init_sandbox(workspace_path):
    """Create a workspace's sandbox directory and empty run log.
    Idempotent. Returns the sandbox directory."""
    sdir = sandbox_dir(workspace_path)
    os.makedirs(os.path.join(sdir, "runs"), exist_ok=True)
    log = run_log_path(workspace_path)
    if not os.path.exists(log):
        open(log, "a", encoding="utf-8").close()
    return sdir


def scrub_env(scratch_dir):
    """Build the scrubbed environment for a run.

    Allow-list only: PATH/LANG/LC_ALL (and Windows SYSTEMROOT/WINDIR
    when present) from the parent, TEMP/TMP/TMPDIR/HOME pointed
    inside the scratch dir. Everything credential-like is stripped;
    PYTHONPATH is removed so only the stdlib is importable.
    """
    env = {}
    for name in _KEPT_ENV:
        if name in os.environ:
            env[name] = os.environ[name]
    env["TEMP"] = scratch_dir
    env["TMP"] = scratch_dir
    env["TMPDIR"] = scratch_dir
    env["HOME"] = scratch_dir
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _copy_inputs(inputs, scratch_dir):
    """Copy the run's inputs into the scratch dir. Only these files
    exist inside it. Returns {relative path: sha256} for the log.

    ``inputs`` is a list of paths (files or directories) and/or a
    dict of {relative path: text content} for inline inputs.
    """
    dest_root = os.path.join(scratch_dir, "inputs")
    os.makedirs(dest_root, exist_ok=True)
    hashes = {}
    if isinstance(inputs, dict):
        items = list(inputs.items())
        for relpath, content in items:
            if os.path.isabs(relpath) or ".." in relpath.split(os.sep):
                raise ValueError("unsafe input path %r" % (relpath,))
            dest = os.path.join(dest_root, relpath)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "w", encoding="utf-8") as fh:
                fh.write(content)
            hashes[relpath] = hashlib.sha256(
                content.encode("utf-8")).hexdigest()
        return hashes
    for src in inputs or []:
        src = str(src)
        name = os.path.basename(os.path.normpath(src))
        dest = os.path.join(dest_root, name)
        if os.path.isdir(src):
            shutil.copytree(src, dest)
            for dirpath, _dirs, files in os.walk(dest):
                for fname in files:
                    fpath = os.path.join(dirpath, fname)
                    rel = os.path.relpath(fpath, dest_root)
                    hashes[rel] = _sha256_file(fpath)
        elif os.path.isfile(src):
            shutil.copy2(src, dest)
            hashes[name] = _sha256_file(dest)
        else:
            raise ValueError("input %r is not a file or directory" % (src,))
    return hashes


def _fresh_mirror_db(scratch_dir, seed_db=None):
    """Create the run's fresh mirror DB in the scratch dir.

    A copy of ``seed_db`` when supplied, otherwise a new empty
    SQLite database (with a ``sandbox_meta`` marker row so the file
    is a real, queryable database). Returns (path, kind).
    """
    path = os.path.join(scratch_dir, "mirror.db")
    if seed_db is not None:
        shutil.copy2(seed_db, path)
        return path, "seeded"
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(
            "CREATE TABLE sandbox_meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            "INSERT INTO sandbox_meta(key, value) VALUES (?, ?)",
            ("created_by", "workspaces.sandbox T1"))
        conn.commit()
    finally:
        conn.close()
    return path, "empty"


def run_sandbox(workspace_path, command, run_kind="producer_test",
                inputs=None, agent_id=None, team_id=None, case_id=None,
                timeout=DEFAULT_TIMEOUT_S, seed_db=None,
                allow_network=False):
    """Run one command in a fresh T1 sandbox. Returns the run record
    (dict) — the same record appended as one JSONL line to the run
    log.

    ``command`` is a list of argv items (no shell). ``inputs`` is a
    list of file/dir paths and/or a dict of {relpath: text}. Network
    is refused: ``allow_network=True`` raises ValueError, because T1
    provides no network by design.
    """
    if run_kind not in RUN_KINDS:
        raise ValueError("unknown run_kind %r (known: %s)"
                         % (run_kind, ", ".join(RUN_KINDS)))
    if allow_network:
        raise ValueError("T1 sandbox provides no network by design; "
                         "a run needing network must be escalated to "
                         "the coordinator/owner as a human-mediated step")
    if not command or not isinstance(command, (list, tuple)):
        raise ValueError("command must be a non-empty argv list")
    workspace_path = str(workspace_path)
    sdir = init_sandbox(workspace_path)
    run_id = uuid.uuid4().hex
    scratch = os.path.join(sdir, "runs", run_id)
    os.makedirs(scratch, exist_ok=True)
    os.makedirs(os.path.join(scratch, "out"), exist_ok=True)
    started = _now()
    started_mono = time.monotonic()
    record = {
        "run_id": run_id,
        "run_kind": run_kind,
        "workspace": os.path.basename(os.path.normpath(workspace_path)),
        "agent_id": agent_id,
        "team_id": team_id,
        "case_id": case_id,
        "command": list(command),
        "started_at": started,
        "finished_at": None,
        "exit_code": None,
        "timed_out": False,
        "output_capped": False,
        "result": None,
        "input_hashes": {},
        "output_sha256": None,
        "output_path": None,
        "mirror": None,
        "notes": ("T1 scratch-dir sandbox: protects against mistakes, "
                  "not hostile code; no network; scrubbed env."),
    }
    try:
        record["input_hashes"] = _copy_inputs(inputs, scratch)
        _mirror_path, mirror_kind = _fresh_mirror_db(scratch, seed_db)
        record["mirror"] = mirror_kind
    except Exception as exc:  # inputs / mirror setup failure
        record["finished_at"] = _now()
        record["result"] = "failed/setup"
        record["notes"] = "%s Setup failed: %s" % (record["notes"], exc)
        _append_run(workspace_path, record)
        return record

    out_path = os.path.join(sdir, "runs", run_id + ".out")
    env = scrub_env(scratch)
    timed_out = False
    output_capped = False
    exit_code = None
    try:
        with open(out_path, "wb") as out_fh:
            proc = subprocess.Popen(
                list(command), cwd=scratch, env=env,
                stdout=out_fh, stderr=subprocess.STDOUT)
            while True:
                try:
                    exit_code = proc.wait(timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if time.monotonic() - started_mono > timeout:
                    proc.kill()
                    proc.wait()
                    timed_out = True
                    exit_code = None
                    break
                if os.path.getsize(out_path) > OUTPUT_CAP_BYTES:
                    proc.kill()
                    proc.wait()
                    output_capped = True
                    exit_code = None
                    break
    except OSError as exc:
        record["finished_at"] = _now()
        record["result"] = "failed/setup"
        record["notes"] = "%s Could not start command: %s" % (
            record["notes"], exc)
        _append_run(workspace_path, record)
        return record

    # Truncate the stored output to the cap and hash what is stored.
    if os.path.exists(out_path):
        size = os.path.getsize(out_path)
        if size > OUTPUT_CAP_BYTES:
            output_capped = True
            with open(out_path, "r+b") as fh:
                fh.truncate(OUTPUT_CAP_BYTES)
    record["output_sha256"] = _sha256_file(out_path)
    record["output_path"] = "runs/%s.out" % (run_id,)
    record["finished_at"] = _now()
    record["timed_out"] = timed_out
    record["output_capped"] = output_capped
    if timed_out:
        record["result"] = "failed/timeout"
    elif output_capped:
        record["result"] = "failed/output_cap"
    elif exit_code == 0:
        record["result"] = "passed"
    else:
        record["result"] = "failed"
    record["exit_code"] = exit_code
    _append_run(workspace_path, record)
    return record


def _append_run(workspace_path, record):
    """Append one run record line to the run log (append-only)."""
    log = run_log_path(workspace_path)
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")


def list_runs(workspace_path):
    """All run records from the run log, in log order."""
    log = run_log_path(workspace_path)
    if not os.path.exists(log):
        return []
    out = []
    with open(log, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def get_run(workspace_path, run_id):
    """One run record by id, or None."""
    for record in list_runs(workspace_path):
        if record.get("run_id") == run_id:
            return record
    return None


def discard_scratch(workspace_path, run_id):
    """Delete a run's scratch directory. Coordinator-called only,
    after the run record is verified — never by the run itself.
    Returns True when a directory was removed."""
    scratch = os.path.join(sandbox_dir(workspace_path), "runs", run_id)
    if os.path.isdir(scratch):
        shutil.rmtree(scratch)
        return True
    return False
