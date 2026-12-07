#!/usr/bin/env bash
# Add the project's lines to the user crontab (no sudo; docs/operations.md):
#   @reboot        start everything 60 s after the PC starts (scripts/start_all.sh)
#   every 10 min   the watchdog (scripts/watchdog.sh)
# Other lines of the crontab are kept. Running it again changes nothing.
#
#   scripts/install_cron.sh           add (or update) the lines
#   scripts/install_cron.sh remove    remove them
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
TAG="# ap-air-quality"
LINES="@reboot sleep 60 && $ROOT/scripts/start_all.sh >> $ROOT/data/logs/start_all.log 2>&1 $TAG
*/10 * * * * $ROOT/scripts/watchdog.sh $TAG"

current=$(crontab -l 2>/dev/null | grep -v -F "$TAG" || true)
if [[ ${1:-} == remove ]]; then
  printf '%s\n' "$current" | sed '/^$/d' | crontab -
  echo "removed the ap-air-quality lines from the user crontab"
else
  printf '%s\n%s\n' "$current" "$LINES" | sed '/^$/d' | crontab -
  echo "user crontab now:"
  crontab -l
fi
