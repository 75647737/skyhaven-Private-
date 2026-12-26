#!/usr/bin/env bash
# Builds every Skyhaven TV media file into OUTDIR (default tools/stream/media), in the stream's exact format.
# Run from anywhere; needs ffmpeg and the repo's videos (git lfs pull first). Rebuilds only what is missing.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
OUT="${1:-$HERE/media}"
mkdir -p "$OUT"
P="python3 $HERE/prepare.py"

card() { [ -s "$OUT/$1" ] || { echo "card  $1"; $P card "$OUT/$1" "${@:2}"; }; }
clip() { [ -s "$OUT/$2" ] || { echo "video $2"; $P video "$REPO/$1" "$OUT/$2"; }; }

# Channel cards (original designs: navy, cream text, a thin red line)
card ident.ts            6 "SKYHAVEN" "A Skytrade Aviation original series"
card upnext-skyhaven.ts  5 "Up next" "Skyhaven"
card upnext-ep1.ts       5 "Up next" "Skyhaven: The Dream"
card coming-soon.ts      5 "Coming soon" "First looks at the new 3D Skyhaven"
card endcard.ts          7 "SKYHAVEN" "A Skytrade Aviation original series" "www.skytradeaviation.com" "A fictional story. Not financial advice."
card back-to-desk.ts     4 "Next" "The World Desk"

# Episodes
clip episodes/ep01/ep01_act2_part1_morning.mp4  ep1-act2-morning.ts
clip episodes/pilot-2d-the-call/skyhaven-pilot-the-call.mp4  the-call.ts

# 3D first looks
clip videos/breakfast_v001.mp4          look-breakfast.ts
clip videos/family_walk_v003.mp4        look-family-walk.ts
clip videos/greeting_walk_v002.mp4      look-greeting-walk.ts
clip videos/ace_drive_airport_v001.mp4  look-drive-airport.ts
clip videos/ace_drive_rules_v001.mp4    look-drive-rules.ts
clip videos/airport_gateway_v001.mp4    look-airport-gateway.ts
clip videos/airport_runways_v001.mp4    look-airport-runways.ts

for f in "$OUT"/*.ts; do $P check "$f"; done
