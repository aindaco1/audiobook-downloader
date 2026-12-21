#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
export BUILD_DIR="${BUILD_DIR:-$PWD/dist}"
app="$BUILD_DIR/Audiobook Downloader.app"
case "${1:-}" in
  --debug|--logs|--telemetry|--verify|--build|"") ;;
  *) echo "Usage: $0 [--build|--verify|--debug|--logs|--telemetry]" >&2; exit 2;;
esac
if pgrep -f "^$app/Contents/MacOS/Audiobook Downloader$" >/dev/null; then
  echo "Close the app before rebuilding to protect active transfers." >&2
  exit 1
fi
script/engine.sh
script/runtime.sh
script/bundle.sh
case "${1:-}" in
  --build) exit 0 ;;
  --debug) exec lldb "$app/Contents/MacOS/Audiobook Downloader" ;;
esac
open -n "$app"
case "${1:-}" in
  --verify) sleep 3; pgrep -x "Audiobook Downloader" ;;
  --logs) exec log stream --level info --predicate 'process == "Audiobook Downloader"' ;;
  --telemetry) exec log stream --level debug --predicate 'subsystem == "io.github.aindaco1.audiobook-downloader"' ;;
esac
