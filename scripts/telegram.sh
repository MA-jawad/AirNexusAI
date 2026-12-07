#!/usr/bin/env bash
# The "Ask AP Air" Telegram bot (docs/telegram.md), long polling: no public server needed.
# Runs in the foreground and restarts the bot when it stops or crashes, e.g. in tmux window
# "telegram" of the session airq:
#
#   tmux new-window -d -t airq: -n telegram -c ~/projects/ap-air-quality scripts/telegram.sh   # start
#   tmux kill-window -t airq:telegram                                                         # stop
#
# Needs TELEGRAM_BOT_TOKEN in .env (never printed), our Ollama (window "llm") for questions
# and the router (window "router") for routes. Log: data/logs/telegram.log (no message text;
# the 7-day message log is data/logs/telegram_messages.jsonl).
set -uo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
mkdir -p data/logs
wait=10
while true; do
  start=$(date +%s)
  .venv/bin/python -u -m backend.bots.telegram 2>&1 | tee -a data/logs/telegram.log
  code=${PIPESTATUS[0]}
  if [[ $code -eq 2 ]]; then
    echo "$(date '+%F %T') bot not configured (exit 2): not restarting" | tee -a data/logs/telegram.log
    exit 2
  fi
  # Ran for a while: a fresh crash, restart soon. Crashing at once again: wait longer (max 5 min).
  (( $(date +%s) - start > 300 )) && wait=10 || wait=$(( wait * 2 > 300 ? 300 : wait * 2 ))
  echo "$(date '+%F %T') bot stopped (exit $code); restarting in ${wait} s" | tee -a data/logs/telegram.log
  sleep "$wait"
done
