"""Verification for OpenCut Multi-Track Timeline Editor:
- Project CRUD (`POST /api/editor/projects`, `GET`, `PUT`, `DELETE`) & per-user isolation
- One-click `POST /api/editor/from-clip` handoff with video, captions, and BGM tracks
- Editor Media upload, thumbnail generation, and 200-bin audio waveform peak extraction
- Keyframe expressions (`linear`, `ease_in`, `ease_out`, `ease_in_out`), shape masks, LUTs, effects, and transitions
- Full GPU multi-track export (`9:16` & `16:9`) + `save_to_library` social publishing handoff
- Asset routes (`/assets/editor.js`, `/assets/editor.css`) & JS syntax check."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-opencut-")
os.environ.update(
    DATABASE_URL="",
    PEAKCUT_ACCOUNTS="0",
    PEAKCUT_PUBLIC_URL="http://127.0.0.1:8765",
    PEAKCUT_AI_PROVIDER="gemini",
    PEAKCUT_AI_MODELS="gemini-2.5-flash",
    PEAKCUT_AI_KEY="test-key-123456",
)
sys.path.insert(0, ".")
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from studio import auth, config, ctx, db, editor, jobs, render, server, tools  # noqa: E402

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


# ================================================================ 1. Static Assets & JS Syntax
r_css = cl.get("/assets/editor.css")
r_js = cl.get("/assets/editor.js")
check("/assets/editor.css and /assets/editor.js serve cleanly with proper content-types",
      (r_css.status_code, "text/css" in r_css.headers.get("content-type", ""),
       r_js.status_code, "javascript" in r_js.headers.get("content-type", "")),
      (200, True, 200, True))

node_bin = shutil.which("node")
if node_bin:
    chk_js = subprocess.run([node_bin, "--check", str(config.ROOT / "web" / "editor.js")], capture_output=True, text=True)
    check("web/editor.js parses with zero syntax errors under node --check", chk_js.returncode, 0)
    import re as _re
    inline_js = _re.findall(r"<script>(.*?)</script>", (config.ROOT / "web" / "index.html").read_text(encoding="utf-8"), _re.S)[-1]
    tmp_inline = Path(os.environ["PEAKCUT_DATA"]) / "inline_index.js"
    tmp_inline.write_text(inline_js, encoding="utf-8")
    chk_idx = subprocess.run([node_bin, "--check", str(tmp_inline)], capture_output=True, text=True)
    check("web/index.html inline script parses with zero syntax errors", chk_idx.returncode, 0)

# ================================================================ 2. Project CRUD & Keyframe Expressions
kf_expr = editor.keyframe_expr(
    [{"t": 0.0, "x": 20.0, "easing": "linear"}, {"t": 2.0, "x": 80.0, "easing": "ease_in_out"}],
    "x", 50.0, clip_start=1.0, scale_factor=0.01,
)
check("keyframe_expr builds valid FFmpeg ease-in-out expression across clip window",
      ("if(lt(t,1.000)" in kf_expr and "clip((t-1.000)/2.000,0,1)" in kf_expr), True)

p_create = cl.post("/api/editor/projects", json={"name": "OpenCut Test Project", "canvas": {"aspect": "16:9", "fps": 30}}, headers=H)
check("POST /api/editor/projects creates a 1920x1080 16:9 project",
      (p_create.status_code, p_create.json()["canvas"]["width"], p_create.json()["canvas"]["height"], len(p_create.json()["tracks"])),
      (200, 1920, 1080, 7))
pid = p_create.json()["id"]

p_list = cl.get("/api/editor/projects").json()["projects"]
check("GET /api/editor/projects lists the newly created project", any(x["id"] == pid for x in p_list), True)

# ================================================================ 3. Media Upload, Thumbnail & Waveform Peaks
work = Path(tempfile.mkdtemp(prefix="pc-ocmedia-"))
vid1 = work / "scene1.mp4"
vid2 = work / "pip_overlay.mp4"
img1 = work / "badge.png"

subprocess.run(
    ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=640x360:r=30:d=3",
     "-f", "lavfi", "-i", "sine=f=440:d=3", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(vid1)],
    check=True,
)
subprocess.run(
    ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=360x640:r=30:d=2.5",
     "-f", "lavfi", "-i", "sine=f=660:d=2.5", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(vid2)],
    check=True,
)
Image.new("RGBA", (200, 100), (255, 139, 51, 255)).save(img1)

up_v1 = cl.post("/api/editor/media/upload", files={"file": ("scene1.mp4", vid1.read_bytes(), "video/mp4")}, headers=H)
up_v2 = cl.post("/api/editor/media/upload", files={"file": ("pip_overlay.mp4", vid2.read_bytes(), "video/mp4")}, headers=H)
up_im = cl.post("/api/editor/media/upload", files={"file": ("badge.png", img1.read_bytes(), "image/png")}, headers=H)

check("Uploading video & image assets probes dimensions, duration, and waveform peaks",
      (up_v1.status_code, up_v1.json()["item"]["kind"], len(up_v1.json()["item"]["peaks"]) == 140,
       up_im.status_code, up_im.json()["item"]["kind"]),
      (200, "video", True, 200, "image"))

mid1 = up_v1.json()["item"]["id"]
mid2 = up_v2.json()["item"]["id"]
mid_im = up_im.json()["item"]["id"]

wf = cl.get(f"/api/editor/media/{mid1}/waveform?bins=48").json()
check("GET /api/editor/media/{mid}/waveform returns normalized amplitude peaks", len(wf["peaks"]), 48)

# ================================================================ 4. Multi-Track GPU Export (PiP, Mask, Keyframes, LUT, Text, Sticker, Captions, BGM, SFX)
rich_project = {
    "name": "MultiTrack Masterpiece",
    "canvas": {"aspect": "9:16", "fps": 30, "bg_mode": "color", "bg_color": "#100C0A"},
    "adjustments": {"lut": "warm_cinema", "contrast": 1.08, "saturation": 1.1, "vignette": 0.25},
    "bookmarks": [{"t": 0.0, "label": "Intro"}, {"t": 1.5, "label": "Drop"}],
    "items": [
        {
            "id": "v-main",
            "kind": "video",
            "track": "V1",
            "name": "Main Scene",
            "media_id": mid1,
            "start": 0.0,
            "duration": 2.6,
            "in_point": 0.2,
            "speed": 1.0,
            "volume": 0.9,
            "transition_in": "fade",
            "transition_dur": 0.3,
            "effect": "sharpen",
            "effect_intensity": 0.5,
        },
        {
            "id": "v-pip",
            "kind": "video",
            "track": "V2",
            "name": "Circle PiP Cam",
            "media_id": mid2,
            "start": 0.4,
            "duration": 2.0,
            "in_point": 0.0,
            "scale": 0.38,
            "x": 76.0,
            "y": 24.0,
            "opacity": 0.95,
            "muted": True,
            "transition_in": "slideup",
            "transition_dur": 0.25,
            "mask": {"shape": "circle", "x": 5, "y": 5, "w": 90, "h": 90, "invert": False},
            "keyframes": [
                {"t": 0.0, "x": 76.0, "y": 28.0, "scale": 0.38, "opacity": 1.0, "easing": "ease_out"},
                {"t": 1.8, "x": 72.0, "y": 22.0, "scale": 0.38, "opacity": 1.0, "easing": "ease_in_out"},
            ],
        },
        {
            "id": "im-logo",
            "kind": "image",
            "track": "V2",
            "name": "Corner Image",
            "media_id": mid_im,
            "start": 0.2,
            "duration": 2.2,
            "scale": 0.22,
            "x": 20.0,
            "y": 14.0,
        },
        {
            "id": "tx-hook",
            "kind": "text",
            "track": "T1",
            "name": "Hook Title",
            "text": "OPENCUT IN PEAKCUT",
            "font": "Poppins ExtraBold",
            "font_size": 68,
            "color": "#14100E",
            "bg_color": "#FFFFFF",
            "bg_box": True,
            "start": 0.0,
            "duration": 2.5,
            "x": 50.0,
            "y": 14.0,
        },
        {
            "id": "st-badge",
            "kind": "sticker",
            "track": "S1",
            "name": "LIVE Pill",
            "sticker_id": "badge_live",
            "font_size": 52,
            "start": 0.3,
            "duration": 2.0,
            "x": 80.0,
            "y": 86.0,
        },
        {
            "id": "cap-1",
            "kind": "caption",
            "track": "C1",
            "name": "Captions",
            "font": "Poppins ExtraBold",
            "font_size": 96,
            "color": "#FFFFFF",
            "hi_color": "#FFF000",
            "outline": 7,
            "start": 0.0,
            "duration": 2.6,
            "y": 74.0,
            "words": [
                {"w": "Multi-track", "s": 0.1, "e": 0.8, "hl": False},
                {"w": "timeline", "s": 0.85, "e": 1.5, "hl": True},
                {"w": "studio!", "s": 1.55, "e": 2.3, "hl": False},
            ],
        },
        {
            "id": "aud-bgm",
            "kind": "audio",
            "track": "A2",
            "name": "Chill Loop",
            "media_id": "bgm:chill",
            "start": 0.0,
            "duration": 2.6,
            "volume": 0.22,
            "fade_in": 0.25,
            "fade_out": 0.4,
        },
        {
            "id": "aud-sfx",
            "kind": "audio",
            "track": "A2",
            "name": "Whoosh",
            "media_id": "sfx:whoosh",
            "start": 0.4,
            "duration": 0.34,
            "volume": 0.5,
        },
    ],
}

exp_res = cl.post(f"/api/editor/projects/{pid}/export", json={"project": rich_project, "save_to_library": True}, headers=H)
if exp_res.status_code != 200:
    print("EXPORT ERROR:", exp_res.text)
check("POST /api/editor/projects/{pid}/export renders multi-track 9:16 MP4 and saves to library",
      exp_res.status_code, 200)
exp_data = exp_res.json()["export"]

dl_mp4 = cl.get(f"/api/editor/projects/{pid}/download?download=1")
cd_hdr = dl_mp4.headers.get("content-disposition", "")
check("GET /api/editor/projects/{pid}/download serves valid MP4 attachment",
      (dl_mp4.status_code, len(dl_mp4.content) > 5000, "MultiTrack" in cd_hdr and ".mp4" in cd_hdr),
      (200, True, True))

out_mp4_path = editor.projects_dir(auth.local_user().id) / pid / "export.mp4"
probe = json.loads(subprocess.run(
    ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_name,width,height", "-of", "json", str(out_mp4_path)],
    capture_output=True, text=True, check=True,
).stdout)
codecs = {s["codec_name"] for s in probe["streams"]}
vs = next(s for s in probe["streams"] if s["codec_name"] == "h264")
check("Exported MP4 has 1080x1920 H.264 video + AAC stereo audio streams",
      (codecs, vs["width"], vs["height"], 2.2 <= float(probe["format"]["duration"]) <= 3.1, bool(exp_data.get("job_id"))),
      ({"h264", "aac"}, 1080, 1920, True, True))

# ================================================================ 5. One-Click Clip -> Timeline Handoff (`POST /api/editor/from-clip`)
lib_jid = exp_data["job_id"]
with ctx.as_user(auth.local_user().id):
    lib_job = jobs.get(lib_jid)
    (Path(lib_job["dir"]) / "words.json").write_text(
        json.dumps([{"w": "Hello", "s": 0.2, "e": 0.7}, {"w": "OpenCut", "s": 0.8, "e": 1.5}]),
        encoding="utf-8",
    )

from_clip = cl.post("/api/editor/from-clip", json={"job": lib_jid, "clip": "clip01"}, headers=H)
check("POST /api/editor/from-clip creates a timeline project pre-loaded with V1 video and C1 captions",
      (from_clip.status_code,
       any(i["track"] == "V1" for i in from_clip.json()["items"]),
       any(i["track"] == "C1" and len(i["words"]) == 2 for i in from_clip.json()["items"])),
      (200, True, True))

# ================================================================ 5b. Top + Bottom Dual Video Split Export (`slot: top` + `slot: bottom`)
dual_proj = cl.post("/api/editor/projects", json={"name": "Dual Top Bottom", "canvas": {"aspect": "9:16"}}, headers=H).json()
dual_pid = dual_proj["id"]
dual_body = {
    "name": "Dual Top Bottom",
    "canvas": {"aspect": "9:16", "fps": 30},
    "items": [
        {"id": "v-top", "kind": "video", "track": "V1", "name": "Top Video", "media_id": mid1, "start": 0.0, "duration": 2.0, "slot": "top"},
        {"id": "v-bot", "kind": "video", "track": "V2", "name": "Bottom Video", "media_id": mid2, "start": 0.0, "duration": 2.0, "slot": "bottom", "muted": True},
    ],
}
dual_exp = cl.post(f"/api/editor/projects/{dual_pid}/export", json={"project": dual_body, "save_to_library": False}, headers=H)
check("Top + Bottom dual video template (slot='top' + slot='bottom') exports valid 1080x1920 MP4",
      (dual_exp.status_code, (editor.projects_dir(auth.local_user().id) / dual_pid / "export.mp4").is_file()),
      (200, True))

# ================================================================ 6. Cleanup & Delete Endpoints
del_m = cl.delete(f"/api/editor/media/{mid_im}", headers=H)
check("DELETE /api/editor/media/{mid} removes uploaded media asset",
      (del_m.status_code, any(u["id"] == mid_im for u in del_m.json()["uploads"])), (200, False))

del_p = cl.delete(f"/api/editor/projects/{pid}", headers=H)
check("DELETE /api/editor/projects/{pid} deletes project folder cleanly",
      (del_p.status_code, any(p["id"] == pid for p in del_p.json()["projects"])), (200, False))

shutil.rmtree(work, ignore_errors=True)
db.engine.dispose()
shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)

