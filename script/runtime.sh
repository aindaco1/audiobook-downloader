#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
out="${BUILD_DIR:-$PWD/dist}"
if [[ -z "${FFMPEG_ROOT:-}" ]]; then
  if [[ ! -d "$out/pv/.git" ]]; then
    git clone --filter=blob:none --no-checkout https://github.com/aindaco1/podcast-visualizer.git "$out/pv"
  fi
  git -C "$out/pv" checkout d7853fc04336788743f59191a611176a81d81800 -- runtime/macos-arm64/{lib,bin/ffmpeg,bin/ffprobe,COPYING.LGPLv2.1}
  FFMPEG_ROOT="$out/pv/runtime/macos-arm64"
fi
mkdir -p "$out/Media/bin"
cp "$FFMPEG_ROOT/bin/"{ffmpeg,ffprobe} "$out/Media/bin/"
ditto "$FFMPEG_ROOT/lib" "$out/Media/lib"
cp "$FFMPEG_ROOT/COPYING.LGPLv2.1" "$out/Media/"
script/speech.sh
chmod -R a+rX "$out/Media"
xattr -cr "$out/Media"
python3 script/sign.py "$out/Media"
python3 script/sign.py "$out/BookEngine"
