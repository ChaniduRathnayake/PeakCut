# PeakCut

Turn long videos and live streams into captioned vertical clips, ready to post. Free and open source: run it on your own **Windows PC**, **Mac**, or **Linux server** with your own AI key or local model.

Paste a YouTube, Twitch, or Kick link (or upload a video file) and PeakCut finds the best moments using speech, audio energy, and visual keyframes, cuts them to 9:16, tracks the active speaker, adds animated word-by-word captions, zoom punch-ins, B-roll, and ducked background music, and can auto-post finished clips to **YouTube Shorts, Instagram Reels, TikTok, Facebook Page Reels, and X (Twitter)**.

---

## Key Features

- **Smart AI Clipping + Vision AI.** Transcribes speech locally and sends low-res 3×3 keyframe contact sheets to Vision-capable models (Gemini Vision, GPT-4o, Claude, local VLMs) so silent reactions, gaming plays, and visual highlights are caught alongside dialogue.
- **Speaker Face-Tracking (`Follow the speaker`).** OpenCV YuNet face detection keeps active speakers smoothly centered inside 9:16 vertical clips, alongside Blur, Fit, Fill, Split, and Facecam layouts.
- **Smart Trim & Caption Word Editor.** Fine-tune clip start/end handles, fix or delete individual caption words inline, and automatically jump-cut filler words (`um`, `uh`) and awkward pauses before re-rendering.
- **Dynamic Zoom Punch-Ins & Stock B-Roll.** Automatic subtle zoom punch-ins on emphasis words and hooks for higher viewer retention, plus optional vertical stock B-roll insertion powered by Pexels (`PEXELS_API_KEY`).
- **Background Music & SFX with Voice Ducking.** Mix built-in royalty-free tracks (`Chill`, `Upbeat`, `Cinematic`, `Hype`) or your own uploaded music plus `whoosh`/`pop` sound effects, automatically sidechain-ducked under speech so voices stay crisp.
- **99+ Languages (Local Speech-to-Text).** Fast local transcription via `sherpa-onnx` (**NVIDIA Parakeet** for English, **FastConformer** for Arabic) and **Whisper (`faster-whisper`)** for 99+ spoken languages (Sinhala, Tamil, Hindi, Spanish, French, Japanese, etc., plus auto-detect) — audio never leaves your machine.
- **Cross-Platform GPU Acceleration.**
  - **Video encoding:** Automatically uses **Apple VideoToolbox** on macOS, and **NVIDIA NVENC** / **AMD AMF** / **Intel Quick Sync** on Windows & Linux (with automatic CPU `x264` fallback).
  - **Speech-to-text:** Supports **NVIDIA CUDA 12** GPU acceleration on Windows & Linux (`setup.bat` offers one-key installation).
- **Live Stream Clipping & Creator Workspaces.** Record live YouTube, Twitch, or Kick streams into a rolling buffer and clip highlights while the stream is still live, with per-creator channels, styles, and posting schedules.
- **Multi-Platform Auto-Posting.** One-click OAuth connection and scheduled/automatic publishing to **YouTube Shorts**, **Instagram Reels**, **TikTok**, **Facebook Page Reels** (3-step Reels Graph API), and **X / Twitter** (OAuth 2.0 PKCE + chunked video upload).
- **Native Desktop Launcher (Windows & macOS).** Includes a native **PeakCut Launcher** Control Center (`PeakCut.exe` on Windows, `PeakCut.app` on macOS) showing live GPU/ASR hardware detection, server controls, Desktop Icon creation, and live logs.
- **Bring Your Own AI (Cloud or Local).** Works with **Google Gemini** (including free AI Studio keys with automatic fallback models), OpenAI, Grok, Groq, OpenRouter, Claude, DeepSeek, Mistral, or 100% local models via **Ollama** and **LM Studio**.

---

## Quick Start

Put PeakCut in a short, permanent folder:
- **Windows:** `C:\PeakCut` *(important: Windows cannot load speech/CUDA DLLs if a folder path exceeds 260 characters — avoid deep OneDrive or temporary folders).*
- **macOS / Linux:** `~/PeakCut`

---

## Running on Windows

### Option A — One-Click Setup & Desktop Launcher (Recommended)

1. **Clone or download into `C:\PeakCut`:**
   ```bat
   git clone https://github.com/ChaniduRathnayake/PeakCut.git C:\PeakCut
   cd C:\PeakCut
   ```
2. **Run first-time setup:** Double-click **`setup.bat`**. It automatically:
   - Installs **FFmpeg** (`Gyan.FFmpeg`) and **Python 3.12** via `winget` if missing *(if `winget` installs them for the first time, close the window and double-click `setup.bat` once more so Windows refreshes `PATH`)*.
   - Creates `.venv` and installs all Python dependencies.
   - Detects **NVIDIA GPUs** (`nvidia-smi`) and offers one-step **CUDA 12 + cuDNN 9** installation (`requirements-gpu.txt`) so both **NVENC video encoding** and **GPU speech-to-text** run on your graphics card.
   - Downloads the 480 MB English speech model.
   - Builds **`PeakCut.exe`** (with the PeakCut icon) and places **PeakCut** shortcuts on your **Desktop** and **Windows Start Menu**.
3. **Open PeakCut anytime:**
   - **Desktop App / Control Center:** Double-click **`PeakCut.exe`**, **`Launcher.bat`**, or the **PeakCut** icon on your Desktop / Start Menu. Click **▶ Start & Open PeakCut** to open the studio window (no black console window).
   - **Terminal Mode:** Double-click **`start.bat`** if you prefer running the server inside a standard terminal window at `http://127.0.0.1:8765`.

### Option B — Manual Windows Setup (PowerShell / CMD)

```powershell
winget install Gyan.FFmpeg
winget install Python.Python.3.12

git clone https://github.com/ChaniduRathnayake/PeakCut.git C:\PeakCut
cd C:\PeakCut
py -3.12 -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt

# Optional — for NVIDIA RTX / GTX cards (CUDA 12 GPU speech-to-text):
.\.venv\Scripts\pip install --upgrade --force-reinstall "sherpa-onnx==2.0.1+cuda12.cudnn9.onnxruntime1.28.2" -f https://k2-fsa.github.io/sherpa/onnx/cuda.html
.\.venv\Scripts\pip install -r requirements-gpu.txt

# Build PeakCut.exe + Desktop/Start Menu shortcuts and launch:
.\.venv\Scripts\python -m studio.launcher --make-app --shortcuts
.\.venv\Scripts\python -m studio.launcher
```

---

## Running on macOS (Apple Silicon & Intel)

### Option A — One-Click Setup & `PeakCut.app` (Recommended)

1. **Clone into `~/PeakCut`:**
   ```bash
   git clone https://github.com/ChaniduRathnayake/PeakCut.git ~/PeakCut
   cd ~/PeakCut
   ```
   *(Make sure [Homebrew](https://brew.sh) is installed first.)*
2. **Run first-time setup:** Double-click **`setup.command`** in Finder (or run `./setup.command`). It automatically:
   - Installs **`ffmpeg-full`** (includes `libass` for animated captions + **Apple VideoToolbox** hardware GPU encoding) and **`python@3.12`** + **`python-tk@3.12`**.
   - Creates `.venv` and installs all Python dependencies.
   - Downloads the 480 MB English speech model.
   - Builds the native **`PeakCut.app`** macOS bundle with Retina `AppIcon.icns`.
3. **Open PeakCut anytime:**
   - **Native macOS App:** Double-click **`PeakCut.app`** (or **`Launcher.command`**) in Finder — you can also drag `PeakCut.app` to `/Applications` or your Dock, or click **Desktop Icon** inside the Launcher.
   - **Terminal Mode:** Double-click **`start.command`** (or run `.venv/bin/python -m studio.server`) and open `http://127.0.0.1:8765`.

### Option B — Manual macOS Setup (Terminal)

```bash
brew install ffmpeg-full python@3.12 python-tk@3.12

git clone https://github.com/ChaniduRathnayake/PeakCut.git ~/PeakCut
cd ~/PeakCut
/opt/homebrew/bin/python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Build PeakCut.app and open the Desktop Launcher:
.venv/bin/python -m studio.launcher --make-app
open PeakCut.app
```

---

## Choose Your AI

Open PeakCut (`http://127.0.0.1:8765`), click the **AI** card at the bottom of the sidebar, choose your provider, paste your API key, and click **Save and test**. Your key is stored locally in `data/` and never shown again.

You can also configure AI in `.env` (dashboard settings take priority):

```ini
PEAKCUT_AI_PROVIDER=gemini
PEAKCUT_AI_MODELS=gemini-2.5-flash,gemini-2.5-flash-lite
PEAKCUT_AI_KEY=your-key-here
```

| `PEAKCUT_AI_PROVIDER` | Service | Where to get a key |
|---|---|---|
| `gemini` | Google Gemini (Free tier supported) | https://aistudio.google.com/apikey |
| `openai` | OpenAI | https://platform.openai.com/api-keys |
| `xai` | Grok (xAI) | https://console.x.ai |
| `groq` | Groq | https://console.groq.com/keys |
| `openrouter` | OpenRouter (many models, one key) | https://openrouter.ai/keys |
| `anthropic` | Claude | https://console.anthropic.com |
| `deepseek` | DeepSeek | https://platform.deepseek.com/api_keys |
| `mistral` | Mistral | https://console.mistral.ai/api-keys |
| `together`, `fireworks`, `cerebras`, `nvidia` | Hosted open models | each service's own site |
| `moonshot`, `qwen` | Kimi, Qwen | each service's own site |
| `lmstudio` | Local model on your machine, no key | https://lmstudio.ai |
| `ollama` | Local model on your machine, no key | https://ollama.com |
| `custom` | Any OpenAI-compatible URL (`PEAKCUT_AI_BASE_URL`) | |

---

## Multilingual Speech-to-Text (English, Arabic & 99+ Whisper Languages)

- **English** uses NVIDIA Parakeet (`sherpa-onnx`, ~480 MB, downloaded automatically on first start).
- **Arabic** uses NVIDIA FastConformer (~107 MB, downloadable in **Settings → Speech models**).
- **99+ other languages** (Sinhala, Tamil, Hindi, Spanish, French, German, Japanese, Korean, Portuguese, etc., plus **Auto-detect**) use **Whisper (`faster-whisper`)** with word-level timestamps. Select the spoken language under **Options** when adding a video or on a Creator's **Setup** page — the multilingual Whisper model downloads automatically when first needed (configurable via `PEAKCUT_WHISPER_MODEL=small` or `turbo`).

---

## Configuration (`.env`)

All settings are optional on a personal computer and documented in [`.env.example`](.env.example):

| Setting | Purpose |
|---|---|
| `PEAKCUT_AI_PROVIDER`, `PEAKCUT_AI_MODELS`, `PEAKCUT_AI_KEY` | AI provider, comma-separated fallback models, and API key |
| `PEAKCUT_ENCODER` | Video encoder override (`videotoolbox`, `nvenc`, `amf`, `qsv`, `x264`; automatic when empty) |
| `PEAKCUT_ASR_PROVIDER` | Speech device (`auto`, `cuda`, or `cpu`) |
| `PEAKCUT_WHISPER_MODEL` | Whisper model size for 99+ languages (`tiny`, `base`, `small`, `turbo`, `large-v3-turbo`) |
| `PEXELS_API_KEY` | Optional free Pexels API key for automatic vertical B-roll overlays (or set in **Settings → AI**) |
| `PEAKCUT_FB_APP_ID`, `PEAKCUT_FB_APP_SECRET` | Optional Meta App credentials for Facebook Page Reels auto-posting |
| `PEAKCUT_X_CLIENT_ID`, `PEAKCUT_X_CLIENT_SECRET` | Optional X (Twitter) OAuth 2.0 credentials for video posting |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Optional Google OAuth credentials for Sign-in & YouTube Shorts |
| `PEAKCUT_ACCOUNTS` | Set to `1` on shared servers to require user accounts & sign-in |
| `PEAKCUT_DATA` | Folder for videos, clips, database, and models (default `./data`) |

---

## Project Architecture

| Path | Description |
|---|---|
| `studio/` | FastAPI backend: clip pipeline (`jobs.py`, `render.py`), AI (`ai.py`, `brain.py`, `vision.py`), face tracking (`reframe.py`), smart trim (`trim.py`), B-roll & zoom (`broll.py`), audio mixing (`audio_fx.py`), speech (`transcribe.py`, `whisper_asr.py`), social posting (`accounts.py`, `posting.py`), and desktop launcher (`launcher.py`) |
| `web/` | Single-page Studio UI, landing page, authentication, and admin dashboard (plain HTML, CSS & JS — zero build step) |
| `tests/` | Automated end-to-end & unit test suites running against isolated temporary data directories |
| `deploy/`, `Dockerfile`, `docker-compose.yml` | Single-server Docker deployment with PostgreSQL and automatic HTTPS via Caddy (see [DEPLOY.md](DEPLOY.md)) |

---

## Running Tests

```bash
# macOS / Linux
.venv/bin/python tests/run.py

# Windows
.\.venv\Scripts\python.exe tests\run.py
```

Starts an isolated test instance on a temporary port and temporary data directory — requires no API keys and never touches your real clips or settings.

---

## Updating

PeakCut checks `https://github.com/ChaniduRathnayake/PeakCut` in the background and shows an **Update now** banner in the dashboard when new commits land on `main`, or you can update manually:

```bash
git pull && .venv/bin/pip install -r requirements.txt
```
*(On Windows: `git pull && .\.venv\Scripts\pip install -r requirements.txt`)*

---

## Security & Responsible Use

- With accounts off (`PEAKCUT_ACCOUNTS=0`, the default for desktop use), PeakCut binds strictly to `127.0.0.1` and blocks cross-origin requests. Turn `PEAKCUT_ACCOUNTS=1` on before exposing PeakCut to a network.
- Only clip and publish content you created or have permission to use, in accordance with each platform's terms of service.

## Licence

[MIT](LICENSE). Caption fonts in `studio/fonts/` (Anton, Archivo Black, Poppins) are licensed under the SIL Open Font License. See [TRADEMARKS.md](TRADEMARKS.md) regarding the PeakCut name and artwork.
