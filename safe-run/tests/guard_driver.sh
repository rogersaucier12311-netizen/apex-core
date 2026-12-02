#!/usr/bin/env bash
# Test driver for the RSOS safe-run guard (RC-1 / C-704).
#
# Usage:
#   bash guard_driver.sh <function-file> bash bin/run_pipeline_stage_4.sh
#
# The driver's own argv contains "bash bin/run_pipeline_stage_4.sh",
# exactly like the real runner:
#   bash bin/rsos_safe_run.sh stage_4 bash bin/run_pipeline_stage_4.sh
# so the BUGGY guard matches the driver itself, and the FIXED guard
# must not. The driver sources the function file (which must define
# active_rsos_processes) and prints whatever the function prints.
# The Python test suite (test_safe_run.py) decides what the output
# must and must not contain.
set -u
FUNC_FILE="$1"
# shellcheck disable=SC1090
source "$FUNC_FILE"
active_rsos_processes
