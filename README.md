# PeakCut Studio

Self-hosted AI video clipping, **OpenCut multi-track timeline editor**, **Movie Clipper & Recap Studio**, live stream recorder, and multi-platform social publisher. Free and open source — runs locally on **Windows 10/11** (NVIDIA RTX NVENC + CUDA), **macOS** (Apple Silicon VideoToolbox & Intel), and **Linux** using your own AI key or local model.

---

## Highlights

- **Smart AI Clipping + Vision AI:** Finds viral moments from YouTube, Twitch, Kick, or local video files using local speech-to-text, audio loudness, and 3×3 keyframe contact sheets sent to multimodal models (Gemini Vision, GPT-4o, Claude, local VLMs).
- **Full-Frame Multi-Track Timeline Editor:** Built-in non-linear editor (`Timeline Editor`) with Video, PiP Overlay, Text, Stickers, Auto-Captions, Main Audio & BGM/SFX tracks, ease keyframes, shape masks, color-grading LUTs, transitions, and hardware GPU MP4 export.
- **Movie Clipper & Recap Studio (`Movie Studio`):**
  - **Split Movie into Parts:** Cut full `.mkv`/`.mp4`/`.mov` movies by exact typed timeframes (`00:01:30 - 00:03:10 Rooftop chase`) or every `N` minutes with frame-accurate GPU cuts, `"Part N/M"` badges, looping bottom gameplay/satisfying video (`bgsplit`), and one-click **ZIP** download.
  - **AI Story Highlights (`9:16` & `16:9`):** Scouts feature-length films across acts and stitches the best scenes with `0.35s` crossfades and remapped captions.
  - **AI Recap Narrator:** Synthesizes per-scene story narration using free neural voices (`edge-tts` with offline system TTS fallback) mixed over sidechain-ducked movie audio.
  - **Instant MKV/MP4 Subtitle Extraction & Camera-Cut Snapping:** Reads embedded subtitle tracks in seconds (skipping 15-minute ASR) and snaps scene cuts cleanly using `-copyts` frame detection.
- **Sinhala (`සිංහල`), Singlish & 99+ Spoken Languages:**
  - **English** via NVIDIA Parakeet (`sherpa-onnx`, ~480 MB) and **Sinhala · සිංහල** + 98 other languages via **Whisper (`faster-whisper`)** with word-level timestamps — 100% offline on your machine.
  - Caption translation into **English**, **Sinhala (`සිංහල`)**, **Singlish (Roman Sinhala)**, **Hinglish**, **Hindi**, **Spanish**, **French**, and more.
- **Speaker Face-Tracking & Pro Effects:** OpenCV YuNet `Follow the speaker` layout, automatic `um`/`uh` filler & silence jump-cuts, dynamic zoom punch-ins, vertical Pexels B-roll, and voice-ducked background music + SFX.
- **Multi-Platform Auto-Posting:** Scheduled and automatic publishing to **YouTube Shorts**, **Instagram Reels**, **TikTok**, **Facebook Page Reels**, and **X (Twitter)**.
- **Native Desktop Launchers & One-Click GitHub Auto-Updates:** Portable **`PeakCut.exe`** (Windows) and **`PeakCut.app`** (macOS) with live update notifications from [`ChaniduRathnayake/PeakCut`](https://github.com/ChaniduRathnayake/PeakCut).

---

## Before You Install — Important Folder Rule

Always extract or clone PeakCut into a **short, permanent folder**:
- **Windows:** `C:\PeakCut` *(Windows cannot load speech/CUDA `.dll` files when paths exceed 260 characters — avoid deep Desktop, OneDrive, or temporary folders).*
- **macOS:** `~/PeakCut` or `/Applications/PeakCut`

> **Copying Between Two PCs:** Never copy the hidden `.venv` folder from one PC to another — Python virtual environments store machine-specific user paths. Use a Release `.zip` or `git clone` instead (if you do copy a folder with `.venv` to another PC, `setup.bat` and `PeakCut.exe` will automatically detect and rebuild `.venv` for the new PC).

---

## Running on Windows 10 / 11

### Option 1 — From the Release ZIP (Easiest, No Git Required)

1. Extract `PeakCut-v2.1.0-Windows-x64.zip` so the folder sits at **`C:\PeakCut`**.
2. Open `C:\PeakCut` and double-click **`setup.bat`** *(or double-click **`PeakCut.exe`**, which launches `setup.bat` automatically on first run)*.
   - Unblocks downloaded files so Windows SmartScreen doesn't get in the way.
   - Automatically installs **FFmpeg** and **Python 3.12** (via `winget` or direct official `python.org` / `gyan.dev` fallback if missing) and refreshes `PATH` immediately in the same window.
   - Creates a clean `.venv` for that PC and installs all packages (`requirements.txt`).
   - Detects **NVIDIA RTX / GTX GPUs** (`nvidia-smi`) and offers one-key **CUDA 12 + cuDNN 9** setup (`requirements-gpu.txt`) for both **NVENC** GPU video encoding and GPU speech-to-text.
   - Downloads the ~480 MB offline English speech model.
   - Compiles a native **`PeakCut.exe`** on your PC and creates **PeakCut** shortcuts on your **Desktop** and **Start Menu**.
3. **Launch anytime:**
   - **Desktop App / Control Center:** Double-click **`PeakCut.exe`** (or your **Desktop PeakCut icon** / **`Launcher.bat`**), then click **▶ Start & Open Studio**.
   - **Console Server Mode:** Double-click **`start.bat`** to run the server directly in a terminal at `http://127.0.0.1:8765`.

### Option 2 — Clone with Git on Windows (PowerShell / CMD)

```bat
git clone https://github.com/ChaniduRathnayake/PeakCut.git C:\PeakCut
cd C:\PeakCut
setup.bat
```

Or step-by-step in PowerShell:

```powershell
winget install Gyan.FFmpeg
winget install Python.Python.3.12

git clone https://github.com/ChaniduRathnayake/PeakCut.git C:\PeakCut
cd C:\PeakCut
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Optional — NVIDIA RTX / GTX CUDA 12 GPU speech-to-text:
.\.venv\Scripts\python.exe -m pip install --upgrade --force-reinstall "sherpa-onnx==2.0.1+cuda12.cudnn9.onnxruntime1.28.2" -f https://k2-fsa.github.io/sherpa/onnx/cuda.html
.\.venv\Scripts\python.exe -m pip install -r requirements-gpu.txt

# Build native PeakCut.exe + Desktop/Start Menu shortcuts and open Launcher:
.\.venv\Scripts\python.exe -m studio.launcher --make-app --rebuild --shortcuts
.\PeakCut.exe
```

---

## Running on macOS (Apple Silicon M1/M2/M3/M4 & Intel)

### Prerequisite — Homebrew

If you don't have [Homebrew](https://brew.sh) installed yet, open **Terminal** once and run:

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

### Option 1 — From the Release ZIP / `.tar.gz`

1. Extract `PeakCut-v2.1.0-macOS-Universal.zip` (or `.tar.gz`) and move the `PeakCut` folder to **`~/PeakCut`** (or `/Applications/PeakCut`).
2. Clear macOS Gatekeeper quarantine on the downloaded folder (run once in **Terminal**):
   ```bash
   xattr -cr ~/PeakCut
   ```
3. Double-click **`setup.command`** in Finder *(or double-click **`PeakCut.app`**, which opens `setup.command` in Terminal automatically on first run)*. It will:
   - Install **`ffmpeg-full`** (required for `libass` animated captions + **Apple VideoToolbox** GPU encoding) and **`python@3.12`** + **`python-tk@3.12`**.
   - Create `.venv` and install all Python packages.
   - Download the ~480 MB offline English speech model.
   - Stamp Retina icons onto **`PeakCut.app`**.
4. **Launch anytime:**
   - **Native macOS App:** Double-click **`PeakCut.app`** (you can drag it to your Dock) and click **▶ Start & Open Studio**.
   - **Terminal Mode:** Double-click **`start.command`** (or run `.venv/bin/python -m studio.server`) and open `http://127.0.0.1:8765`.

### Option 2 — Clone with Git on macOS (Terminal)

```bash
git clone https://github.com/ChaniduRathnayake/PeakCut.git ~/PeakCut
cd ~/PeakCut
./setup.command
```

Or manually in Terminal:

```bash
brew install ffmpeg-full python@3.12 python-tk@3.12

git clone https://github.com/ChaniduRathnayake/PeakCut.git ~/PeakCut
cd ~/PeakCut
/opt/homebrew/bin/python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

.venv/bin/python -m studio.launcher --make-app
open PeakCut.app
```

---

## Set Up Your AI Key (Free Cloud or Local)

1. Open PeakCut (`http://127.0.0.1:8765`) and click the **AI** card at the bottom-left of the sidebar.
2. Pick **Google Gemini** (free key from [Google AI Studio](https://aistudio.google.com/apikey)), paste your key, and press **Save** — PeakCut automatically selects a fast primary model plus a backup model for daily limits.
3. Also supports **OpenAI**, **Claude**, **Groq**, **Grok (xAI)**, **OpenRouter**, **DeepSeek**, **Mistral**, or 100% offline local models via **Ollama** and **LM Studio** (no API key needed).

*(Note: **Movie Studio → Split into Parts** and the **Timeline Editor** also work without an AI key!)*

---

## Speech Models (English, Sinhala & 99+ Languages)

- **English** (`NVIDIA Parakeet`, ~480 MB) downloads automatically during setup.
- **Sinhala · සිංහල** & **99+ Whisper languages** (`faster-whisper`, ~465 MB) can be added anytime in **Settings → Speech models** (or with one click when clipping a Sinhala / multilingual video).

---

## Updating PeakCut

- **Inside the App:** PeakCut checks [`ChaniduRathnayake/PeakCut`](https://github.com/ChaniduRathnayake/PeakCut) every minute, notifies you with a banner & bell alert when updates arrive, and lets you click **Update now** (or enable **Update automatically** in **Settings → Updates**).
- **Via Terminal:**
  - **Windows:** `git pull && .\.venv\Scripts\python.exe -m pip install -r requirements.txt`
  - **macOS / Linux:** `git pull && .venv/bin/python -m pip install -r requirements.txt`

---

## Building Distributable Releases (`Releases/`)

To generate clean Windows (`.zip`) and macOS (`.zip` + `.tar.gz`) release packages into `Releases/`:

```powershell
.\.venv\Scripts\python.exe tools\build_releases.py
```

---

## Running Automated Tests

```powershell
# Windows
.\.venv\Scripts\python.exe tests\run.py

# macOS / Linux
.venv/bin/python tests/run.py
```

Runs 70+ isolated test suites in temporary directories without touching your videos, clips, or keys.

---

## Security & Licence

- By default (`PEAKCUT_ACCOUNTS=0`), PeakCut listens strictly on `127.0.0.1` and blocks cross-origin requests. Set `PEAKCUT_ACCOUNTS=1` before exposing a server on a network (see [DEPLOY.md](DEPLOY.md)).
- Licensed under [MIT](LICENSE). Caption fonts in `studio/fonts/` use the SIL Open Font License. See [TRADEMARKS.md](TRADEMARKS.md).
