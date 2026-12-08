"""Thin T1 sandbox adapter (WF2-04, Batch 2).

Implements the Q7 T1 sandbox contract from the persistent-workers
research (``PERSISTENT_WORKERS_RESEARCH_2026-12-08.md`` §Q7 / worker-D
§6.2) for one review workspace:

* fresh scratch dir per run, containing ONLY a copy of the inputs;
  the run's working directory is the scratch dir; outputs are
  collected from one ``out/`` subdirectory;
* scrubbed environment — fixed allow-list, no credentials, no
  network by design (a run needing a credential is escalated, not
  run here);
* fresh mirror DB is an *input*: the caller passes the DB file to
  copy in (this adapter does not invent one);
* timeout (default 300 s) and output cap (default 1 MiB, matching
  the gateway body cap); a breach kills the run and is recorded as
  ``failed/timeout`` or ``failed/output_cap``, never retried silently;
* one append-only JSONL run log (``runs.jsonl``) + one captured-output
  file per run (``runs/<run-id>.out``, sha256 recorded in the log).

CONVERGENCE POINT (recorded, not silently duplicated): a parallel
worker (WF2-05, Batch 2) is building the workspace factory + the
shared T1 sandbox facility at the same time as this module. This
adapter is deliberately thin and exposes the same interface shape
(``run(kind, command, inputs, ...) -> run record``) so that in
Batch 3 the review workspace can swap this adapter for the factory's
sandbox without changing callers. Until that unification lands, this
module is the sandbox the hardware-review mechanism uses; it is not
presented as the shared facility.

HONEST LIMITS (Q7 §6.5, stated not hidden): T1 is a subprocess with
a scrubbed environment and a scratch working directory. It is NOT a
security boundary against a determined adversary — a run can still
read any file the OS user can read, can still open sockets (no egress
firewall is configured), and can still consume CPU/memory (no
cgroup/job-object limits in stdlib). T1 protects against mistakes
and ordinary misbehaviour — the actual threat model for Roger's own
workers running his own code — not against hostile code. If
untrusted third-party code ever enters the pipeline, T2/T3 become
required; that escalation is an owner decision.

Stdlib only.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

SANDBOX_VERSION = "review-sandbox-t1/0.1"
SANDBOX_TIER = "T1"

DEFAULT_TIMEOUT_S = 300
DEFAULT_OUTPUT_CAP_BYTES = 1_048_576  # 1 MiB, matching the gateway body cap

# Scrubbed-environment allow-list (Q7 §6.2): PATH, PYTHONPATH to
# stdlib only, TEMP/TMP inside the scratch dir. Nothing else is
# passed through — in particular no HOME (which could expose
# ~/.ssh, ~/.aws, credential stores), no credential-bearing vars.
_ENV_BASE = ("PATH",)


class SandboxError(Exception):
    """Base error for sandbox operations."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


class T1Sandbox:
    """One T1 sandbox facility rooted at ``root``.

    Layout under ``root``::

        runs/<run-id>/scratch/in/    # copied inputs only
        runs/<run-id>/scratch/work/  # the run's working directory
        runs/<run-id>/scratch/out/   # collected outputs
        runs/<run-id>/scratch/tmp/   # TEMP/TMP for the run
        runs/<run-id>.out            # captured stdout+stderr (capped)
        runs.jsonl                   # append-only run log

    The scratch dir is retained (read-only is the coordinator's
    step, not the run's) until the run record is verified, then
    deleted by the coordinator — never by the run itself.
    """

    def __init__(self, root):
        self.root = Path(root)
        self.runs_dir = self.root / "runs"
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.root / "runs.jsonl"

    # -- environment ----------------------------------------------------

    def scrubbed_env(self, tmp_dir: Path) -> dict:
        """The scrubbed environment for a run.

        Only PATH survives from the parent (plus the scratch TEMP/TMP
        dirs and a stdlib-only PYTHONPATH). Everything else — HOME,
        credentials, tokens, API keys, proxy settings — is dropped.
        """
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
               "PYTHONPATH": "",
               "PYTHONDONTWRITEBYTECODE": "1",
               "TMPDIR": str(tmp_dir),
               "TEMP": str(tmp_dir),
               "TMP": str(tmp_dir)}
        return env

    # -- runs ------------------------------------------------------------

    def run(self, kind, command, inputs=None, agent_id=None,
            case_id=None, timeout_s=DEFAULT_TIMEOUT_S,
            output_cap=DEFAULT_OUTPUT_CAP_BYTES) -> dict:
        """Run ``command`` (argv list, no shell) in a fresh scratch dir.

        ``inputs`` is a mapping ``name -> path`` (file or directory);
        each is copied into ``scratch/in/<name>`` and its sha256 is
        recorded. ``kind`` is a ``run_kind`` label (e.g.
        ``review_verify`` / ``producer_test`` / ``continuity_dryrun``).

        Returns the run record (also appended to ``runs.jsonl``)::

            {"run_id", "kind", "agent_id", "case_id", "command",
             "started_at", "finished_at", "exit_code", "result",
             "timeout": bool, "output_cap_exceeded": bool,
             "input_hashes": {name: sha256},
             "output_path", "output_sha256", "output_bytes",
             "scratch_dir", "sandbox_tier": "T1",
             "limits": "<honest T1 limits statement>"}

        ``result`` is one of ``pass`` (exit 0), ``fail`` (non-zero
        exit), ``failed/timeout``, ``failed/output_cap``,
        ``failed/error`` (could not start).
        """
        if not isinstance(command, (list, tuple)) or not command \
                or not all(isinstance(c, str) for c in command):
            raise SandboxError("command must be a non-empty argv list")
        if timeout_s is None or timeout_s <= 0:
            raise SandboxError("timeout_s must be positive")
        if output_cap is None or output_cap <= 0:
            raise SandboxError("output_cap must be positive")

        run_id = "run_" + uuid.uuid4().hex[:16]
        scratch = self.runs_dir / run_id / "scratch"
        in_dir = scratch / "in"
        work_dir = scratch / "work"
        out_dir = scratch / "out"
        tmp_dir = scratch / "tmp"
        for d in (in_dir, work_dir, out_dir, tmp_dir):
            d.mkdir(parents=True, exist_ok=True)

        input_hashes = {}
        for name, src in (inputs or {}).items():
            src = Path(src)
            if not src.exists():
                raise SandboxError("input %r not found: %s" % (name, src))
            dest = in_dir / name
            if src.is_dir():
                shutil.copytree(src, dest)
                # Hash the directory by hashing its files in order.
                digest = hashlib.sha256()
                for f in sorted(dest.rglob("*")):
                    if f.is_file():
                        digest.update(str(f.relative_to(dest)).encode())
                        digest.update(_sha256_file(f).encode())
                input_hashes[name] = digest.hexdigest()
            else:
                shutil.copy2(src, dest)
                input_hashes[name] = _sha256_file(dest)

        started = _now_iso()
        started_mono = time.monotonic()
        output_path = self.runs_dir / (run_id + ".out")
        chunks: list[bytes] = []
        state = {"total": 0, "cap_exceeded": False, "lock": threading.Lock()}

        def _reader(stream):
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                with state["lock"]:
                    state["total"] += len(chunk)
                    if state["total"] > output_cap:
                        state["cap_exceeded"] = True
                    chunks.append(chunk)

        result, exit_code, error = "pass", None, None
        try:
            proc = subprocess.Popen(
                list(command), cwd=str(work_dir),
                env=self.scrubbed_env(tmp_dir),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        except OSError as exc:
            result, error = "failed/error", "could not start: %s" % (exc,)
            proc = None
        if proc is not None:
            reader = threading.Thread(target=_reader,
                                      args=(proc.stdout,), daemon=True)
            reader.start()
            timed_out = False
            while proc.poll() is None:
                with state["lock"]:
                    cap_hit = state["cap_exceeded"]
                if cap_hit:
                    proc.kill()
                    break
                if time.monotonic() - started_mono > timeout_s:
                    timed_out = True
                    proc.kill()
                    break
                time.sleep(0.05)
            try:
                exit_code = proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                exit_code = proc.wait()
            reader.join(timeout=5)
            with state["lock"]:
                cap_hit = state["cap_exceeded"]
            if timed_out:
                result = "failed/timeout"
            elif cap_hit:
                result = "failed/output_cap"
            elif exit_code == 0:
                result = "pass"
            else:
                result = "fail"

        captured = b"".join(chunks)[:output_cap]
        with open(output_path, "wb") as fh:
            fh.write(captured)
        output_sha = hashlib.sha256(captured).hexdigest()

        record = {
            "run_id": run_id,
            "sandbox_version": SANDBOX_VERSION,
            "sandbox_tier": SANDBOX_TIER,
            "kind": kind,
            "agent_id": agent_id,
            "case_id": case_id,
            "command": list(command),
            "started_at": started,
            "finished_at": _now_iso(),
            "exit_code": exit_code,
            "result": result,
            "timeout": result == "failed/timeout",
            "output_cap_exceeded": result == "failed/output_cap",
            "error": error,
            "input_hashes": input_hashes,
            "output_path": str(output_path),
            "output_sha256": output_sha,
            "output_bytes": len(captured),
            "scratch_dir": str(scratch),
            "limits": ("T1: scratch-dir + scrubbed-env runner only — not a"
                       " security boundary; no egress control, no privilege"
                       " drop, no CPU/memory limits (see sandbox.py"
                       " docstring)."),
        }
        self._append_run(record)
        return record

    def _append_run(self, record: dict) -> None:
        with open(self.log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True,
                                ensure_ascii=False) + "\n")

    def read_log(self) -> list:
        """All run-log lines as dicts (empty list when no runs yet)."""
        if not self.log_path.exists():
            return []
        records = []
        with open(self.log_path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    records.append(json.loads(line))
        return records
