#!/usr/bin/env bash
# One watchdog round (backend/ops.py, docs/operations.md), run every 10 minutes by the user
# crontab (scripts/install_cron.sh). A round still busy (e.g. waiting for a restarted router)
# makes the next one skip. Log: data/logs/watchdog.log
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT" || exit 1
export LANG=${LANG:-C.UTF-8}
mkdir -p data/logs
# Keep the log small: the newest 5,000 lines.
if [[ -f data/logs/watchdog.log ]] && (($(wc -l <data/logs/watchdog.log) > 6000)); then
  tail -n 5000 data/logs/watchdog.log >data/logs/watchdog.log.tmp && mv data/logs/watchdog.log.tmp data/logs/watchdog.log
fi
exec flock -n data/logs/watchdog.lock .venv/bin/python -m backend.ops watchdog >>data/logs/watchdog.log 2>&1
