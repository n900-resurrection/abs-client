#!/bin/bash
# Draw the icons of abs-client with ImageMagick: icon.png (256 px) and icons/48.png, icons/64.png (headphones on the dark rounded square).
# The PNGs are committed; run this only to change the design. Run on the host (see mk/app.mk).
set -euo pipefail
cd "$(dirname "$0")"
convert() { command convert +set date:create +set date:modify -define png:exclude-chunk=date,time "$@"; }
mkdir -p icons
convert -size 256x256 xc:none -fill '#26323f' -draw 'roundrectangle 8,8 247,247 44,44' \
  -fill none -stroke '#e8eef5' -strokewidth 18 -draw 'arc 56,46 200,200 180,360' -draw 'line 65,123 65,150' -draw 'line 191,123 191,150' \
  -stroke none -fill '#f28c1e' -draw 'roundrectangle 40,140 88,206 16,16' -draw 'roundrectangle 168,140 216,206 16,16' \
  icon.png
for s in 64 48; do convert icon.png -resize ${s}x${s} icons/$s.png; done
