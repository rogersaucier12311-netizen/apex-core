#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

echo "=== Ollama ==="
python3 ollama_healthcheck.py || true
echo
echo "=== Recent artifacts ==="
find artifacts -maxdepth 1 -type f -name '*.json' -printf '%TY-%Tm-%Td %TT %p\n' 2>/dev/null | sort -r | head -10
echo
echo "=== Recent worker log ==="
tail -30 logs/watcher.log 2>/dev/null || true
