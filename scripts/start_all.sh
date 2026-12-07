#!/usr/bin/env bash
# Start every piece of the project in tmux session "airq" (docs/operations.md), exactly as
# they are started by hand, skipping any that already run:
#
#   llm       scripts/llm.sh             our Ollama on 127.0.0.1:11435
#   router    scripts/router.sh          GraphHopper on 127.0.0.1:8020
#   api       window api-8010            .venv/bin/python -m backend --port 8010 --reload
#   web       window web-5180            npx vite --port 5180 (in frontend/)
#   live      scripts/live_loop.sh       the hourly live loop
#   weather   pipeline.openmeteo_weather only while the ERA5 backfill has chunks left
#   cams      pipeline.cams --set cams   only while past CAMS years are missing
#   telegram  scripts/telegram.sh        the Telegram bot
#
#   scripts/start_all.sh                    everything (and resume the watchdog)
#   scripts/start_all.sh api web            only these
#   scripts/start_all.sh --restart router   stop one piece and start it again (the watchdog uses this)
#
# Stop everything: scripts/stop_all.sh. After a PC restart the user crontab runs this script
# (@reboot, scripts/install_cron.sh). Log of automatic starts: data/logs/start_all.log
set -uo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
export LANG=${LANG:-C.UTF-8}
SESSION=airq
ALL=(llm router api web live weather cams telegram)
PY=.venv/bin/python

say() { echo "$(date '+%F %T') $*"; }
in_use() { ss -ltn "( sport = :$1 )" | grep -q LISTEN; }
has_window() { tmux list-windows -t "$SESSION" -F '#W' 2>/dev/null | grep -qx "$1"; }
window_of() { case $1 in api) echo api-8010 ;; web) echo web-5180 ;; *) echo "$1" ;; esac; }

running() {
  case $1 in
    api) in_use 8010 ;;
    web) in_use 5180 ;;
    *) has_window "$1" ;;
  esac
}

stop_piece() {
  local win
  win=$(window_of "$1")
  has_window "$win" || return 0
  if [[ $1 == api || $1 == web ]]; then
    tmux send-keys -t "$SESSION:$win" C-c # as scripts/dev.sh stop
    sleep 1
  fi
  tmux kill-window -t "$SESSION:$win"
  say "stopped $1"
}

start_piece() {
  local p=$1 win
  win=$(window_of "$p")
  if running "$p"; then
    say "$p: already running"
    return 0
  fi
  case $p in
    weather | cams)
      if ! $PY -m backend.ops needed "$p" 2>/dev/null; then
        say "$p: backfill complete, not started"
        return 0
      fi
      ;;
  esac
  has_window "$win" && tmux kill-window -t "$SESSION:$win" # a window left without its server
  case $p in
    llm) tmux new-window -d -t "$SESSION:" -n llm -c "$ROOT" scripts/llm.sh ;;
    router) tmux new-window -d -t "$SESSION:" -n router -c "$ROOT" scripts/router.sh ;;
    live) tmux new-window -d -t "$SESSION:" -n live -c "$ROOT" scripts/live_loop.sh ;;
    telegram) tmux new-window -d -t "$SESSION:" -n telegram -c "$ROOT" scripts/telegram.sh ;;
    weather) tmux new-window -d -t "$SESSION:" -n weather -c "$ROOT" "$PY -m pipeline.openmeteo_weather" ;;
    cams) tmux new-window -d -t "$SESSION:" -n cams -c "$ROOT" "$PY -m pipeline.cams --set cams" ;;
    api) # as scripts/dev.sh: a shell in the window, the server typed into it
      tmux new-window -d -t "$SESSION:" -n api-8010 -c "$ROOT"
      tmux send-keys -t "$SESSION:api-8010" "$PY -m backend --port 8010 --reload" Enter
      ;;
    web)
      tmux new-window -d -t "$SESSION:" -n web-5180 -c "$ROOT/frontend"
      tmux send-keys -t "$SESSION:web-5180" \
        "PATH=$ROOT/.venv/bin:\$PATH AIRQ_API_URL=http://127.0.0.1:8010 npx vite --port 5180" Enter
      ;;
    *)
      say "unknown piece $p (pieces: ${ALL[*]})"
      return 1
      ;;
  esac
  say "$p: started (tmux window $SESSION:$win)"
}

tmux has-session -t "$SESSION" 2>/dev/null || tmux new-session -d -s "$SESSION" -c "$ROOT"

if [[ ${1:-} == --restart ]]; then
  shift
  for p in "$@"; do
    stop_piece "$p"
    start_piece "$p"
  done
  exit 0
fi

pieces=("$@")
((${#pieces[@]})) || pieces=("${ALL[@]}")
for p in "${pieces[@]}"; do
  start_piece "$p"
done
if [[ $# -eq 0 && -f data/logs/watchdog.pause ]]; then
  rm -f data/logs/watchdog.pause
  say "watchdog resumed"
fi
echo "Check everything in a minute: .venv/bin/python -m backend.ops check   (or tmux attach -t $SESSION)"
