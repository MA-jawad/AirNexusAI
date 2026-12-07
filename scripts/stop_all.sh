#!/usr/bin/env bash
# Stop every piece started by scripts/start_all.sh (docs/operations.md) and pause the
# watchdog, so it does not start them again. The tmux session "airq" itself stays.
#
#   scripts/stop_all.sh            everything
#   scripts/stop_all.sh web api    only these (the watchdog is not paused: it restarts them
#                                  within 10 min; pause it by hand: touch data/logs/watchdog.pause)
#
# Start again: scripts/start_all.sh (also resumes the watchdog).
set -uo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
SESSION=airq
ALL=(telegram web api live cams weather router llm)
LOCK=data/logs/openaq_latest.lock

say() { echo "$(date '+%F %T') $*"; }
has_window() { tmux list-windows -t "$SESSION" -F '#W' 2>/dev/null | grep -qx "$1"; }

pieces=("$@")
if ((${#pieces[@]} == 0)); then
  pieces=("${ALL[@]}")
  mkdir -p data/logs
  touch data/logs/watchdog.pause
  say "watchdog paused"
fi
for p in "${pieces[@]}"; do
  case $p in api) win=api-8010 ;; web) win=web-5180 ;; *) win=$p ;; esac
  has_window "$win" || continue
  if [[ $p == live ]]; then
    # Let a running hourly run finish (it holds the lock), at most 10 min.
    for i in $(seq 1 60); do
      flock -n "$LOCK" true && break
      ((i == 1)) && say "live: waiting for the current run to finish"
      sleep 10
    done
  fi
  if [[ $p == api || $p == web ]]; then
    tmux send-keys -t "$SESSION:$win" C-c
    sleep 1
  fi
  tmux kill-window -t "$SESSION:$win"
  say "stopped $p"
done
