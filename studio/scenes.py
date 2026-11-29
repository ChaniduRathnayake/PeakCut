"""Camera-cut (scene change) detection and boundary snapping via FFmpeg `select=gt(scene,T),showinfo`.

Prevents clips and stitched movie highlights from starting or ending with an awkward 1-3 frame flash of an adjacent
camera angle. Runs on a downscaled 320px stream so scanning a multi-minute stretch takes seconds, and caches detected
cuts in `<cache_dir>/cuts.json` when given.
"""
import bisect
import json
import re
import subprocess
from pathlib import Path

from .media import NO_WINDOW

_PTS_TIME_RE = re.compile(r"pts_time:\s*([0-9]+(?:\.[0-9]+)?)")
FRAME_PAD = 0.07   # ~2 frames at 30 fps before a cut so the outgoing shot finishes cleanly


def cuts(src: Path, start: float = 0.0, end: float | None = None, threshold: float = 0.32,
         cache_dir: Path | None = None) -> list[float]:
    """Detect hard camera cuts in `src` between `start` and `end` seconds. Returns sorted timestamps in `src` seconds."""
    p = Path(src)
    if not p.is_file():
        return []
    s0 = max(0.0, float(start or 0.0))
    cache_file = (Path(cache_dir) / "cuts.json") if cache_dir else None
    key = f"{round(s0, 1)}:{round(end, 1) if end is not None else 'all'}:{threshold:.2f}"
    if cache_file and cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and key in cached:
                return [float(x) for x in cached[key]]
        except (OSError, ValueError):
            pass

    cmd = ["ffmpeg", "-hide_banner", "-nostats"]
    if s0 > 0:
        cmd += ["-ss", f"{s0:.3f}"]
    if end is not None and end > s0:
        cmd += ["-to", f"{end:.3f}"]
    # -copyts preserves exact absolute source PTS even when -ss jumps to an earlier keyframe
    vf = f"scale=320:-2,select='gt(scene\\,{threshold:.2f})',showinfo"
    cmd += ["-copyts", "-i", str(p), "-an", "-sn", "-vf", vf, "-f", "null", "-"]
    try:
        res = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=NO_WINDOW, timeout=600,
        )
        stderr = res.stderr or ""
    except Exception:  # noqa: BLE001
        return []

    hi_lim = float(end) + 0.05 if end is not None else float("inf")
    found = sorted({
        round(float(m.group(1)), 3)
        for m in _PTS_TIME_RE.finditer(stderr)
        if s0 - 0.05 <= float(m.group(1)) <= hi_lim
    })
    # Deduplicate cuts closer than 0.25s (flash frames / fast dissolves)
    deduped: list[float] = []
    for t in found:
        if not deduped or t - deduped[-1] >= 0.25:
            deduped.append(t)

    if cache_file:
        try:
            prev = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.is_file() else {}
            if not isinstance(prev, dict):
                prev = {}
            prev[key] = deduped
            cache_file.write_text(json.dumps(prev), encoding="utf-8")
        except OSError:
            pass
    return deduped


def snap(t: float, cut_times: list[float], window: float = 0.65, side: str = "end") -> float:
    """Snap timestamp `t` to the nearest camera cut within `±window` seconds.
    - `side='start'`: lands ~0.04s after the cut so the incoming shot is clean.
    - `side='end'`: lands `FRAME_PAD` (~2 frames) before the cut so the next shot never flashes at the end."""
    if not cut_times or window <= 0:
        return round(float(t), 2)
    idx = bisect.bisect_left(cut_times, t)
    candidates = []
    if idx < len(cut_times):
        candidates.append(cut_times[idx])
    if idx > 0:
        candidates.append(cut_times[idx - 1])
    near = [c for c in candidates if abs(c - t) <= window]
    if not near:
        return round(float(t), 2)
    best = min(near, key=lambda c: abs(c - t))
    if side == "start":
        return round(max(0.0, best + 0.04), 2)
    return round(max(0.0, best - FRAME_PAD), 2)


def snap_range(start: float, end: float, cut_times: list[float], duration: float | None = None,
               min_len: float = 2.5, window: float = 0.65) -> tuple[float, float]:
    """Snap both `(start, end)` to nearby camera cuts while preserving at least `min_len` duration."""
    ns = snap(start, cut_times, window=window, side="start")
    ne = snap(end, cut_times, window=window, side="end")
    if duration is not None:
        ne = min(float(duration), ne)
    if ne - ns < min_len:
        return round(float(start), 2), round(float(end), 2)
    return ns, ne
