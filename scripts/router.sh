#!/usr/bin/env bash
# GraphHopper routing server for the healthy routes, on 127.0.0.1:8020 (admin 8021).
# Runs in the foreground, e.g. in tmux window "router" of the session airq:
#
#   tmux new-window -d -t airq: -n router -c ~/projects/ap-air-quality scripts/router.sh   # start
#   tmux kill-window -t airq:router                                                       # stop
#
# The first start imports data/raw/osm/*.osm.pbf into data/processed/graphhopper/ (a few
# minutes); later starts load that graph in seconds. After a new OSM file, delete the
# graph-cache folder. Needs the files from scripts/router_setup.sh. Log: data/logs/graphhopper.log
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
JAVA=$(ls -d .cache/jdk/jdk-21*-jre 2>/dev/null | head -1)/bin/java
JAR=$(ls .cache/graphhopper/graphhopper-web-*.jar 2>/dev/null | head -1)
[[ -x $JAVA && -f $JAR ]] || { echo "Java or GraphHopper missing: run scripts/router_setup.sh"; exit 1; }
mkdir -p data/processed/graphhopper data/logs
exec "$JAVA" -Xms2g -Xmx"${GH_HEAP:-12g}" -jar "$JAR" server routing/graphhopper/config.yml
