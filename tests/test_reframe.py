"""Follow-the-speaker layout (`track`): picking the main face, dead-zone + easing smoothing, camera-cut jumps,
fallback to `blur` when nobody is on screen, expression bounds, and real ffmpeg rendering."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-reframe-")
os.environ["DATABASE_URL"] = ""
sys.path.insert(0, ".")
from studio import reframe, render, templates, tools  # noqa: E402

fails = []


def check(name, got, want=True, extra=""):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   got {got!r} {extra}"))
    ok or fails.append(name)


def face(cx, w=50):
    return (float(cx), 120.0, float(w), float(w) * 1.3)


# ---- templates & layouts know about `track`
check("track is a valid layout in render and templates",
      "track" in render.LAYOUTS and "track" in templates.LAYOUTS and templates.clean_look({"layout": "track"})["layout"] == "track")
check("track clears any manual cam overlay just like podcast",
      templates.clean_look({"layout": "track", "cam": {"x": 0, "y": 0, "w": 50, "h": 50}})["cam"], None)

# ---- picking & smoothing
check("pick chooses the biggest face at the start", reframe.pick([face(100, 30), face(320, 60)], None, 480), 320.0)
check("pick stays with the followed speaker instead of flicking to a slightly bigger neighbour",
      reframe.pick([face(110, 52), face(350, 60)], 105.0, 480), 110.0)
check("tiny background faces are ignored", reframe.pick([face(200, 8)], None, 480), None)

# Small jitter inside the dead zone does not move the camera at all
still = reframe.smooth([240.0, 243.0, 238.0, 242.0, 240.0], win=150.0)
check("small head movement inside the dead zone keeps the window completely still", len(set(still)), 1)

# Walking across the frame eases smoothly toward the new place
walk = reframe.smooth([120.0] * 3 + [360.0] * 25, win=150.0)
check("walking across the frame glides smoothly toward the speaker",
      walk[0] == 120.0 and walk[4] > 120.0 and walk[-1] > 320.0 and all(a <= b for a, b in zip(walk, walk[1:])))

# ---- build across a camera cut: glide inside a shot, instant jump on a cut, always inside 0..src_w-cw
diffs = [0.0] * 180
diffs[90] = 45.0     # camera cut at frame 90 (3.0s at 30fps)
looks = [(n, [face(110 if n < 90 else 380, 55)]) for n in range(0, 180, reframe.EVERY)]
p = reframe.build(diffs, looks, 1920, 1080, 480, 30)
cw = reframe.window_width(1920, 1080)
check("9:16 window on 1920x1080 is 608x1080", cw, 608)
check("plan stays inside the frame at every key",
      p is not None and all(0 <= x <= 1920 - cw and x % 2 == 0 for _, x in p["keys"]), True, p and p["keys"])
before_cut = [x for t, x in p["keys"] if 2.8 <= t < 3.0][-1]
at_cut = [x for t, x in p["keys"] if abs(t - 3.0) < 0.01][0]
check("camera cut jumps straight to the new speaker instead of panning across empty space",
      before_cut < 250 and at_cut > 1100, True, (before_cut, at_cut))

# Nobody seen -> returns None so render_clip falls back to blur
empty_looks = [(n, []) for n in range(0, 90, reframe.EVERY)]
check("no faces seen returns None so the clip falls back to blurred fill",
      reframe.build([0.0] * 90, empty_looks, 1920, 1080, 480, 30), None)

# ---- real ffmpeg execution of reframe.graph and render_clip fallback
tools.setup()
work = Path(tempfile.mkdtemp(prefix="pc-rfvid-"))
src = work / "in.mp4"
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=1920x1080:r=30:d=4",
                "-f", "lavfi", "-i", "sine=f=440:d=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src)],
               check=True)
# 1) Moving crop graph runs cleanly through ffmpeg and produces 1080x1920
fg = reframe.graph(p)
tracked = work / "tracked.mp4"
subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-t", "2", "-filter_complex", fg[:-1], "-map", "[v0]",
                "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(tracked)], check=True)
dims = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                       "-of", "csv=p=0", str(tracked)], capture_output=True, text=True, check=True).stdout.strip()
check("ffmpeg renders the moving x_expr crop graph to 1080x1920", dims, "1080,1920")

# 2) Face-free video with layout='track' falls back cleanly to 'blur'
got = render.render_clip(src, work / "out", "tr01", {"start": 0.0, "end": 2.0, "hook": "No face", "layout": "track"},
                         [{"w": "test", "s": 0.2, "e": 0.8}], 1920, 1080)
check("render_clip with layout=track falls back to blur when no face is in the video", got["layout"], "blur")

shutil.rmtree(work, ignore_errors=True)
shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)

print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
