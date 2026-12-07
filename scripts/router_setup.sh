#!/usr/bin/env bash
# Download what the routing server needs, all inside the project (nothing system-wide):
# - Java 21 runtime (Eclipse Temurin; GraphHopper 11 needs Java >= 17, the PC has 11)
#   -> .cache/jdk/
# - GraphHopper 11.1 web JAR -> .cache/graphhopper/
# - OpenStreetMap, Geofabrik's India "Southern Zone" extract (AP + neighbours; there is no
#   AP-only extract) -> data/raw/osm/ (ODbL, © OpenStreetMap contributors)
# Checksums are verified (Java: SHA-256 from Adoptium; OSM: Geofabrik's MD5).
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
JRE_URL="https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.12.1%2B1/OpenJDK21U-jre_x64_linux_hotspot_21.0.12.1_1.tar.gz"
JRE_SHA256=2413149700df0f7d440500a84a8f764c535f21e5a5e87d38328b64eec2c5b500
GH_URL=https://github.com/graphhopper/graphhopper/releases/download/11.1/graphhopper-web-11.1.jar
OSM=southern-zone-261009.osm.pbf
OSM_URL=https://download.geofabrik.de/asia/india/$OSM

mkdir -p .cache/jdk .cache/graphhopper data/raw/osm
if ! ls -d .cache/jdk/jdk-21*-jre >/dev/null 2>&1; then
  curl -sL -o .cache/jdk/jre21.tar.gz "$JRE_URL"
  echo "$JRE_SHA256  .cache/jdk/jre21.tar.gz" | sha256sum -c
  tar -xzf .cache/jdk/jre21.tar.gz -C .cache/jdk && rm .cache/jdk/jre21.tar.gz
fi
[[ -f .cache/graphhopper/graphhopper-web-11.1.jar ]] ||
  curl -sL -o .cache/graphhopper/graphhopper-web-11.1.jar "$GH_URL"
if [[ ! -f data/raw/osm/$OSM ]]; then
  (cd data/raw/osm && curl -sL -o "$OSM" "$OSM_URL" && curl -sL -o "$OSM.md5" "$OSM_URL.md5" &&
    md5sum -c "$OSM.md5" &&
    date -u +"downloaded %Y-%m-%dT%H:%M:%SZ from $OSM_URL (OpenStreetMap contributors, ODbL)" >"$OSM.source.txt")
fi
echo "ready: $(ls -d .cache/jdk/jdk-21*-jre) .cache/graphhopper/graphhopper-web-11.1.jar data/raw/osm/$OSM"
