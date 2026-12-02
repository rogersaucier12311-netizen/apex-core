#!/usr/bin/env bash
set -u

PROJECT="${RSOS_PROJECT:-/root/rsos_apex_builder}"
LOCKDIR="$PROJECT/data/locks"
LOGDIR="$PROJECT/outputs/logs"
LOCKFILE="$LOCKDIR/current_stage.lock"
HISTORY="$PROJECT/outputs/manifests/stage_run_history.jsonl"
# Refusal/event log (calibration safe_run_check evidence): one JSON line
# per guard refusal, stale-lock removal and detector report. Same
# record shape as engines/intake/safe_run_log.py; the guard writes it
# from bash via log_event() below. Best-effort only — a logging failure
# must never change whether a stage runs or refuses.
EVENTS_LOG="$PROJECT/outputs/manifests/safe_run_events.jsonl"

mkdir -p "$LOCKDIR" "$LOGDIR" "$(dirname "$HISTORY")"

cd "$PROJECT" || {
  echo "ERROR: Cannot enter $PROJECT"
  exit 1
}

STAGE_NAME="${1:-}"
shift || true
CMD="$*"

if [ -z "$STAGE_NAME" ] || [ -z "$CMD" ]; then
  echo "Usage:"
  echo "bash bin/rsos_safe_run.sh <stage_name> <command>"
  echo
  echo "Example:"
  echo "bash bin/rsos_safe_run.sh stage_4 bash bin/run_pipeline_stage_4.sh"
  exit 1
fi

active_rsos_processes() {
  # FIX (RC-1 / C-704): exclude this runner itself.
  # The runner is invoked as e.g.
  #   bash bin/rsos_safe_run.sh stage_4 bash bin/run_pipeline_stage_4.sh
  # so its OWN command line contains "bash bin/run_pipeline_stage_4.sh",
  # which matches the 'bash .*run_pipeline_stage' pattern below. The
  # 2026-05-21 version carried a comment claiming self-exclusion, but
  # the pattern still matched the runner's own argv (and any ancestor
  # "bash -lc" wrapper that invoked it), so every guarded stage refused
  # itself. Two filters close it:
  #   1. drop any line mentioning rsos_safe_run.sh — that process IS
  #      this guarded run (in any invocation form), not a conflict.
  #      A genuinely concurrent SECOND guarded stage is still caught,
  #      by the lock file above, not by this scan.
  #   2. drop our own PID explicitly ($$ was never filtered).
  # The scan keeps its purpose: catching UNGUARDED heavy RSOS processes
  # (raw "python3 scan_intake" etc. running outside the guard).
  ps aux | grep -E 'python3 .*scan_intake|python3 .*extract_atomic|python3 .*math_scoring|python3 .*vevo_router|python3 .*consultant_engine|python3 .*canonical_materializer|python3 .*revenue_engine|python3 .*resale_liability|python3 .*arbitrage|python3 .*maintenance|python3 .*optimization|python3 .*defensive|python3 .*topology|python3 .*research_fetcher|bash .*run_pipeline_stage' | grep -v grep | grep -v 'rsos_safe_run.sh' | awk -v self="$$" '$2 != self' || true
}

clear_stale_lock_if_needed() {
  if [ ! -f "$LOCKFILE" ]; then
    return 0
  fi

  LOCK_PID="$(grep '^pid=' "$LOCKFILE" 2>/dev/null | cut -d= -f2 || true)"

  if [ -n "$LOCK_PID" ] && ps -p "$LOCK_PID" >/dev/null 2>&1; then
    return 1
  fi

  echo "Stale lock found. Removing:"
  cat "$LOCKFILE"
  LOCK_CONTENTS="$(cat "$LOCKFILE")"
  rm -f "$LOCKFILE"
  log_event "stale_lock_removed" "stale_lock_removed" \
    "Stale lock removed; recorded owner pid no longer running." \
    "$LOCK_CONTENTS"
  return 0
}

write_history() {
  STATUS="$1"
  STARTED="$2"
  ENDED="$3"
  LOG="$4"

  python3 - << PY
import json
from pathlib import Path

record = {
    "stage": "$STAGE_NAME",
    "command": "$CMD",
    "status": "$STATUS",
    "started_at": "$STARTED",
    "ended_at": "$ENDED",
    "log": "$LOG"
}

Path("$HISTORY").parent.mkdir(parents=True, exist_ok=True)
with open("$HISTORY", "a", encoding="utf-8") as f:
    f.write(json.dumps(record) + "\\n")
PY
}

log_event() {
  # log_event <event> <reason_code> <reason> <detail>
  # Append one JSON line to $EVENTS_LOG (see safe_run_log.py for the
  # record shape). Values travel via the environment so quotes and
  # newlines in the detail survive intact. Best-effort: any failure
  # here is swallowed so logging can never change guard behaviour.
  # event: guard_refusal | stale_lock_removed
  # reason_code: lock_held | active_process | stale_lock_removed
  SAFE_EVENT_LOG="$EVENTS_LOG" \
  SAFE_EVENT_KIND="$1" \
  SAFE_EVENT_REASON_CODE="$2" \
  SAFE_EVENT_REASON="$3" \
  SAFE_EVENT_DETAIL="$4" \
  SAFE_EVENT_STAGE="$STAGE_NAME" \
  python3 - << 'PY' 2>/dev/null || true
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

record = {
    "event": os.environ["SAFE_EVENT_KIND"],
    "stage": os.environ["SAFE_EVENT_STAGE"],
    "reason_code": os.environ.get("SAFE_EVENT_REASON_CODE") or None,
    "reason": os.environ["SAFE_EVENT_REASON"],
    "created_at": datetime.now(timezone.utc).isoformat(),
    "report_id": "rep_" + uuid.uuid4().hex,
    "detail": os.environ.get("SAFE_EVENT_DETAIL") or "",
}
log = Path(os.environ["SAFE_EVENT_LOG"])
log.parent.mkdir(parents=True, exist_ok=True)
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps(record) + "\n")
PY
}

echo "=== RS OS SAFE RUNNER ==="
echo "Stage: $STAGE_NAME"
echo "Command: $CMD"
echo

clear_stale_lock_if_needed
if [ -f "$LOCKFILE" ]; then
  echo "ERROR: Another RS OS stage appears locked/running:"
  cat "$LOCKFILE"
  echo
  echo "Active processes:"
  active_rsos_processes
  echo
  echo "Do not start another heavy stage until this clears."
  log_event "guard_refusal" "lock_held" \
    "Refused: lock file present for a live stage." "$(cat "$LOCKFILE")"
  exit 1
fi

ACTIVE="$(active_rsos_processes)"
if [ -n "$ACTIVE" ]; then
  echo "WARNING: Active RS OS process detected:"
  echo "$ACTIVE"
  echo
  echo "Refusing to start another stage."
  echo "Use dashboard/watch only, or wait for the current process to finish."
  log_event "guard_refusal" "active_process" \
    "Refused: active RSOS process detected." "$ACTIVE"
  exit 1
fi

STAMP="$(date +%Y%m%d_%H%M%S)"
LOG="$LOGDIR/${STAGE_NAME}_${STAMP}.log"
STARTED="$(date -Iseconds)"

{
  echo "stage=$STAGE_NAME"
  echo "pid=$$"
  echo "started_at=$STARTED"
  echo "command=$CMD"
} > "$LOCKFILE"

cleanup() {
  rm -f "$LOCKFILE"
}
trap cleanup EXIT

echo "Lock created:"
cat "$LOCKFILE"
echo
echo "Log:"
echo "$LOG"
echo

set +e
bash -lc "$CMD" 2>&1 | tee "$LOG"
STATUS_CODE="${PIPESTATUS[0]}"
set -e

ENDED="$(date -Iseconds)"

if [ "$STATUS_CODE" -eq 0 ]; then
  echo
  echo "=== SAFE RUN COMPLETE ==="
  write_history "success" "$STARTED" "$ENDED" "$LOG"
else
  echo
  echo "=== SAFE RUN FAILED ==="
  echo "Exit code: $STATUS_CODE"
  write_history "failed:$STATUS_CODE" "$STARTED" "$ENDED" "$LOG"
fi

sync
exit "$STATUS_CODE"
