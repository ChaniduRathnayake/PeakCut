#!/usr/bin/env bash
# Start PeakCut on macOS and open it in your browser.
set -euo pipefail
cd "$(dirname "$0")"

for p in /opt/homebrew/opt/ffmpeg-full/bin /usr/local/opt/ffmpeg-full/bin /opt/homebrew/bin /usr/local/bin; do
  if [ -d "$p" ] && [[ ":$PATH:" != *":$p:"* ]]; then
    export PATH="$p:$PATH"
  fi
done

if [ ! -x .venv/bin/python ]; then
  echo "First-time setup has not run yet. Running setup.command..."
  ./setup.command
  exit 0
fi

echo "Starting PeakCut (press Ctrl+C in this window to stop)..."
exec .venv/bin/python -m studio.server
