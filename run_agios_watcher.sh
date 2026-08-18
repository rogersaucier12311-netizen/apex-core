#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

mkdir -p inbox phone_drop/incoming phone_drop/processed phone_drop/failed logs

echo "AGIOS watcher starting"
echo "Inbox: $PWD/inbox"
echo "Phone drop: $PWD/phone_drop/incoming"

while true; do
  for f in phone_drop/incoming/*; do
    [ -f "$f" ] || continue
    case "${f,,}" in
      *.txt|*.md)
        base="$(basename "$f")"
        target="inbox/phone-$(date +%Y%m%d-%H%M%S)-$base"
        mv "$f" "$target"
        echo "QUEUED: $target"
        ;;
    esac
  done

  python3 agios_watcher.py >> logs/watcher.log 2>&1 &
  watcher_pid=$!

  trap 'kill "$watcher_pid" 2>/dev/null || true; exit 0' INT TERM
  wait "$watcher_pid"
done
