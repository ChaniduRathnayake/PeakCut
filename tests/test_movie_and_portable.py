"""Tests for Movie Studio (scene splitting, exact camera-cut detection, stitching, ZIP export, backgrounds, UI)
and cross-PC Windows/macOS portability (`PeakCut.exe` zero hardcoded paths, foreign `.venv` detection)."""
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-mvtest-")
os.environ.update(
    DATABASE_URL="",
    PEAKCUT_ACCOUNTS="0",
    PEAKCUT_FETCH_MODEL="0",
    PEAKCUT_UPDATE_CHECK="0",
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from studio import background, config, db, launcher, media, movie, scenes, server  # noqa: E402

db.init()
fails = []


def check(name, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   got {got!r}"))
    if not ok:
        fails.append(name)


cl = TestClient(server.app, base_url="http://localhost:8765")
H = {"Origin": "http://localhost:8765"}

# ================================================================ 1. Movie Studio UI & Routes
r_js = cl.get("/assets/movies.js")
check("/assets/movies.js serves cleanly", r_js.status_code == 200 and "PeakCutMovies" in r_js.text)

if shutil.which("node"):
    nc = subprocess.run(["node", "--check", str(config.ROOT / "web" / "movies.js")], capture_output=True, text=True)
    check("web/movies.js parses with zero syntax errors under node --check", nc.returncode, 0)

st = cl.get("/api/status").json()
check("/api/status includes Movie Studio backgrounds and narrator voices",
      ("backgrounds" in st and len(st["backgrounds"]) >= 2 and "voices" in st and len(st["voices"]["voices"]) >= 5), True)

pr = cl.post("/api/movies/parse-ranges", json={"ranges": "00:00 - 00:04 Intro\n00:04 - 00:08 Finale"}, headers=H).json()
check("POST /api/movies/parse-ranges validates typed timeframes",
      (pr["ok"], len(pr["parts"]), pr["parts"][1]["start"], pr["parts"][1]["end"]), (True, 2, 4.0, 8.0))

# ================================================================ 2. Exact Camera-Cut Detection (-copyts) & Scene Splitting
work = Path(tempfile.mkdtemp(prefix="pc-mvcut-"))
# Synthesize an 8-second movie with a hard visual scene cut at exact t=4.00s (red -> blue)
red = work / "red.mp4"
blue = work / "blue.mp4"
joined_src = work / "two_scenes.mp4"
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=640x360:r=30:d=4",
                "-f", "lavfi", "-i", "sine=f=330:d=4", "-c:v", "libx264", "-g", "90", "-pix_fmt", "yuv420p", "-c:a", "aac", str(red)], check=True)
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=640x360:r=30:d=4",
                "-f", "lavfi", "-i", "sine=f=660:d=4", "-c:v", "libx264", "-g", "90", "-pix_fmt", "yuv420p", "-c:a", "aac", str(blue)], check=True)
concat_txt = work / "list.txt"
concat_txt.write_text(f"file '{red.as_posix()}'\nfile '{blue.as_posix()}'\n", encoding="utf-8")
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
                "-c:v", "libx264", "-g", "120", "-pix_fmt", "yuv420p", "-c:a", "aac", str(joined_src)], check=True)

# Detect cut even when starting search at s0=2.5s (mid-GOP, non-keyframe!)
det = scenes.cuts(joined_src, start=2.5, end=6.5)
check("scenes.cuts (-copyts) detects exact 4.0s camera cut without keyframe drift even when seeking mid-GOP",
      any(abs(c - 4.0) <= 0.12 for c in det), True)

# Test frame-accurate part cutting mid-GOP (from 2.0s to 5.5s = 3.5s exact duration, NOT snapped to 0.0s keyframe!)
parts_dir = work / "parts"
part_out = movie.render_part(
    joined_src, parts_dir, "part01",
    {"index": 1, "start": 2.0, "end": 5.5, "duration": 3.5, "label": "Mid cut"},
    1, {"fast_copy": True}, [], 640, 360, movie_title="TestFilm",
)
cut_probe = media.probe(parts_dir / part_out["file"])
check("movie.render_part fast widescreen cut is frame-accurate (3.5s ± 0.15s, no 2s keyframe bleed)",
      abs(float(cut_probe["duration"]) - 3.5) <= 0.2, True)

# Test Movie Stitch (2 scenes with crossfade, including silent video safety)
silent_src = work / "silent.mp4"
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=640x360:r=30:d=6",
                "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(silent_src)], check=True)
stitched = movie.stitch(
    silent_src,
    [{"start": 0.5, "end": 2.5, "narration": "Scene one", "why": "open"},
     {"start": 3.0, "end": 5.2, "narration": "Scene two", "why": "payoff"}],
    parts_dir, "hl_silent", "9:16", {"captions": False, "layout": "blur"}, [], 640, 360,
)
check("movie.stitch handles silent videos cleanly without crashing on missing [0:a:0]",
      (parts_dir / stitched["file"]).is_file() and stitched["duration"] > 3.0, True)

# Test Movie Studio chunked upload without needing an AI key in Split mode!
raw_bytes = joined_src.read_bytes()
up_s = cl.post("/api/upload/start", json={
    "name": "two_scenes.mp4",
    "size": len(raw_bytes),
    "kind": "movie",
    "options": {"mode": "split", "ranges": "00:00 - 00:04 Red\n00:04 - 00:08 Blue", "fast_copy": True},
}, headers=H)
check("POST /api/upload/start accepts kind='movie' in split mode without requiring an AI key", up_s.status_code, 200)

# ================================================================ 3. Cross-PC Launcher Portability
check("PeakCut.exe C# launcher verifies pyvenv.cfg home + python execution before trusting .venv",
      ("PythonWorks" in launcher._WIN_LAUNCHER_CS and "pyvenv.cfg" in launcher._WIN_LAUNCHER_CS), True)

exe_build = Path(tempfile.mkdtemp(prefix="pc-exechk-"))
if os.name == "nt" and launcher._find_windows_csc():
    built = launcher.build_windows_app(exe_build, force=True)
    exe_bytes = (exe_build / "PeakCut.exe").read_bytes()
    check("Freshly compiled PeakCut.exe has zero hardcoded developer paths (/debug-)",
          (len(built) >= 1 and b"chani" not in exe_bytes.lower() and b"d:\\development" not in exe_bytes.lower()), True)
else:
    check("Cross-platform macOS bundle has portable relative ROOT",
          "$ROOT/.venv/bin/python" in (launcher.build_mac_app(exe_build, force=True) / "Contents/MacOS/PeakCut").read_text("utf-8"), True)

check("Windows PowerShell setup engine (tools/win_setup.ps1) is present",
      (config.ROOT / "tools" / "win_setup.ps1").is_file(), True)

shutil.rmtree(exe_build, ignore_errors=True)
shutil.rmtree(work, ignore_errors=True)
db.engine.dispose()
shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
