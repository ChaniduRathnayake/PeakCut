"""Visual AI moment detection: timestamped contact-sheet keyframes so multimodal models (Gemini, GPT-4o, Claude, VLM)
can *see* silent reactions, facial expressions, vlog reveals and gaming plays alongside the transcript.

Instead of sending dozens of loose frames, up to 9 moments per sheet (3x3, 960x540 JPEG, ~55 KB) are stamped with
their exact `[124s]` video timestamp and sent in one or two compact images per window. If a text-only AI model is in
use, `brain.ask_ai` automatically drops the images and carries on with the transcript.
"""
import io
import subprocess
from pathlib import Path

from .media import NO_WINDOW

TILE_W, TILE_H = 320, 180
COLS, ROWS = 3, 3
PER_SHEET = COLS * ROWS


def _sample_frames(src: Path, start: float, end: float, count: int = 9) -> list[tuple[float, bytes]]:
    """Extract `count` evenly spaced RGB frames from `src` in `[start, end]` with a single fast ffmpeg pass."""
    dur = max(1.0, float(end) - float(start))
    if not src or not Path(src).is_file() or dur < 2.0:
        return []
    count = max(3, min(18, int(count)))
    step = dur / count
    fps_expr = f"{count / dur:.5f}"
    raw_size = TILE_W * TILE_H * 3
    cmd = [
        "ffmpeg", "-v", "error", "-ss", f"{max(0.0, start):.2f}", "-t", f"{dur:.2f}", "-i", str(src),
        "-an", "-vf", f"fps={fps_expr},scale={TILE_W}:{TILE_H}:force_original_aspect_ratio=decrease,"
                      f"pad={TILE_W}:{TILE_H}:(ow-iw)/2:(oh-ih)/2:black",
        "-frames:v", str(count), "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
    ]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=45, creationflags=NO_WINDOW)
    except (subprocess.SubprocessError, OSError):
        return []
    if p.returncode != 0 or len(p.stdout) < raw_size:
        return []
    n_got = min(count, len(p.stdout) // raw_size)
    out = []
    for i in range(n_got):
        t = start + (i + 0.5) * step
        out.append((round(t, 1), p.stdout[i * raw_size:(i + 1) * raw_size]))
    return out


def make_contact_sheets(frames: list[tuple[float, bytes]], shift: float = 0.0) -> list[tuple[bytes, str]]:
    """Pack `(timestamp, rgb_bytes)` tiles into 3x3 JPEG contact sheets with `[Xs]` timestamp badges."""
    if not frames:
        return []
    from PIL import Image, ImageDraw
    sheets = []
    for s0 in range(0, len(frames), PER_SHEET):
        batch = frames[s0:s0 + PER_SHEET]
        rows = max(1, (len(batch) + COLS - 1) // COLS)
        canvas = Image.new("RGB", (COLS * TILE_W, rows * TILE_H), (14, 16, 20))
        draw = ImageDraw.Draw(canvas)
        for idx, (ts, raw) in enumerate(batch):
            tile = Image.frombytes("RGB", (TILE_W, TILE_H), raw)
            gx, gy = (idx % COLS) * TILE_W, (idx // COLS) * TILE_H
            canvas.paste(tile, (gx, gy))
            sec = max(0, int(round(ts - shift)))
            tag = f"[{sec}s]"
            tw = 8 * len(tag) + 10
            draw.rectangle((gx + 6, gy + 6, gx + 6 + tw, gy + 26), fill=(0, 0, 0))
            draw.text((gx + 11, gy + 10), tag, fill=(255, 240, 80))
        buf = io.BytesIO()
        canvas.save(buf, format="JPEG", quality=74, optimize=True)
        sheets.append((buf.getvalue(), "image/jpeg"))
    return sheets


def window_sheets(src: Path | str | None, start: float, end: float, shift: float = 0.0, max_sheets: int = 2) -> list[tuple[bytes, str]]:
    """Build 1–2 timestamped contact sheets covering `[start + shift, end + shift]` of `src`."""
    if not src:
        return []
    p = Path(src)
    if not p.is_file():
        return []
    dur = end - start
    n_frames = PER_SHEET if dur <= 180 else PER_SHEET * max_sheets
    frames = _sample_frames(p, start + shift, end + shift, count=n_frames)
    return make_contact_sheets(frames, shift=shift)


def visual_motion_lines(src: Path | str | None, start: float, end: float, shift: float = 0.0) -> list[dict]:
    """When a video or stretch has little or no speech (montages, silent reactions, scenic vlogs, gameplay),
    measure visual motion between sampled frames and return synthetic timeline markers `[{'s', 'e', 'text', 'loud'}]`
    so `brain.find_clips` can still pick visual highlights."""
    if not src or not Path(src).is_file():
        return []
    import numpy as np
    dur = max(1.0, end - start)
    n = min(36, max(6, int(dur // 4)))
    frames = _sample_frames(Path(src), start + shift, end + shift, count=n)
    if len(frames) < 3:
        return []
    arrs = [np.frombuffer(raw, dtype=np.uint8).astype(np.float32) for _, raw in frames]
    diffs = [0.0] + [float(np.abs(arrs[i] - arrs[i - 1]).mean()) for i in range(1, len(arrs))]
    med = sorted(diffs)[len(diffs) // 2] or 1.0
    lines = []
    step = dur / len(frames)
    for (ts, _), d in zip(frames, diffs):
        rel = max(0.0, round(ts - shift, 1))
        kind = "big visual change / action" if d > max(18.0, med * 1.8) else "visual scene"
        lines.append({"s": rel, "e": round(rel + step, 1), "text": f"({kind})", "loud": d > max(22.0, med * 2.2)})
    return lines


VISION_NOTE = """
Attached contact-sheet image(s) show frames from this part of the video in order, each stamped with `[Xs]` matching
the transcript timestamps. Use BOTH what you see (facial reactions, visual reveals, action/gameplay plays, scenery,
emotion) and what is said/heard to pick the strongest moments.
"""
