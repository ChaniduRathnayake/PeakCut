"""Hardware acceleration: encoder chain on Mac and Windows, fallback to x264 when a GPU encoder fails,
GPU speech auto-detection and fallback to CPU when CUDA cannot start, and real clip rendering."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-hw-")
os.environ["DATABASE_URL"] = ""
sys.path.insert(0, ".")
from studio import render, tools, transcribe  # noqa: E402

fails = []


def check(name, got, want=True):
    ok = want(got) if callable(got) is False and callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   got {got!r}"))
    ok or fails.append(name)


# ---- video encoder chain per platform
render._enc_bad.clear()
os.environ.pop("PEAKCUT_ENCODER", None)
check("macOS tries VideoToolbox before x264", render.encoder_chain("darwin"), ["videotoolbox", "x264"])
check("Windows tries NVENC, AMF, QSV then x264", render.encoder_chain("win32"), ["nvenc", "amf", "qsv", "x264"])
check("Linux tries NVENC, AMF, QSV then x264", render.encoder_chain("linux"), ["nvenc", "amf", "qsv", "x264"])

with patch.dict(os.environ, {"PEAKCUT_ENCODER": "nvenc"}):
    check("PEAKCUT_ENCODER forces that chip with x264 as safety net", render.encoder_chain("darwin"), ["nvenc", "x264"])
with patch.dict(os.environ, {"PEAKCUT_ENCODER": "x264"}):
    check("PEAKCUT_ENCODER=x264 uses only the processor", render.encoder_chain("win32"), ["x264"])

# ---- fallback when a GPU encoder fails and x264 succeeds
tried = []


class FakeProc:
    def __init__(self, code, err=""):
        self.returncode, self.stderr = code, err


def fake_ffmpeg(cmd, **_k):
    enc = cmd[cmd.index("-c:v") + 1]
    tried.append(enc)
    return FakeProc(0) if enc == "libx264" else FakeProc(1, f"{enc} not available")


render._enc_bad.clear()
render._enc_used["name"] = ""
with patch.object(render.sys, "platform", "win32"), \
        patch.object(render.subprocess, "run", side_effect=fake_ffmpeg):
    chosen = render.encode(["ffmpeg", "-i", "in.mp4"], ["-movflags", "+faststart"], "out.mp4")
    check("when GPU encoders fail, x264 finishes the clip", chosen, "x264")
    check("all three GPU encoders were tried once, then x264", tried, ["h264_nvenc", "h264_amf", "h264_qsv", "libx264"])
    check("failed GPU encoders are remembered so the next clip skips straight to x264",
          render.encoder_chain("win32"), ["x264"])
    check("encoder_status reports the encoder that worked", render.encoder_status()["name"], "x264")

render._enc_bad.clear()
render._enc_used["name"] = ""

# ---- GPU speech auto-detection and safe fallback to CPU
with patch.object(transcribe, "_has_nvidia_gpu", return_value=True), \
        patch.object(transcribe, "_sherpa_has_cuda", return_value=True):
    check("auto picks cuda when NVIDIA GPU and CUDA sherpa-onnx are both present", transcribe._pick_provider("auto"), "cuda")
with patch.object(transcribe, "_has_nvidia_gpu", return_value=True), \
        patch.object(transcribe, "_sherpa_has_cuda", return_value=False):
    check("auto stays on cpu when only CPU sherpa-onnx is installed", transcribe._pick_provider("auto"), "cpu")
    st = transcribe.device_status()
    check("device_status notices an NVIDIA card without the CUDA speech wheel", (st["gpu_found"], st["cuda_lib"]), (True, False))
with patch.object(transcribe, "_has_nvidia_gpu", return_value=False), \
        patch.object(transcribe, "_sherpa_has_cuda", return_value=True):
    check("auto stays on cpu without an NVIDIA card", transcribe._pick_provider("auto"), "cpu")

# Simulate CUDA failing at recognizer creation -> automatic fallback to CPU
seen_providers = []


class FakeSherpa:
    class OfflineRecognizer:
        @staticmethod
        def from_transducer(**kw):
            seen_providers.append(kw["provider"])
            if kw["provider"] == "cuda":
                raise RuntimeError("CUDA driver version is insufficient")
            return {"ok": kw["provider"]}


fake_dir = Path(tempfile.mkdtemp(prefix="pc-mdl-"))
for f in ("tokens.txt", "encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx"):
    (fake_dir / f).write_bytes(b"x")
old_prov, old_batch = transcribe.PROVIDER, transcribe.BATCH
transcribe.PROVIDER, transcribe.BATCH = "cuda", 8
with patch.object(transcribe, "_sherpa", return_value=FakeSherpa), \
        patch.object(transcribe.fetch_model, "ensure", return_value=None), \
        patch.object(transcribe.fetch_model, "folder", return_value=fake_dir):
    rec = transcribe._new("en")
    check("if CUDA fails at load time, _new falls back to CPU instead of crashing",
          (seen_providers, rec, transcribe.PROVIDER, transcribe.BATCH), (["cuda", "cpu"], {"ok": "cpu"}, "cpu", 1))
transcribe.PROVIDER, transcribe.BATCH = old_prov, old_batch
shutil.rmtree(fake_dir, ignore_errors=True)

# ---- real render check (uses VideoToolbox on macOS, or best encoder available)
tools.setup()
work = Path(tempfile.mkdtemp(prefix="pc-realenc-"))
src = work / "in.mp4"
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=1280x720:r=30:d=2",
                "-f", "lavfi", "-i", "sine=f=440:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src)],
               check=True)
words = [{"w": "hello", "s": 0.2, "e": 0.6}, {"w": "world", "s": 0.7, "e": 1.2}]
out = render.render_clip(src, work / "out", "hw01", {"start": 0.0, "end": 1.8, "hook": "Test clip", "style": "bounce", "layout": "blur"},
                         words, 1280, 720)
probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,width,height",
                        "-of", "csv=p=0", str(work / "out" / out["file"])], capture_output=True, text=True, check=True).stdout.strip()
check("real clip renders to 1080x1920 H.264 with captions", probe, "h264,1080,1920")
if sys.platform == "darwin":
    check("macOS rendered using Apple VideoToolbox hardware encoder", render.encoder_status()["name"], "videotoolbox")
shutil.rmtree(work, ignore_errors=True)
shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)

print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
