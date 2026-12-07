#!/usr/bin/env bash
# Get everything ready for a demo with one command:
#   1. check the processed data exists (else say which pipeline step to run);
#   2. compute the estimated-PM2.5 hexagons if missing (a few seconds);
#   3. start the hourly live loop in tmux window "live" (session airq) if it isn't running;
#   4. start the API and the website (scripts/dev.sh) unless they already run;
#   5. wait until both answer, then print the URLs.
#
#   scripts/demo.sh                     API 127.0.0.1:8010, website http://127.0.0.1:5180
#   SESSION=airq-test API_PORT=8011 WEB_PORT=5181 NO_LIVE=1 scripts/demo.sh   a test copy
#
# Stop the servers: scripts/dev.sh stop. Stop the live loop: tmux kill-window -t airq:live.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
SESSION=${SESSION:-airq}
API_PORT=${API_PORT:-8010}
WEB_PORT=${WEB_PORT:-5180}
PY=.venv/bin/python

in_use() { ss -ltn "( sport = :$1 )" | grep -q LISTEN; }
step() { echo "== $*"; }

[[ -x $PY ]] || { echo "No .venv: see README (Quick start)."; exit 1; }
for f in hourly.parquet aqi_hourly.parquet stations.parquet; do
  [[ -f data/processed/$f ]] || {
    echo "data/processed/$f is missing: run scripts/load_sample_data.sh or the data pipeline first (README)."
    exit 1
  }
done

step "Estimated-PM2.5 hexagons"
if [[ -f data/processed/grid_pm25_daily.parquet ]]; then
  echo "present"
else
  $PY -m pipeline.grid_pm25
fi

step "Hourly live loop"
if [[ -n ${NO_LIVE:-} ]]; then
  echo "skipped (NO_LIVE set)"
elif tmux list-windows -t airq -F '#W' 2>/dev/null | grep -qx live; then
  echo "already running in tmux window airq:live"
else
  tmux has-session -t airq 2>/dev/null || tmux new-session -d -s airq -c "$ROOT"
  tmux new-window -d -t airq: -n live -c "$ROOT" scripts/live_loop.sh
  echo "started in tmux window airq:live"
fi

step "API and website"
if in_use "$API_PORT" && in_use "$WEB_PORT"; then
  echo "already running on ports $API_PORT and $WEB_PORT"
else
  SESSION=$SESSION API_PORT=$API_PORT WEB_PORT=$WEB_PORT scripts/dev.sh
fi
for _ in $(seq 1 60); do
  if curl -sf "http://127.0.0.1:$API_PORT/api/v1/status" >/dev/null &&
    curl -sf "http://127.0.0.1:$WEB_PORT" >/dev/null; then
    status=$(curl -s "http://127.0.0.1:$API_PORT/api/v1/status")
    echo
    echo "Ready. Website: http://127.0.0.1:$WEB_PORT   API docs: http://127.0.0.1:$API_PORT/docs"
    echo "Data status: $status"
    echo "Demo ideas: switch on 'Estimated PM2.5', go to 2018-11-08 (Diwali), open Routes:"
    echo "  http://127.0.0.1:$WEB_PORT/?route=1&from=3409493&to=5628&mode=car&lambda=0.7"
    exit 0
  fi
  sleep 1
done
echo "The servers did not answer within 60 s: look at tmux session $SESSION."
exit 1
