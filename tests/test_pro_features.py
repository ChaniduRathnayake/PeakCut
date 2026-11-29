"""Verification for Whisper 99-language ASR, Vision AI contact sheets, Smart Trim + Word Editor + Jump-Cuts,
Dynamic Zoom Punch-Ins + Pexels B-Roll, Background Music + SFX Voice Ducking, and Desktop Launcher."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-pro-")
os.environ.update(
    DATABASE_URL="", PEAKCUT_ACCOUNTS="0", PEAKCUT_PUBLIC_URL="http://127.0.0.1:8765",
    PEAKCUT_AI_PROVIDER="gemini", PEAKCUT_AI_MODELS="gemini-2.5-flash", PEAKCUT_AI_KEY="test-key-123456",
)
sys.path.insert(0, ".")
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from studio import ai, audio_fx, auth, brain, broll, config, creators, ctx, db, jobs, launcher, render, server, tools, trim, vision, whisper_asr  # noqa: E402

db.init()
tools.setup()
render.install_fonts()
fails = []
BASE = "http://127.0.0.1:8765"
H = {"Origin": BASE}
cl = TestClient(server.app, base_url=BASE, follow_redirects=False)


def check(name, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   got {got!r}"))
    ok or fails.append(name)


# ================================================================ 1. Multilingual Whisper ASR
check("Whisper recognizes Sinhala, Tamil, Hindi, Spanish and auto-detect",
      all(whisper_asr.known(x) for x in ("si", "ta", "hi", "es", "fr", "ja", "auto")))
check("Whisper leaves English/Arabic to sherpa-onnx and rejects made-up codes",
      any(whisper_asr.known(x) for x in ("en", "ar", "xx", "<b>", "")), False)
check("jobs.clean_options and creators accept Sinhala & Tamil while turning 'xx' into 'en'",
      (jobs.clean_options({"lang": "si"})["lang"], jobs.clean_options({"lang": "xx"})["lang"],
       creators._clean({"lang": "ta"})["lang"]), ("si", "en", "ta"))
fake_segs = [{"start": 0.2, "end": 1.4, "words": [{"word": " ආයුබෝවන්", "start": 0.2, "end": 0.8}, {"word": " world", "start": 0.85, "end": 1.3}]}]
conv = whisper_asr.words_from_segments(fake_segs)
check("Whisper word timestamps convert cleanly to PeakCut [{'w','s','e'}] format",
      [(w["w"], w["s"]) for w in conv], [("ආයුබෝවන්", 0.2), ("world", 0.85)])
sp_api = cl.get("/api/speech").json()
check("/api/speech exposes English and Sinhala main models (no Arabic) plus Whisper status",
      ("whisper" in sp_api and "si" in sp_api["whisper"]["langs"]
       and [m["lang"] for m in sp_api["models"]] == ["en", "si"]), True)
from studio import discover  # noqa: E402
check("Discover Live Streamers lists Sinhala and omits Arabic",
      ("si" in discover.LANGS and "ar" not in discover.LANGS), True)

# ================================================================ 2. Make a real test video for Vision, Jump-Cuts, B-Roll & BGM
work = Path(tempfile.mkdtemp(prefix="pc-provid-"))
src_vid = work / "talk.mp4"
broll_vid = work / "stock_vertical.mp4"
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=1280x720:r=30:d=10",
                "-f", "lavfi", "-i", "sine=f=320:d=10", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src_vid)],
               check=True)
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30:d=4",
                "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(broll_vid)],
               check=True)

# ---- Vision AI contact sheets + text-only fallback
sheets = vision.window_sheets(src_vid, 0.0, 10.0)
img = Image.open(io.BytesIO(sheets[0][0]))
check("Vision builds a 960x540 3x3 timestamped JPEG contact sheet",
      (len(sheets), sheets[0][1], img.size), (1, "image/jpeg", (960, 540)))
mlines = vision.visual_motion_lines(src_vid, 0.0, 10.0)
check("Vision produces synthetic visual scene lines for silent/low-speech videos", len(mlines) >= 3, True)

seen_imgs = []


def fake_ai_call(model, prompt, schema, timeout=None, temperature=0.4, images=None, thinking=""):
    seen_imgs.append(bool(images))
    if images and len(seen_imgs) == 1:
        raise ai.AIError('HTTP 400 {"error":"This model does not support image input"}')
    return ([{"start": 1.0, "end": 8.0, "score": 85, "hook": "Visual play", "title": "Great visual moment",
              "description": "Watch this", "hashtags": ["vlog"], "reason": "reaction"}], 120, 35)


with ctx.as_user(auth.local_user().id), patch.object(ai, "call", side_effect=fake_ai_call):
    # Silent video (`words=[]`) with `use_vision=True` + model rejecting images on try 1 -> retries without images & still finds clip!
    import numpy as np
    found, meta = brain.find_clips([], np.zeros(12), 10.0, title="Silent Vlog", video_src=src_vid, use_vision=True, min_len=5, max_len=10)
    check("Vision sends contact sheets and gracefully falls back if a text-only model rejects images",
          (seen_imgs, len(found), found[0]["title"]), ([True, False], 1, "Great visual moment"))

# ================================================================ 3. Smart Trim, Word Editor & Jump-Cuts
raw_words = [
    {"w": "Hello", "s": 0.20, "e": 0.55},
    {"w": "um", "s": 0.65, "e": 1.15},
    {"w": "everyone", "s": 1.25, "e": 1.80},
    # 1.7s dead-air silence between 1.80 and 3.50!
    {"w": "this", "s": 3.50, "e": 3.85},
    {"w": "uh", "s": 3.90, "e": 4.30},
    {"w": "works", "s": 4.35, "e": 4.90},
    {"w": "great.", "s": 5.00, "e": 5.60},
]
ana = trim.analyze_clip_words(raw_words, 0.0, 6.5, ["works"])
check("analyze_clip_words spots filler words, long pauses, and highlighted words",
      (ana["fillers"], ana["pauses"] >= 1, any(w["hl"] and w["w"] == "works" for w in ana["words"])), (2, True, True))
keeps = trim.plan_jump_cuts(raw_words, 0.0, 6.5)
remapped, jdur = trim.remap_words(raw_words, keeps, 0.0)
check("jump-cut planner cuts 'um'/'uh' and trims long pauses, shortening 6.5s clip cleanly",
      (len(keeps) >= 3, 2.8 <= jdur < 4.8, any(w["w"] in ("um", "uh") for w in remapped)), (True, True, False))

# ================================================================ 4. Audio FX, Pexels B-Roll & Full Pro Render
for tid in ("chill", "upbeat", "cinematic", "hype"):
    tp = audio_fx.track_path(tid)
    check(f"built-in '{tid}' background music WAV synthesizes cleanly", tp is not None and tp.stat().st_size > 100_000)
sfx_map = audio_fx.ensure_sfx()
check("whoosh and pop sound effects synthesize cleanly",
      sfx_map["whoosh"].is_file() and sfx_map["pop"].is_file())

# Test Pexels API key save + mocked B-roll fetch + full combined render (jump_cuts + punch_zoom + broll + bgm + sfx!)
r_px = cl.put("/api/pexels", json={"key": "pexels_secret_key_9876"}, headers=H).json()
check("Pexels API key saves and only exposes last 4 chars", (r_px["ready"], r_px["key_hint"]), (True, "9876"))


class FakePxResp:
    def __init__(self, status, data=None, content=b""):
        self.status_code, self._d, self.content = status, data or {}, content

    def json(self):
        return self._d


broll_bytes = broll_vid.read_bytes()
with patch.object(broll.httpx, "get", side_effect=lambda url, **_k: (
    FakePxResp(200, {"videos": [{"video_files": [{"file_type": "video/mp4", "width": 720, "height": 1280, "link": "https://cdn.pexels.test/v.mp4"}]}]})
    if "api.pexels.com" in url else FakePxResp(200, content=broll_bytes)
)):
    pro_clip = {
        "start": 0.0, "end": 8.5, "hook": "Pro clip test 🔥", "title": "Technology breakthrough",
        "style": "bounce", "layout": "blur", "highlight_words": ["works"],
        "jump_cuts": True, "punch_zoom": True, "broll": True, "bgm": "chill", "bgm_vol": 18, "sfx": True,
    }
    long_words = raw_words + [{"w": "technology", "s": 6.0, "e": 6.6}, {"w": "future.", "s": 6.7, "e": 7.4}]
    rendered = render.render_clip(src_vid, work / "out", "pro01", pro_clip, long_words, 1280, 720)
    mp4_out = work / "out" / rendered["file"]
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_name,width,height", "-of", "json", str(mp4_out)],
        capture_output=True, text=True, check=True,
    ).stdout
    pj = json.loads(probe)
    out_dur = float(pj["format"]["duration"])
    codecs = {s["codec_name"] for s in pj["streams"]}
    vstream = next(s for s in pj["streams"] if s["codec_name"] == "h264")
    check("combined render (jump-cuts + punch-zoom + Pexels B-roll + voice-ducked BGM + SFX + captions) produces valid 1080x1920 H.264+AAC MP4",
          (codecs, vstream["width"], vstream["height"], 3.0 < out_dur < 7.8), ({"h264", "aac"}, 1080, 1920, True))

# ---- API word editor & custom music upload endpoints
with ctx.as_user(auth.local_user().id):
    j = jobs.create({"type": "file", "path": str(src_vid), "name": "talk.mp4"}, {}, enqueue=False)
    j["source_path"], j["duration"], j["width"], j["height"] = str(src_vid), 10.0, 1280, 720
    (Path(j["dir"]) / "words.json").write_text(json.dumps(raw_words), encoding="utf-8")
    j["clips"].append({"id": "clip01", "start": 0.0, "end": 6.5, "status": "done", "file": "pro01.mp4",
                       "cover": "pro01.jpg", "hook": "Hi", "title": "T", "description": "", "hashtags": [], "score": 80})
    jobs.save(j)

w_res = cl.get(f"/api/jobs/{j['id']}/clips/clip01/words").json()
check("GET /api/jobs/{jid}/clips/{cid}/words returns words and filler stats for the Clip Editor",
      (len(w_res["words"]), w_res["fillers"]), (len(raw_words), 2))

wav_bytes = (audio_fx.audio_dir() / "bgm_chill.wav").read_bytes()
up = cl.post("/api/audio/upload", files={"file": ("my_beat.wav", wav_bytes, "audio/wav")}, headers=H)
check("custom background music uploads and lists cleanly",
      (up.status_code, any(t["id"] == "my_beat.wav" for t in up.json()["tracks"])), (200, True))
dl = cl.delete("/api/audio/my_beat.wav", headers=H)
check("custom background music deletes cleanly",
      (dl.status_code, any(t["id"] == "my_beat.wav" for t in dl.json()["tracks"])), (200, False))

# ================================================================ 5. Desktop Launcher & macOS .app bundle
hw = launcher.hardware_summary()
check("launcher.hardware_summary detects FFmpeg, video encoder, and speech device",
      (hw["ffmpeg"], bool(hw["video"]), bool(hw["speech"])), (True, True, True))
app_dir = Path(tempfile.mkdtemp(prefix="pc-macapp-"))
bundle = launcher.build_mac_app(app_dir)
icns_ok = (bundle / "Contents" / "Resources" / "AppIcon.icns").is_file() if sys.platform == "darwin" else True
check("launcher.build_mac_app creates a valid PeakCut.app bundle with Info.plist, executable, and AppIcon.icns",
      ((bundle / "Contents" / "Info.plist").is_file(), os.access(bundle / "Contents" / "MacOS" / "PeakCut", os.X_OK),
       (config.ROOT / "web" / "brand" / "app-icon.png").is_file(), icns_ok),
      (True, True, True, True))
check("Windows launcher C# stub and peakcut.ico are ready for csc.exe / shortcut compilation",
      ("pythonw.exe" in launcher._WIN_LAUNCHER_CS, "-m studio.launcher" in launcher._WIN_LAUNCHER_CS,
       "SetCurrentProcessExplicitAppUserModelID" in launcher._WIN_LAUNCHER_CS,
       (config.ROOT / "web" / "brand" / "peakcut.ico").is_file(),
       (any(p.name == "PeakCut.exe" and p.stat().st_size > 2048 for p in launcher.build_windows_app(app_dir))
        if os.name == "nt" and launcher._find_windows_csc() else launcher.build_windows_app(app_dir) == [])),
      (True, True, True, True, True))

# ---- Star on GitHub repo URL & update repo point to ChaniduRathnayake/PeakCut
from studio import updates as _updates
st_links = cl.get("/api/status").json().get("links") or {}
check("Star on GitHub button and auto-updater point to ChaniduRathnayake/PeakCut",
      (config.REPO_URL, st_links.get("repo"), _updates.REPO),
      ("https://github.com/ChaniduRathnayake/PeakCut", "https://github.com/ChaniduRathnayake/PeakCut", "ChaniduRathnayake/PeakCut"))

# ---- web/index.html inline JavaScript syntax check (macOS JavaScriptCore when present)
if sys.platform == "darwin" and shutil.which("osascript"):
    import re as _re
    js = _re.findall(r"<script[^>]*>(.*?)</script>", (config.ROOT / "web" / "index.html").read_text(encoding="utf-8"), _re.S)[-1]
    jsf = work / "index_check.js"
    jsf.write_text(js, encoding="utf-8")
    jsc = subprocess.run(
        ["osascript", "-l", "JavaScript", "-e",
         f'var s = ObjC.unwrap($.NSString.stringWithContentsOfFileEncodingError("{jsf}", $.NSUTF8StringEncoding, null)); new Function(s); "OK";'],
        capture_output=True, text=True,
    )
    check("web/index.html JavaScript parses with zero syntax errors", (jsc.returncode, jsc.stdout.strip()), (0, "OK"))

shutil.rmtree(app_dir, ignore_errors=True)
shutil.rmtree(work, ignore_errors=True)
db.engine.dispose()
shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
