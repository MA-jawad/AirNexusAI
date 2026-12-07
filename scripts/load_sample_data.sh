#!/usr/bin/env bash
# Copy the small sample dataset (sample_data/) into data/, so the API and website start
# without downloads. Files that already exist in data/ are kept (never overwritten), so
# running it on a real installation changes nothing.
#
#   scripts/load_sample_data.sh
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
mkdir -p data/processed data/raw data/logs
copy_missing() { cp -r --update=none "$1" "$2" 2>/dev/null || cp -rn "$1" "$2"; }
copy_missing sample_data/processed/. data/processed/
copy_missing sample_data/raw/. data/raw/
echo "sample data in data/: $(find data/processed -type f | wc -l) processed files"
echo "week: $(python3 -c 'import json; d=json.load(open("sample_data/sample_info.json")); print(d["first_day_ist"], "to", d["last_day_ist"], "(IST),", len(d["stations"]), "stations")')"
