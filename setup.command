#!/usr/bin/env bash
# One-click setup for PeakCut on macOS (Apple Silicon and Intel).
set -euo pipefail
cd "$(dirname "$0")"

echo "=== PeakCut macOS Setup ==="

# Link to GitHub repo for one-click Updates if unpacked from a Release ZIP and git is installed
if [ ! -d ".git" ] && command -v git >/dev/null 2>&1; then
  echo "Linking folder to ChaniduRathnayake/PeakCut for one-click updates..."
  git init -b main >/dev/null 2>&1 || true
  git remote add origin https://github.com/ChaniduRathnayake/PeakCut.git >/dev/null 2>&1 || true
  if git fetch --depth=1 origin main >/dev/null 2>&1; then
    git reset --mixed origin/main >/dev/null 2>&1 || true
    git branch --set-upstream-to=origin/main main >/dev/null 2>&1 || true
  fi
fi

# Ensure Homebrew on Apple Silicon and Intel is on PATH
for p in /opt/homebrew/bin /usr/local/bin; do
  if [ -d "$p" ] && [[ ":$PATH:" != *":$p:"* ]]; then
    export PATH="$p:$PATH"
  fi
done

if ! command -v brew >/dev/null 2>&1; then
  echo ""
  echo "Homebrew is not installed yet. Install it first from https://brew.sh :"
  echo '  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'
  echo "Then double-click setup.command again."
  read -r -p "Press Enter to close..." _
  exit 1
fi

# ffmpeg-full includes libass (animated ASS captions) and Apple VideoToolbox hardware encoding
if [ ! -x /opt/homebrew/opt/ffmpeg-full/bin/ffmpeg ] && [ ! -x /usr/local/opt/ffmpeg-full/bin/ffmpeg ]; then
  echo "Installing ffmpeg-full (captions + Apple GPU encoding)..."
  brew install ffmpeg-full
fi
for p in /opt/homebrew/opt/ffmpeg-full/bin /usr/local/opt/ffmpeg-full/bin; do
  if [ -d "$p" ]; then export PATH="$p:$PATH"; fi
done

# Find Python 3.11+ (or install python@3.12 via Homebrew)
PY=""
for cand in python3.13 python3.12 python3.11 /opt/homebrew/bin/python3.12 /usr/local/bin/python3.12 python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      PY="$(command -v "$cand")"
      break
    fi
  fi
done

if [ -z "$PY" ]; then
  echo "Installing Python 3.12..."
  brew install python@3.12 python-tk@3.12
  PY="$(brew --prefix python@3.12)/bin/python3.12"
else
  brew list python-tk@3.12 >/dev/null 2>&1 || brew install python-tk@3.12 || true
fi

echo "Using Python: $("$PY" --version)"

if [ -x .venv/bin/python ]; then
  if ! .venv/bin/python -c "import sys" >/dev/null 2>&1; then
    echo "Existing .venv belongs to another Mac/folder — rebuilding clean .venv..."
    rm -rf .venv
  fi
fi

if [ ! -x .venv/bin/python ]; then
  echo "Creating virtual environment (.venv)..."
  "$PY" -m venv .venv
fi

echo "Installing Python packages..."
.venv/bin/python -m pip install --upgrade pip -q
.venv/bin/python -m pip install -r requirements.txt

echo "Checking English speech model (about 480 MB on first run)..."
.venv/bin/python -m studio.fetch_model

echo "Building PeakCut.app desktop launcher..."
.venv/bin/python -m studio.launcher --make-app || true

echo ""
echo "Setup complete! Double-click PeakCut.app, Launcher.command, or start.command any time to open PeakCut."
read -r -p "Press Enter to start PeakCut now (or Ctrl+C to close)..." _
exec ./start.command
