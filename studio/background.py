"""Background video library and top/bottom split compositor (`bgsplit`).

Supports:
- Two built-in offline looping motion backgrounds (`neon`, `grid`) synthesized once via FFmpeg `lavfi` so `bgsplit`
  works immediately without internet or uploads.
- Uploading custom gameplay / satisfying loop videos (`.mp4`, `.mov`, `.webm`, `.mkv`, up to 300 MB).
- One-click Pexels portrait loop downloads (`fetch_pexels`) reusing `broll.pexels_key()`.
- FFmpeg filtergraph builder (`split_graph`) placing the movie on top (`top_share`% of frame height) and the muted
  looping background video below, with captions centered on the seam.
"""
import hashlib
import random
import re
from pathlib import Path

import httpx

from . import broll, config, media

ALLOWED_EXT = {".mp4", ".mov", ".webm", ".mkv"}
MAX_BG_MB = 300

BUILTIN_BGS = {
    "neon": ("Neon Horizon Loop", "Built-in smooth dark-orange & cyan wave loop"),
    "grid": ("Cyber Pulse Loop", "Built-in abstract motion pattern loop"),
}


def lib_dir() -> Path:
    d = config.DATA_DIR / "backgrounds"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ensure_builtin(kind: str) -> Path:
    d = lib_dir()
    out = d / f"builtin_{kind}.mp4"
    if out.is_file() and out.stat().st_size > 2000:
        return out
    tmp = out.with_suffix(".tmp.mp4")
    if kind == "neon":
        vf = (
            "gradients=s=540x960:r=30:d=8:c0=#FF7A1A:c1=#1B1035:c2=#00C2FF:speed=0.03,"
            "format=yuv420p"
        )
        fallback = "testsrc2=s=540x960:r=30:d=8,hue=h='t*45':s=1.4,boxblur=18:4,format=yuv420p"
    else:
        vf = "mandelbrot=s=540x960:r=30:maxiter=60, trim=0:8, hue=h='t*30':s=1.5, format=yuv420p"
        fallback = "smptehdbars=s=540x960:r=30:d=8,scroll=v=0.04:h=0.02,boxblur=10:2,format=yuv420p"
    for graph in (vf, fallback):
        try:
            media.run(
                ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", graph,
                 "-t", "8", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                 "-pix_fmt", "yuv420p", str(tmp)],
                timeout=45,
            )
            if tmp.is_file() and tmp.stat().st_size > 2000:
                tmp.replace(out)
                return out
        except Exception:  # noqa: BLE001
            tmp.unlink(missing_ok=True)
    return out


def list_backgrounds() -> list[dict]:
    items = [{"id": k, "name": v[0], "note": v[1], "builtin": True} for k, v in BUILTIN_BGS.items()]
    for f in sorted(lib_dir().iterdir()):
        if not f.is_file() or f.suffix.lower() not in ALLOWED_EXT or f.name.startswith("builtin_"):
            continue
        is_pexels = f.name.startswith("pexels_")
        label = re.sub(r"^pexels_", "", f.stem).replace("_", " ").strip().title() or f.stem
        items.append({
            "id": f.name,
            "name": label[:48],
            "note": "Pexels loop" if is_pexels else "Uploaded video",
            "builtin": False,
        })
    return items


def resolve_background(bg_id: str | None) -> Path | None:
    bid = (bg_id or "").strip()
    if not bid or bid == "none":
        return None
    if bid in BUILTIN_BGS:
        p = _ensure_builtin(bid)
        return p if p.is_file() else None
    clean = re.sub(r"[^\w.\-]", "", bid)
    cand = lib_dir() / clean
    if cand.is_file() and cand.suffix.lower() in ALLOWED_EXT:
        return cand
    return None


def save_upload(filename: str, data: bytes) -> dict:
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXT:
        raise ValueError("Upload a video file (.mp4, .mov, .webm or .mkv).")
    if len(data) < 1000 or len(data) > MAX_BG_MB * 1024 * 1024:
        raise ValueError(f"Background videos must be under {MAX_BG_MB} MB.")
    stem = re.sub(r"[^\w\-]+", "_", Path(filename).stem).strip("_")[:40] or "background"
    dest = lib_dir() / f"{stem}{ext}"
    tmp = dest.with_suffix(ext + ".tmp")
    tmp.write_bytes(data)
    try:
        raw = media.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height:format=duration", "-of", "json", str(tmp)],
            timeout=30,
        )
        if '"width"' not in raw:
            raise ValueError("This file has no readable video stream.")
    except Exception as e:
        tmp.unlink(missing_ok=True)
        raise ValueError("Could not read that video file. Try an H.264 MP4 or MOV.") from e
    tmp.replace(dest)
    return {"id": dest.name, "name": stem.replace("_", " "), "backgrounds": list_backgrounds()}


def delete_background(bg_id: str) -> list[dict]:
    clean = re.sub(r"[^\w.\-]", "", str(bg_id or ""))
    if not clean or clean in BUILTIN_BGS or clean.startswith("builtin_"):
        raise ValueError("Built-in backgrounds cannot be deleted.")
    (lib_dir() / clean).unlink(missing_ok=True)
    return list_backgrounds()


def fetch_pexels(query: str = "satisfying", n: int = 4) -> list[dict]:
    """Download up to `n` portrait/looping background clips from Pexels into `data/backgrounds/`."""
    key = broll.pexels_key()
    if not key:
        raise ValueError("Add your free Pexels API key in Settings first.")
    q = re.sub(r"[^\w\s\-]", " ", str(query or "satisfying")).strip()[:50] or "satisfying"
    slug = re.sub(r"\W+", "_", q.lower()).strip("_")[:20] or "loop"
    r = httpx.get(
        "https://api.pexels.com/videos/search",
        params={"query": q, "orientation": "portrait", "size": "medium", "per_page": max(1, min(10, int(n) * 2))},
        headers={"Authorization": key},
        timeout=20,
    )
    if r.status_code in (401, 403):
        raise ValueError("Pexels rejected that API key. Check your key in Settings.")
    if r.status_code != 200:
        raise ValueError(f"Pexels returned HTTP {r.status_code}.")
    videos = (r.json() or {}).get("videos") or []
    saved = 0
    for v in videos:
        if saved >= n:
            break
        vid = str(v.get("id") or hashlib.sha1(str(v).encode()).hexdigest()[:8])
        dest = lib_dir() / f"pexels_{slug}_{vid}.mp4"
        if dest.is_file() and dest.stat().st_size > 10_000:
            saved += 1
            continue
        files = [f for f in (v.get("video_files") or []) if str(f.get("file_type", "")).endswith("mp4") and f.get("link")]
        portrait = [f for f in files if int(f.get("height") or 0) >= int(f.get("width") or 0)]
        pool = portrait or files
        if not pool:
            continue
        picked = min(pool, key=lambda f: abs(int(f.get("width") or 720) - 720))
        dl = httpx.get(picked["link"], follow_redirects=True, timeout=60)
        if dl.status_code == 200 and len(dl.content) > 10_000:
            tmp = dest.with_suffix(".tmp")
            tmp.write_bytes(dl.content)
            tmp.replace(dest)
            saved += 1
    return list_backgrounds()


def clamp_ratio(top_share) -> int:
    try:
        return max(45, min(75, int(round(float(top_share)))))
    except (TypeError, ValueError):
        return 58


def seam_y(fh: int, top_share: int = 58) -> int:
    share = clamp_ratio(top_share)
    return max(2, (int(round(fh * share / 100.0)) // 2) * 2)


def random_offset(bg_path: Path, seed_val: float = 0.0) -> float:
    """Pick a deterministic or pseudo-random start offset inside a long background video so parts vary naturally."""
    try:
        raw = media.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nk=1:nw=1", str(bg_path)],
            timeout=10,
        ).strip()
        dur = float(raw)
    except Exception:  # noqa: BLE001
        return 0.0
    if dur <= 6.0:
        return 0.0
    rng = random.Random(int(seed_val * 100) if seed_val else None)
    return round(rng.uniform(0.0, max(0.0, dur - 5.0)), 2)


def split_graph(fw: int, fh: int, top_share: int, bg_input_idx: int, fps: int, crop: str = "",
                main_label: str = "0:v") -> str:
    """FFmpeg filtergraph stacking `[main_label]` on top (`top_share`%) and `[bg_input_idx:v]` on bottom -> `[v0];`."""
    top_h = seam_y(fh, top_share)
    bot_h = max(2, fh - top_h)
    return (
        f"[{main_label}]{crop}fps={fps},format=yuv420p,"
        f"scale={fw}:{top_h}:force_original_aspect_ratio=increase,crop={fw}:{top_h},setsar=1[vtop];"
        f"[{bg_input_idx}:v]fps={fps},format=yuv420p,"
        f"scale={fw}:{bot_h}:force_original_aspect_ratio=increase,crop={fw}:{bot_h},setsar=1[vbot];"
        f"[vtop][vbot]vstack=inputs=2,setsar=1[v0];"
    )
