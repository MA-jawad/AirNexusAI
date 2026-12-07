#!/usr/bin/env bash
# Start the API and the website in two windows of the tmux session "airq" (created if
# missing). Both listen on this PC only (127.0.0.1). The API restarts on code changes and
# the website reloads itself; stop them with Ctrl-C in their windows or `scripts/dev.sh stop`.
#
#   scripts/dev.sh          API http://127.0.0.1:8010/docs, website http://127.0.0.1:5180
#   scripts/dev.sh stop     stop both (closes the two windows this script opened)
#   SESSION=airq-test API_PORT=8011 WEB_PORT=5181 scripts/dev.sh    a second copy
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
SESSION=${SESSION:-airq}
API_PORT=${API_PORT:-8010}
WEB_PORT=${WEB_PORT:-5180}
API_WIN="api-$API_PORT"
WEB_WIN="web-$WEB_PORT"

in_use() { ss -ltn "( sport = :$1 )" | grep -q LISTEN; }
has_window() { tmux list-windows -t "$SESSION" -F '#W' 2>/dev/null | grep -qx "$1"; }

if [[ "${1:-}" == "stop" ]]; then
  for win in "$API_WIN" "$WEB_WIN"; do
    if has_window "$win"; then
      tmux send-keys -t "$SESSION:$win" C-c
      sleep 1
      tmux kill-window -t "$SESSION:$win"
      echo "stopped $win"
    fi
  done
  exit 0
fi

for port in "$API_PORT" "$WEB_PORT"; do
  if in_use "$port"; then
    echo "Port $port is already in use (already running?). Nothing started."
    exit 1
  fi
done

tmux has-session -t "$SESSION" 2>/dev/null || tmux new-session -d -s "$SESSION" -c "$ROOT"
tmux new-window -d -t "$SESSION:" -n "$API_WIN" -c "$ROOT"
tmux send-keys -t "$SESSION:$API_WIN" ".venv/bin/python -m backend --port $API_PORT --reload" Enter
tmux new-window -d -t "$SESSION:" -n "$WEB_WIN" -c "$ROOT/frontend"
tmux send-keys -t "$SESSION:$WEB_WIN" \
  "PATH=$ROOT/.venv/bin:\$PATH AIRQ_API_URL=http://127.0.0.1:$API_PORT npx vite --port $WEB_PORT" Enter

echo "Started in tmux session '$SESSION' (windows $API_WIN and $WEB_WIN):"
echo "  API      http://127.0.0.1:$API_PORT/docs"
echo "  website  http://127.0.0.1:$WEB_PORT"
echo "Watch them: tmux attach -t $SESSION    Stop: scripts/dev.sh stop"
