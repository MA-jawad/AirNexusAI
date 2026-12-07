#!/usr/bin/env bash
# Keep the live tables up to date: run pipeline.openaq_latest once at start, then every
# hour at minute 20 IST (CPCB data reaches OpenAQ with some delay), until stopped. After a
# good run, pipeline.grid_pm25 refreshes the estimated-PM2.5 hexagons, pipeline.city_surface
# the street-scale Vijayawada surface (docs/routing_city.md) and pipeline.forecast_xgb the
# station forecasts (seconds; nothing when no newer data).
# Then, whatever the feed did, pipeline.firms --recent fetches the NASA FIRMS fires of the last
# 2 days (at most every 6 h; the run's status stays that of the OpenAQ part), and
# pipeline.cams --set forecast the CAMS model forecast at the stations (at most every 3 h;
# the website's labelled fallback while the feed is old), pipeline.news the news
# headlines (at most every 55 min; docs/news.md), and pipeline.gee --daily the satellite
# data of the last 12 days (at most every 20 h; docs/gee.md; log data/logs/gee.log) for the
# map's satellite layer.
# pipeline.datagov_check --weekly asks data.gov.in once a week whether its CPCB API returns data again
# (log data/logs/datagov_check.log; never used by the map; docs/live_fallback.md).
#
#   scripts/live_loop.sh            run in the foreground (e.g. in tmux window "live")
#   MINUTE=35 scripts/live_loop.sh  another minute of the hour
#
# - No overlap: each run holds data/logs/openaq_latest.lock (flock), so a run that is still
#   busy makes the next one skip.
# - A failed run (feed down, network error, OpenAQ error) is logged and the loop goes on.
#   openaq_latest fetches from each sensor's last reading we hold (up to 30 days back), so
#   when the feed comes back the next run catches up by itself.
# - Log: data/logs/openaq_latest.loop.log (start, output and exit code of every run).
#
# Stop: Ctrl-C in the window, or  tmux kill-window -t airq:live
set -u

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
MINUTE=${MINUTE:-20}
LOG="$ROOT/data/logs/openaq_latest.loop.log"
LOCK="$ROOT/data/logs/openaq_latest.lock"
BUSY=75 # flock's exit code when the previous run still holds the lock
IST_OFFSET=19800 # seconds

mkdir -p "$ROOT/data/logs"
ist() { TZ=Asia/Kolkata date '+%Y-%m-%d %H:%M:%S IST'; }

run_once() {
  echo "=== $(ist) run start" >>"$LOG"
  flock -n -E "$BUSY" "$LOCK" bash -c \
    ".venv/bin/python -m pipeline.openaq_latest && .venv/bin/python -m pipeline.grid_pm25 &&
     { .venv/bin/python -m pipeline.city_surface || echo 'city_surface failed (rest of run ok)';
       .venv/bin/python -m pipeline.forecast_xgb || echo 'forecast_xgb failed (rest of run ok)'; };
     rc=\$?
     .venv/bin/python -m pipeline.firms --recent || echo 'firms failed (rest of run ok)'
     .venv/bin/python -m pipeline.cams --set forecast || echo 'cams forecast failed (rest of run ok)'
     .venv/bin/python -m pipeline.news || echo 'news failed (rest of run ok)'
     .venv/bin/python -m pipeline.gee --daily >>data/logs/gee.log 2>&1 || echo 'satellite failed, see data/logs/gee.log (rest of run ok)'
     .venv/bin/python -m pipeline.datagov_check --weekly || echo 'data.gov.in check failed (rest of run ok)'
     exit \$rc" \
    >>"$LOG" 2>&1
  local rc=$?
  local what="ok"
  if ((rc == BUSY)); then
    what="skipped: previous run still busy"
  elif ((rc != 0)); then
    what="failed (exit $rc), see the log; trying again next hour"
  fi
  echo "=== $(ist) run end: $what" >>"$LOG"
  echo "$(ist)  run $what"
}

# Seconds until the next hh:MINUTE IST (always > 0).
seconds_to_next() {
  local now into wait
  now=$(date +%s)
  into=$(((now + IST_OFFSET) % 3600))
  wait=$(((MINUTE * 60 - into + 3600) % 3600))
  ((wait == 0)) && wait=3600
  echo "$wait"
}

echo "$(ist)  live loop started (every hour at minute $MINUTE IST); log: $LOG"
while true; do
  run_once
  wait=$(seconds_to_next)
  echo "$(ist)  next run at $(TZ=Asia/Kolkata date -d "@$(($(date +%s) + wait))" '+%H:%M IST')"
  sleep "$wait"
done
