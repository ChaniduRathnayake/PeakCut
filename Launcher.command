#!/usr/bin/env bash
# Open the PeakCut Desktop Launcher GUI on macOS.
set -euo pipefail
cd "$(dirname "$0")"

for p in /opt/homebrew/opt/ffmpeg-full/bin /usr/local/opt/ffmpeg-full/bin /opt/homebrew/bin /usr/local/bin; do
  if [ -d "$p" ] && [[ ":$PATH:" != *":$p:"* ]]; then
    export PATH="$p:$PATH"
  fi
done

if [ ! -x .venv/bin/python ]; then
  ./setup.command
  exit 0
fi

exec .venv/bin/python -m studio.launcher "$@"
