"""OpenCut Multi-Track Timeline Editor engine for PeakCut.

Provides:
1. Per-user project CRUD (`users/<uid>/projects/<pid>/project.json`) with undo-friendly schema validation.
2. One-click `create_from_clip(jid, cid)`: opens any PeakCut clip or Movie Studio part in the multi-track timeline
   with its video track (`V1`), audio track (`A1`), animated caption words track (`C1`), and hook text overlay (`T1`).
3. Editor Media Library (`users/<uid>/editor_media/`): upload video, audio, or image assets, probe duration/dimensions,
   extract 200-bin normalized audio waveform peaks (`waveform_peaks`), and generate 1-click local speech-to-text
   captions (`auto_captions`) using PeakCut's Parakeet / Whisper ASR.
4. Multi-Track GPU FFmpeg Compositor (`export_project`):
   - Canvas aspect ratios (`9:16`, `16:9`, `1:1`, `4:5`), FPS (`24`, `30`, `60`), background color or blurred backdrop.
   - Multi-track Video / Image / PiP (`V1`, `V2`…) with trim, position/scale/rotation/opacity, keyframe animation
     curves (`linear`, `ease_in`, `ease_out`, `ease_in_out` FFmpeg expressions), playback speed (`0.25x–4.0x`),
     horizontal/vertical flip, crop & shape masks (`rect`, `circle`, `invert`), 10 `xfade` transitions (`fade`,
     `dissolve`, `wipeleft`, `wiperight`, `slideup`, `slidedown`, `circleopen`, `pixelize`, `fadeblack`, `fadewhite`),
     Adjustment color grading (`brightness`, `contrast`, `saturation`, `gamma`, `temperature` + LUT presets), and
     visual Effects (`blur`, `vignette`, `grain`, `sharpen`, `glow`, `rgb_shift`, `sepia`, `grayscale`).
   - Text (`T1`…), Stickers/Shapes (`S1`…), Word-by-word Captions (`C1`…), and Multi-track Audio (`A1`, `A2`… with
     audio separation, volume `0–200%`, fade in/out, speed-synced `atempo`, and mute).
   - Hardware GPU encoding via `render.encode` (VideoToolbox / NVENC / AMF / QSV / x264) plus optional save-to-Library
     so exported timeline videos can be scheduled and auto-posted to YouTube, TikTok, Instagram, Facebook, and X.
"""
import copy
import json
import math
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import audio_fx, background, config, ctx, fetch_model, jobs, media, render, templates, transcribe, whisper_asr

_lock = threading.RLock()

CANVAS_SIZES = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
}
ALLOWED_FPS = (24, 30, 60)
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
ALL_MEDIA_EXT = VIDEO_EXT | AUDIO_EXT | IMAGE_EXT

TRANSITIONS = (
    "none", "fade", "dissolve", "wipeleft", "wiperight",
    "slideup", "slidedown", "circleopen", "pixelize", "fadeblack", "fadewhite",
)
EFFECTS = ("none", "blur", "vignette", "grain", "sharpen", "glow", "rgb_shift", "sepia", "grayscale")
LUT_PRESETS = {
    "none": {},
    "warm_cinema": {"brightness": 0.02, "contrast": 1.10, "saturation": 1.14, "gamma": 0.96, "temperature": 18},
    "cool_teal": {"brightness": 0.0, "contrast": 1.12, "saturation": 1.06, "gamma": 0.98, "temperature": -22},
    "vintage_film": {"brightness": 0.03, "contrast": 0.94, "saturation": 0.82, "gamma": 1.06, "temperature": 14},
    "high_punch": {"brightness": 0.01, "contrast": 1.22, "saturation": 1.25, "gamma": 0.94, "temperature": 4},
    "noir_bw": {"brightness": -0.02, "contrast": 1.28, "saturation": 0.0, "gamma": 0.92, "temperature": 0},
}
EASINGS = ("linear", "ease_in", "ease_out", "ease_in_out")
MASK_SHAPES = ("none", "rect", "circle")

STICKER_CATALOG = [
    {"id": "fire", "label": "Fire", "glyph": "🔥", "kind": "emoji", "color": "#FF6B1A"},
    {"id": "100", "label": "100%", "glyph": "💯", "kind": "emoji", "color": "#EF4444"},
    {"id": "mindblown", "label": "Mind Blown", "glyph": "🤯", "kind": "emoji", "color": "#F59E0B"},
    {"id": "laugh", "label": "Laughing", "glyph": "😂", "kind": "emoji", "color": "#FBBF24"},
    {"id": "rocket", "label": "Rocket", "glyph": "🚀", "kind": "emoji", "color": "#3B82F6"},
    {"id": "star", "label": "Star", "glyph": "⭐", "kind": "emoji", "color": "#EAB308"},
    {"id": "heart", "label": "Heart", "glyph": "❤️", "kind": "emoji", "color": "#EC4899"},
    {"id": "check", "label": "Verified", "glyph": "✅", "kind": "emoji", "color": "#10B981"},
    {"id": "badge_new", "label": "NEW Badge", "glyph": "NEW", "kind": "badge", "color": "#FF8B33"},
    {"id": "badge_live", "label": "LIVE Badge", "glyph": "● LIVE", "kind": "badge", "color": "#E5323F"},
    {"id": "badge_sub", "label": "SUBSCRIBE", "glyph": "SUBSCRIBE", "kind": "badge", "color": "#EF4444"},
    {"id": "arrow_r", "label": "Arrow Right", "glyph": "➜", "kind": "shape", "color": "#FF8B33"},
]

DEFAULT_TRACKS = [
    {"id": "V1", "name": "Video 1", "type": "video", "muted": False, "hidden": False, "locked": False},
    {"id": "V2", "name": "Overlay / PiP", "type": "video", "muted": False, "hidden": False, "locked": False},
    {"id": "T1", "name": "Text & Titles", "type": "text", "muted": False, "hidden": False, "locked": False},
    {"id": "S1", "name": "Stickers & Badges", "type": "sticker", "muted": False, "hidden": False, "locked": False},
    {"id": "C1", "name": "Captions", "type": "caption", "muted": False, "hidden": False, "locked": False},
    {"id": "A1", "name": "Main Audio", "type": "audio", "muted": False, "hidden": False, "locked": False},
    {"id": "A2", "name": "Music & SFX", "type": "audio", "muted": False, "hidden": False, "locked": False},
]


def _user_root(uid: str | None = None) -> Path:
    u = uid or ctx.uid()
    d = config.user_dir(u)
    d.mkdir(parents=True, exist_ok=True)
    return d


def projects_dir(uid: str | None = None) -> Path:
    d = _user_root(uid) / "projects"
    d.mkdir(parents=True, exist_ok=True)
    return d


def media_dir(uid: str | None = None) -> Path:
    d = _user_root(uid) / "editor_media"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _pid_ok(pid: str) -> str:
    if not re.fullmatch(r"p-[0-9a-f]{8,16}", str(pid or "")):
        raise KeyError("No such project.")
    return pid


def _num(v, lo: float, hi: float, default: float) -> float:
    try:
        val = float(v)
        if not math.isfinite(val):
            return default
        return max(lo, min(hi, val))
    except (TypeError, ValueError):
        return default


def _hex_color(v, default: str = "#000000") -> str:
    s = str(v or "").strip()
    if re.fullmatch(r"#[0-9A-Fa-f]{6}", s):
        return s.upper()
    if re.fullmatch(r"[0-9A-Fa-f]{6}", s):
        return "#" + s.upper()
    return default


def _clean_keyframes(raw) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out = []
    for k in raw[:40]:
        if not isinstance(k, dict):
            continue
        item = {
            "t": round(_num(k.get("t"), 0.0, 7200.0, 0.0), 3),
            "x": round(_num(k.get("x"), -100.0, 200.0, 50.0), 2),
            "y": round(_num(k.get("y"), -100.0, 200.0, 50.0), 2),
            "scale": round(_num(k.get("scale"), 0.05, 5.0, 1.0), 3),
            "rotation": round(_num(k.get("rotation"), -360.0, 360.0, 0.0), 1),
            "opacity": round(_num(k.get("opacity"), 0.0, 1.0, 1.0), 3),
            "easing": k.get("easing") if k.get("easing") in EASINGS else "linear",
        }
        out.append(item)
    out.sort(key=lambda x: x["t"])
    return out


def _clean_mask(raw) -> dict:
    m = raw if isinstance(raw, dict) else {}
    shape = m.get("shape") if m.get("shape") in MASK_SHAPES else "none"
    return {
        "shape": shape,
        "x": round(_num(m.get("x"), 0.0, 95.0, 0.0), 1),
        "y": round(_num(m.get("y"), 0.0, 95.0, 0.0), 1),
        "w": round(_num(m.get("w"), 5.0, 100.0, 100.0), 1),
        "h": round(_num(m.get("h"), 5.0, 100.0, 100.0), 1),
        "radius": round(_num(m.get("radius"), 0.0, 50.0, 0.0), 1),
        "feather": round(_num(m.get("feather"), 0.0, 40.0, 0.0), 1),
        "invert": bool(m.get("invert", False)),
    }


def _clean_adjustments(raw) -> dict:
    a = raw if isinstance(raw, dict) else {}
    lut = str(a.get("lut") or "none")
    if lut not in LUT_PRESETS:
        lut = "none"
    return {
        "lut": lut,
        "brightness": round(_num(a.get("brightness"), -0.5, 0.5, 0.0), 3),
        "contrast": round(_num(a.get("contrast"), 0.2, 2.5, 1.0), 3),
        "saturation": round(_num(a.get("saturation"), 0.0, 3.0, 1.0), 3),
        "gamma": round(_num(a.get("gamma"), 0.4, 2.5, 1.0), 3),
        "temperature": round(_num(a.get("temperature"), -50.0, 50.0, 0.0), 1),
        "vignette": round(_num(a.get("vignette"), 0.0, 1.0, 0.0), 2),
        "sharpen": round(_num(a.get("sharpen"), 0.0, 2.0, 0.0), 2),
        "blur": round(_num(a.get("blur"), 0.0, 30.0, 0.0), 1),
        "grain": round(_num(a.get("grain"), 0.0, 40.0, 0.0), 1),
    }


def _clean_item(raw: dict, idx: int = 0) -> dict | None:
    if not isinstance(raw, dict):
        return None
    iid = re.sub(r"[^\w\-]", "", str(raw.get("id") or ""))[:32] or f"it-{secrets.token_hex(4)}"
    kind = str(raw.get("kind") or "video")
    if kind not in ("video", "audio", "image", "text", "sticker", "caption", "effect", "adjustment"):
        kind = "video"
    track_id = re.sub(r"[^\w\-]", "", str(raw.get("track") or "V1"))[:16] or "V1"
    start = round(_num(raw.get("start"), 0.0, 7200.0, 0.0), 3)
    duration = round(_num(raw.get("duration"), 0.1, 7200.0, 3.0), 3)
    in_pt = round(_num(raw.get("in_point"), 0.0, 72000.0, 0.0), 3)
    speed = round(_num(raw.get("speed"), 0.25, 4.0, 1.0), 2)
    out = {
        "id": iid,
        "kind": kind,
        "track": track_id,
        "name": re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw.get("name") or kind.title())).strip()[:80] or f"Clip {idx + 1}",
        "media_id": re.sub(r"[^\w.\-:]", "", str(raw.get("media_id") or ""))[:120],
        "src_url": str(raw.get("src_url") or "")[:300],
        "start": start,
        "duration": duration,
        "in_point": in_pt,
        "speed": speed,
        "volume": round(_num(raw.get("volume"), 0.0, 2.0, 1.0), 2),
        "muted": bool(raw.get("muted", False)),
        "fade_in": round(_num(raw.get("fade_in"), 0.0, 10.0, 0.0), 2),
        "fade_out": round(_num(raw.get("fade_out"), 0.0, 10.0, 0.0), 2),
        "x": round(_num(raw.get("x"), -100.0, 200.0, 50.0), 2),
        "y": round(_num(raw.get("y"), -100.0, 200.0, 50.0), 2),
        "scale": round(_num(raw.get("scale"), 0.05, 5.0, 1.0), 3),
        "slot": raw.get("slot") if raw.get("slot") in ("full", "top", "bottom") else "full",
        "rotation": round(_num(raw.get("rotation"), -360.0, 360.0, 0.0), 1),
        "opacity": round(_num(raw.get("opacity"), 0.0, 1.0, 1.0), 3),
        "flip_h": bool(raw.get("flip_h", False)),
        "flip_v": bool(raw.get("flip_v", False)),
        "transition_in": raw.get("transition_in") if raw.get("transition_in") in TRANSITIONS else "none",
        "transition_dur": round(_num(raw.get("transition_dur"), 0.1, 2.0, 0.35), 2),
        "effect": raw.get("effect") if raw.get("effect") in EFFECTS else "none",
        "effect_intensity": round(_num(raw.get("effect_intensity"), 0.0, 1.0, 0.5), 2),
        "adjustments": _clean_adjustments(raw.get("adjustments")),
        "mask": _clean_mask(raw.get("mask")),
        "keyframes": _clean_keyframes(raw.get("keyframes")),
        # Text / Caption / Sticker fields
        "text": re.sub(r"[\x00-\x08\x0b-\x1f\x7f]+", " ", str(raw.get("text") or "")).strip()[:500],
        "font": raw.get("font") if raw.get("font") in templates.FONTS else "Poppins ExtraBold",
        "font_size": int(_num(raw.get("font_size"), 18, 220, 72)),
        "color": _hex_color(raw.get("color"), "#FFFFFF"),
        "hi_color": _hex_color(raw.get("hi_color"), "#FFF000"),
        "bg_color": _hex_color(raw.get("bg_color"), "#14100E"),
        "bg_box": bool(raw.get("bg_box", kind == "text")),
        "outline": int(_num(raw.get("outline"), 0, 16, 6)),
        "align": raw.get("align") if raw.get("align") in ("left", "center", "right") else "center",
        "sticker_id": re.sub(r"[^\w\-]", "", str(raw.get("sticker_id") or "fire"))[:32],
        "words": [],
    }
    if isinstance(raw.get("words"), list):
        wlist = []
        for w in raw["words"][:1500]:
            if isinstance(w, dict) and str(w.get("w") or "").strip():
                ws = round(_num(w.get("s"), 0.0, 7200.0, 0.0), 2)
                we = round(_num(w.get("e"), ws + 0.04, 7200.0, ws + 0.25), 2)
                wlist.append({"w": str(w["w"]).strip()[:60], "s": ws, "e": we, "hl": bool(w.get("hl"))})
        out["words"] = wlist
    return out


def clean_project(raw: dict, existing: dict | None = None) -> dict:
    base = copy.deepcopy(existing) if existing else {
        "id": "p-" + secrets.token_hex(5),
        "name": "Untitled Project",
        "created_at": time.time(),
        "updated_at": time.time(),
        "canvas": {"aspect": "9:16", "width": 1080, "height": 1920, "fps": 30, "bg_mode": "color", "bg_color": "#0E0B09"},
        "tracks": copy.deepcopy(DEFAULT_TRACKS),
        "items": [],
        "bookmarks": [],
        "adjustments": _clean_adjustments({}),
        "source_job": "",
        "source_clip": "",
        "export": None,
    }
    if not isinstance(raw, dict):
        return base

    if "name" in raw:
        nm = re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw.get("name") or "")).strip()[:80]
        if nm:
            base["name"] = nm

    if isinstance(raw.get("canvas"), dict):
        rc = raw["canvas"]
        asp = rc.get("aspect") if rc.get("aspect") in CANVAS_SIZES else base["canvas"].get("aspect", "9:16")
        cw, ch = CANVAS_SIZES[asp]
        fps = int(rc.get("fps") or base["canvas"].get("fps", 30))
        if fps not in ALLOWED_FPS:
            fps = 30
        bg_mode = rc.get("bg_mode") if rc.get("bg_mode") in ("color", "blur") else base["canvas"].get("bg_mode", "color")
        bg_color = _hex_color(rc.get("bg_color"), base["canvas"].get("bg_color", "#0E0B09"))
        base["canvas"] = {"aspect": asp, "width": cw, "height": ch, "fps": fps, "bg_mode": bg_mode, "bg_color": bg_color}

    if isinstance(raw.get("tracks"), list) and raw["tracks"]:
        cleaned_tracks = []
        seen_t = set()
        for t in raw["tracks"][:16]:
            if not isinstance(t, dict):
                continue
            tid = re.sub(r"[^\w\-]", "", str(t.get("id") or ""))[:16]
            ttype = str(t.get("type") or "video")
            if not tid or tid in seen_t or ttype not in ("video", "audio", "text", "sticker", "caption"):
                continue
            seen_t.add(tid)
            cleaned_tracks.append({
                "id": tid,
                "name": re.sub(r"[\x00-\x1f\x7f]+", " ", str(t.get("name") or tid)).strip()[:32] or tid,
                "type": ttype,
                "muted": bool(t.get("muted", False)),
                "hidden": bool(t.get("hidden", False)),
                "locked": bool(t.get("locked", False)),
            })
        if cleaned_tracks:
            base["tracks"] = cleaned_tracks

    if isinstance(raw.get("items"), list):
        items = []
        for idx, it in enumerate(raw["items"][:400]):
            ci = _clean_item(it, idx)
            if ci:
                items.append(ci)
        base["items"] = items

    if isinstance(raw.get("bookmarks"), list):
        bms = []
        for b in raw["bookmarks"][:100]:
            if isinstance(b, (int, float)):
                bms.append({"t": round(_num(b, 0.0, 7200.0, 0.0), 2), "label": "Marker"})
            elif isinstance(b, dict):
                bms.append({
                    "t": round(_num(b.get("t"), 0.0, 7200.0, 0.0), 2),
                    "label": re.sub(r"[\x00-\x1f\x7f]+", " ", str(b.get("label") or "Marker")).strip()[:40] or "Marker",
                })
        bms.sort(key=lambda x: x["t"])
        base["bookmarks"] = bms

    if "adjustments" in raw:
        base["adjustments"] = _clean_adjustments(raw.get("adjustments"))

    base["duration"] = project_duration(base)
    base["updated_at"] = time.time()
    return base


def project_duration(proj: dict) -> float:
    items = proj.get("items") or []
    if not items:
        return 0.0
    return round(max(float(it.get("start", 0.0)) + float(it.get("duration", 0.0)) for it in items), 2)


def _proj_file(pid: str, uid: str | None = None) -> Path:
    return projects_dir(uid) / _pid_ok(pid) / "project.json"


def save_project(proj: dict, uid: str | None = None) -> dict:
    with _lock:
        f = _proj_file(proj["id"], uid)
        f.parent.mkdir(parents=True, exist_ok=True)
        proj["duration"] = project_duration(proj)
        proj["updated_at"] = time.time()
        tmp = f.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(proj, indent=1), encoding="utf-8")
        tmp.replace(f)
    ctx.bump(uid or ctx.uid_or_none())
    return copy.deepcopy(proj)


def get_project(pid: str, uid: str | None = None) -> dict:
    f = _proj_file(pid, uid)
    if not f.is_file():
        raise KeyError("No such project.")
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise KeyError("Project file is unreadable.") from e
    return clean_project(data, data)


def list_projects(uid: str | None = None) -> list[dict]:
    root = projects_dir(uid)
    out = []
    for d in root.iterdir():
        f = d / "project.json"
        if not d.is_dir() or not f.is_file():
            continue
        try:
            p = json.loads(f.read_text(encoding="utf-8"))
            out.append({
                "id": p["id"],
                "name": p.get("name") or "Untitled Project",
                "aspect": (p.get("canvas") or {}).get("aspect", "9:16"),
                "duration": project_duration(p),
                "items_count": len(p.get("items") or []),
                "updated_at": float(p.get("updated_at") or p.get("created_at") or 0),
                "created_at": float(p.get("created_at") or 0),
                "export": p.get("export"),
            })
        except Exception:  # noqa: BLE001
            continue
    out.sort(key=lambda x: -x["updated_at"])
    return out


def create_project(body: dict | None = None) -> dict:
    proj = clean_project(body or {})
    return save_project(proj)


def update_project(pid: str, body: dict) -> dict:
    cur = get_project(pid)
    updated = clean_project(body, cur)
    return save_project(updated)


def delete_project(pid: str) -> bool:
    f = _proj_file(pid)
    with _lock:
        if not f.parent.is_dir():
            raise KeyError("No such project.")
        shutil.rmtree(f.parent, ignore_errors=True)
    ctx.bump()
    return True


# ================================================================ Editor Media Library & Waveforms
def _media_index_file(uid: str | None = None) -> Path:
    return media_dir(uid) / "index.json"


def _read_media_index(uid: str | None = None) -> list[dict]:
    f = _media_index_file(uid)
    if not f.is_file():
        return []
    try:
        items = json.loads(f.read_text(encoding="utf-8"))
        return [x for x in items if isinstance(x, dict) and (media_dir(uid) / str(x.get("file") or "")).is_file()]
    except Exception:  # noqa: BLE001
        return []


def _write_media_index(items: list[dict], uid: str | None = None):
    f = _media_index_file(uid)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1), encoding="utf-8")
    tmp.replace(f)


def waveform_peaks(path: Path, bins: int = 160) -> list[float]:
    """Extract normalized `[0.04 .. 1.0]` audio amplitude peaks across `bins` buckets for timeline waveform display."""
    bins = max(16, min(400, int(bins)))
    with tempfile.TemporaryDirectory(prefix="pkwav-") as tmp:
        wav = Path(tmp) / "a.wav"
        try:
            media.run(
                ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-vn",
                 "-ac", "1", "-ar", "8000", "-c:a", "pcm_s16le", str(wav)],
                timeout=60,
            )
            if not wav.is_file():
                return [0.08] * bins
            samples = np.frombuffer(wav.read_bytes()[44:], dtype=np.int16).astype(np.float32)
        except Exception:  # noqa: BLE001
            return [0.08] * bins
    if len(samples) < bins:
        return [0.08] * bins
    edges = np.linspace(0, len(samples), bins + 1, dtype=int)
    peaks = []
    for a, b in zip(edges[:-1], edges[1:]):
        chunk = np.abs(samples[a:b])
        peaks.append(float(np.percentile(chunk, 90)) if len(chunk) else 0.0)
    top = max(peaks) if peaks else 1.0
    if top < 50.0:
        return [0.06] * bins
    return [round(max(0.05, min(1.0, p / top)), 3) for p in peaks]


def save_media_upload(filename: str, data: bytes) -> dict:
    ext = Path(filename or "").suffix.lower()
    if ext not in ALL_MEDIA_EXT:
        raise ValueError("Upload a video (.mp4, .mov, .webm, .mkv), audio (.mp3, .wav, .m4a, .ogg), or image (.png, .jpg, .webp).")
    if len(data) < 64:
        raise ValueError("That file is empty.")
    max_bytes = config.MAX_UPLOAD_MB * 1024 * 1024
    if len(data) > max_bytes:
        raise ValueError(f"That file is too large (limit {config.MAX_UPLOAD_MB} MB).")

    mid = "m-" + secrets.token_hex(5)
    stem = re.sub(r"[^\w\-]+", "_", Path(filename or "media").stem).strip("_")[:50] or "media"
    fname = f"{mid}_{stem}{ext}"
    dest = media_dir() / fname
    tmp = dest.with_suffix(ext + ".tmp")
    tmp.write_bytes(data)

    kind = "video" if ext in VIDEO_EXT else "audio" if ext in AUDIO_EXT else "image"
    width, height, duration = 0, 0, 5.0
    peaks: list[float] = []
    thumb_name = ""

    try:
        if kind == "video":
            info = media.probe(tmp)
            width, height, duration = int(info["width"]), int(info["height"]), max(0.2, float(info["duration"]))
            peaks = waveform_peaks(tmp, 140)
            thumb_p = media_dir() / f"{mid}.jpg"
            cov_t = min(0.8, duration / 2.0)
            try:
                media.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{cov_t:.2f}", "-i", str(tmp),
                           "-frames:v", "1", "-vf", "scale=320:-2", "-q:v", "4", str(thumb_p)], timeout=30)
                if thumb_p.is_file():
                    thumb_name = thumb_p.name
            except Exception:  # noqa: BLE001
                pass
        elif kind == "audio":
            raw = media.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                             "-of", "default=nk=1:nw=1", str(tmp)], timeout=20).strip()
            duration = max(0.2, round(float(raw or 5.0), 2))
            peaks = waveform_peaks(tmp, 140)
        else:
            with Image.open(tmp) as im:
                width, height = im.size
            duration = 5.0
    except Exception as e:
        tmp.unlink(missing_ok=True)
        raise ValueError(f"Could not read that {kind} file.") from e

    tmp.replace(dest)
    entry = {
        "id": mid,
        "name": stem.replace("_", " "),
        "kind": kind,
        "file": fname,
        "url": f"/api/editor/media/{mid}/file",
        "thumb": f"/api/editor/media/{mid}/thumb.jpg" if thumb_name else (f"/api/editor/media/{mid}/file" if kind == "image" else ""),
        "thumb_file": thumb_name,
        "width": width,
        "height": height,
        "duration": round(duration, 2),
        "size": len(data),
        "peaks": peaks,
        "created_at": time.time(),
    }
    with _lock:
        items = _read_media_index()
        items.insert(0, entry)
        _write_media_index(items)
    ctx.bump()
    return entry


def list_media() -> dict:
    """Return user's uploaded editor media plus existing finished PeakCut clips, BGM tracks, SFX, and backgrounds."""
    uploads = _read_media_index()
    project_clips = []
    for j in jobs.list_jobs():
        jtitle = j.get("title") or (j.get("source") or {}).get("name") or "Video"
        for c in j.get("clips") or []:
            if c.get("status") != "done" or not c.get("file"):
                continue
            dur = round(max(0.5, float(c.get("end", 0)) - float(c.get("start", 0))), 2)
            project_clips.append({
                "id": f"clip:{j['id']}:{c['id']}",
                "job_id": j["id"],
                "clip_id": c["id"],
                "name": c.get("title") or c.get("hook") or f"{jtitle} ({c['id']})",
                "kind": "video",
                "url": f"/media/{j['id']}/{c['file']}",
                "thumb": f"/media/{j['id']}/{c['cover']}" if c.get("cover") else "",
                "duration": dur,
                "aspect": c.get("aspect") or "9:16",
            })
    bgm = [
        {
            "id": f"bgm:{t['id']}",
            "track_id": t["id"],
            "name": t["name"],
            "note": t.get("note", ""),
            "kind": "audio",
            "url": f"/api/editor/sound/bgm/{t['id']}",
            "duration": 16.0,
        }
        for t in audio_fx.list_tracks()
    ]
    sfx = [
        {"id": "sfx:whoosh", "name": "Studio Whoosh", "note": "Transition sweep cue", "kind": "audio", "url": "/api/editor/sound/sfx/whoosh", "duration": 0.34},
        {"id": "sfx:pop", "name": "Hook Pop", "note": "Punch-in pop cue", "kind": "audio", "url": "/api/editor/sound/sfx/pop", "duration": 0.12},
    ]
    bgs = [
        {
            "id": f"bg:{b['id']}",
            "bg_id": b["id"],
            "name": b["name"],
            "note": b.get("note", ""),
            "kind": "video",
            "url": f"/api/editor/background/{b['id']}",
            "duration": 8.0,
        }
        for b in background.list_backgrounds()
    ]
    return {
        "uploads": uploads,
        "clips": project_clips,
        "bgm": bgm,
        "sfx": sfx,
        "backgrounds": bgs,
        "stickers": STICKER_CATALOG,
        "fonts": list(templates.FONTS.keys()),
        "luts": list(LUT_PRESETS.keys()),
        "transitions": list(TRANSITIONS),
        "effects": list(EFFECTS),
    }


def delete_media(mid: str) -> list[dict]:
    with _lock:
        items = _read_media_index()
        target = next((x for x in items if x.get("id") == mid), None)
        if not target:
            raise KeyError("No such media asset.")
        (media_dir() / str(target.get("file") or "")).unlink(missing_ok=True)
        if target.get("thumb_file"):
            (media_dir() / str(target["thumb_file"])).unlink(missing_ok=True)
        items = [x for x in items if x.get("id") != mid]
        _write_media_index(items)
    ctx.bump()
    return items


def resolve_media_path(media_id: str, uid: str | None = None) -> tuple[Path | None, str]:
    """Resolve `media_id` (`m-...`, `clip:<jid>:<cid>`, `source:<jid>`, `bgm:<id>`, `sfx:<id>`, `bg:<id>`) to `(Path, kind)`."""
    mid = str(media_id or "").strip()
    if not mid:
        return None, ""
    if mid.startswith("m-"):
        for x in _read_media_index(uid):
            if x.get("id") == mid:
                p = media_dir(uid) / str(x.get("file") or "")
                return (p if p.is_file() else None), str(x.get("kind") or "video")
        return None, ""
    if mid.startswith("clip:"):
        parts = mid.split(":")
        if len(parts) == 3:
            with ctx.as_user(uid or ctx.uid()):
                j = jobs.get(parts[1])
                c = next((x for x in (j.get("clips") if j else []) if x.get("id") == parts[2]), None)
                if j and c and c.get("file"):
                    p = Path(j["dir"]) / "clips" / c["file"]
                    return (p if p.is_file() else None), "video"
        return None, ""
    if mid.startswith("source:"):
        jid = mid.split(":", 1)[1]
        with ctx.as_user(uid or ctx.uid()):
            j = jobs.get(jid)
            if j:
                sp = j.get("source_path") or (j.get("source") or {}).get("path") or ""
                if sp and Path(sp).is_file():
                    return Path(sp), "video"
        return None, ""
    if mid.startswith("bgm:"):
        p = audio_fx.track_path(mid.split(":", 1)[1])
        return (p if p and p.is_file() else None), "audio"
    if mid.startswith("sfx:"):
        k = mid.split(":", 1)[1]
        sfx_map = audio_fx.ensure_sfx()
        p = sfx_map.get(k)
        return (p if p and p.is_file() else None), "audio"
    if mid.startswith("bg:"):
        p = background.resolve_background(mid.split(":", 1)[1])
        return (p if p and p.is_file() else None), "video"
    return None, ""


# ================================================================ One-Click Open Clip in Timeline
def create_from_clip(jid: str, cid: str) -> dict:
    """Create a multi-track timeline project pre-populated from a PeakCut job clip or Movie Studio part."""
    job = jobs.get(jid)
    if not job:
        raise KeyError("No such video.")
    clip = next((c for c in job.get("clips", []) if c.get("id") == cid), None)
    if not clip:
        raise KeyError("No such clip.")

    c_start = float(clip.get("start", 0.0))
    c_end = float(clip.get("end", 0.0))
    dur = round(max(1.0, c_end - c_start), 2)
    aspect = clip.get("aspect") if clip.get("aspect") in CANVAS_SIZES else "9:16"
    cw, ch = CANVAS_SIZES[aspect]

    # Prefer the rendered clip MP4 if finished so preview & timeline match immediately; else fall back to source video
    rendered_mp4 = Path(job["dir"]) / "clips" / str(clip.get("file") or "")
    if clip.get("status") == "done" and clip.get("file") and rendered_mp4.is_file():
        media_id = f"clip:{jid}:{cid}"
        src_url = f"/media/{jid}/{clip['file']}"
        in_point = 0.0
        try:
            pinfo = media.probe(rendered_mp4)
            dur = round(max(1.0, float(pinfo.get("duration") or dur)), 2)
        except Exception:  # noqa: BLE001
            pass
    else:
        media_id = f"source:{jid}"
        src_url = ""
        in_point = c_start

    # Gather caption words for this clip in clip-relative seconds (0 .. dur)
    src_words = []
    if isinstance(clip.get("edited_words"), list):
        src_words = clip["edited_words"]
    elif isinstance((clip.get("heard") or {}).get("words"), list):
        src_words = clip["heard"]["words"]
    elif isinstance(clip.get("fixed_words"), list):
        src_words = clip["fixed_words"]
    else:
        try:
            src_words = json.loads((Path(job["dir"]) / "words.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            src_words = []

    hl_set = {re.sub(r"\W", "", str(h).lower()) for h in (clip.get("highlight_words") or []) if h}
    rel_words = []
    for w in src_words:
        ws, we = float(w.get("s", -1)) - c_start, float(w.get("e", -1)) - c_start
        if we <= 0.02 or ws >= dur:
            continue
        plain = re.sub(r"\W", "", str(w.get("w", "")).lower())
        rel_words.append({
            "w": str(w.get("w", "")).strip(),
            "s": round(max(0.0, ws), 2),
            "e": round(min(dur, max(ws + 0.08, we)), 2),
            "hl": bool(plain and plain in hl_set),
        })

    title = clip.get("title") or clip.get("hook") or job.get("title") or "Clip Project"
    items = [
        {
            "id": "it-v1",
            "kind": "video",
            "track": "V1",
            "name": title[:60],
            "media_id": media_id,
            "src_url": src_url,
            "start": 0.0,
            "duration": dur,
            "in_point": in_point,
            "speed": 1.0,
            "volume": 1.0,
            "muted": False,
            "x": 50.0,
            "y": 50.0,
            "scale": 1.0,
            "opacity": 1.0,
        }
    ]
    if clip.get("hook") and media_id.startswith("source:"):
        items.append({
            "id": "it-t1",
            "kind": "text",
            "track": "T1",
            "name": "Hook Heading",
            "text": str(clip["hook"]),
            "font": "Poppins ExtraBold",
            "font_size": 68,
            "color": "#14100E",
            "bg_color": "#FFFFFF",
            "bg_box": True,
            "start": 0.0,
            "duration": dur,
            "x": 50.0,
            "y": 16.0,
            "scale": 1.0,
            "opacity": 1.0,
        })
    if rel_words:
        items.append({
            "id": "it-c1",
            "kind": "caption",
            "track": "C1",
            "name": f"Captions ({len(rel_words)} words)",
            "text": " ".join(w["w"] for w in rel_words[:12]),
            "font": "Poppins ExtraBold",
            "font_size": 78,
            "color": "#FFFFFF",
            "hi_color": "#FFF000",
            "outline": 7,
            "start": 0.0,
            "duration": dur,
            "x": 50.0,
            "y": 74.0,
            "words": rel_words,
        })
    if clip.get("bgm"):
        items.append({
            "id": "it-a2",
            "kind": "audio",
            "track": "A2",
            "name": f"BGM ({clip['bgm']})",
            "media_id": f"bgm:{clip['bgm']}",
            "src_url": f"/api/editor/sound/bgm/{clip['bgm']}",
            "start": 0.0,
            "duration": dur,
            "in_point": 0.0,
            "volume": round(max(0.05, min(1.0, float(clip.get("bgm_vol") or 16) / 100.0)), 2),
            "fade_in": 0.35,
            "fade_out": 0.8,
        })

    proj = clean_project({
        "name": title[:80],
        "canvas": {"aspect": aspect, "width": cw, "height": ch, "fps": config.OUT_FPS, "bg_mode": "color", "bg_color": "#0E0B09"},
        "tracks": copy.deepcopy(DEFAULT_TRACKS),
        "items": items,
        "bookmarks": [{"t": 0.0, "label": "Start"}],
    })
    proj["source_job"] = jid
    proj["source_clip"] = cid
    return save_project(proj)


def auto_captions_for_project(pid: str, lang: str = "en") -> dict:
    """Run local speech-to-text on the primary video/audio track of project `pid` and populate `C1` caption items."""
    proj = get_project(pid)
    v_items = [it for it in proj.get("items", []) if it.get("kind") in ("video", "audio") and it.get("media_id")]
    if not v_items:
        raise ValueError("Add a video or audio clip to the timeline first.")
    primary = sorted(v_items, key=lambda x: x["start"])[0]
    path, _kind = resolve_media_path(primary["media_id"])
    if not path or not path.is_file():
        raise ValueError("Could not locate the media file for speech-to-text.")

    speech = lang if (fetch_model.known(lang) or whisper_asr.known(lang)) else fetch_model.DEFAULT
    with tempfile.TemporaryDirectory(prefix="pkcap-") as tmp:
        wav = Path(tmp) / "a.wav"
        media.run(
            ["ffmpeg", "-y", "-v", "error", "-ss", f"{primary['in_point']:.2f}", "-t", f"{primary['duration']:.2f}",
             "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)],
            timeout=120,
        )
        pcm = media.load_audio(wav)
        words = transcribe.transcribe(pcm, lang=speech)

    offset = float(primary["start"])
    rel_words = [
        {"w": str(w["w"]).strip(), "s": round(float(w["s"]) + offset, 2), "e": round(float(w["e"]) + offset, 2), "hl": False}
        for w in words if str(w.get("w") or "").strip()
    ]
    # Replace or add C1 caption item
    proj["items"] = [it for it in proj["items"] if it.get("track") != "C1"]
    if rel_words:
        proj["items"].append(_clean_item({
            "id": "it-c1-" + secrets.token_hex(3),
            "kind": "caption",
            "track": "C1",
            "name": f"Auto Captions ({len(rel_words)} words)",
            "text": " ".join(w["w"] for w in rel_words[:12]),
            "font": "Poppins ExtraBold",
            "font_size": 78,
            "color": "#FFFFFF",
            "hi_color": "#FFF000",
            "outline": 7,
            "start": offset,
            "duration": primary["duration"],
            "x": 50.0,
            "y": 74.0,
            "words": rel_words,
        }))
    return save_project(proj)


# ================================================================ FFmpeg Keyframe, Filter & Export Compositor
def _easing_expr(p_expr: str, easing: str) -> str:
    """Wrap normalized progress `p_expr` (`0..1`) in an FFmpeg easing curve expression."""
    if easing == "ease_in":
        return f"(({p_expr})*({p_expr}))"
    if easing == "ease_out":
        return f"(1-(1-({p_expr}))*(1-({p_expr})))"
    if easing == "ease_in_out":
        return f"if(lt({p_expr},0.5),2*({p_expr})*({p_expr}),1-2*(1-({p_expr}))*(1-({p_expr})))"
    return p_expr


def keyframe_expr(keyframes: list[dict], prop: str, default_val: float, clip_start: float, scale_factor: float = 1.0) -> str:
    """Build an FFmpeg time-dependent expression `f(t)` for `prop` (`x`, `y`, `scale`, `rotation`, `opacity`) across
    sorted `keyframes` (where each keyframe's `t` is clip-relative seconds `0..dur` and timeline time is `t`)."""
    if not keyframes:
        return f"{default_val * scale_factor:.4f}"
    kfs = sorted(keyframes, key=lambda k: float(k.get("t", 0.0)))
    if len(kfs) == 1:
        v = float(kfs[0].get(prop, default_val)) * scale_factor
        return f"{v:.4f}"

    # Build nested `if(lt(t, T1), ..., ...)`
    def seg(i: int) -> str:
        k0, k1 = kfs[i], kfs[i + 1]
        t0 = clip_start + float(k0["t"])
        t1 = max(t0 + 0.01, clip_start + float(k1["t"]))
        v0 = float(k0.get(prop, default_val)) * scale_factor
        v1 = float(k1.get(prop, default_val)) * scale_factor
        if abs(v1 - v0) < 1e-5:
            return f"{v0:.4f}"
        dt = t1 - t0
        p = f"clip((t-{t0:.3f})/{dt:.3f},0,1)"
        eased = _easing_expr(p, k1.get("easing", "linear"))
        return f"({v0:.4f}+({v1 - v0:.4f})*{eased})"

    first_t = clip_start + float(kfs[0]["t"])
    first_v = float(kfs[0].get(prop, default_val)) * scale_factor
    last_v = float(kfs[-1].get(prop, default_val)) * scale_factor

    expr = f"{last_v:.4f}"
    for idx in range(len(kfs) - 2, -1, -1):
        t_end = clip_start + float(kfs[idx + 1]["t"])
        expr = f"if(lt(t,{t_end:.3f}),{seg(idx)},{expr})"
    return f"if(lt(t,{first_t:.3f}),{first_v:.4f},{expr})"


def _adjustment_filters(adj: dict, effect: str = "none", intensity: float = 0.5) -> list[str]:
    """Build FFmpeg video filter chain from color adjustments, LUT preset, and visual effect."""
    a = dict(_clean_adjustments(adj))
    preset = LUT_PRESETS.get(a.get("lut", "none"), {})
    br = a["brightness"] + preset.get("brightness", 0.0)
    co = a["contrast"] * preset.get("contrast", 1.0)
    sa = a["saturation"] * preset.get("saturation", 1.0)
    ga = a["gamma"] * preset.get("gamma", 1.0)
    temp = a["temperature"] + preset.get("temperature", 0.0)

    filters = []
    if abs(br) > 0.005 or abs(co - 1.0) > 0.005 or abs(sa - 1.0) > 0.005 or abs(ga - 1.0) > 0.005:
        filters.append(f"eq=brightness={br:.3f}:contrast={co:.3f}:saturation={sa:.3f}:gamma={ga:.3f}")
    if abs(temp) > 0.5:
        # Warm (+temp) boosts red / lowers blue; Cool (-temp) boosts blue / lowers red
        shift = max(-0.25, min(0.25, temp / 200.0))
        filters.append(f"colorbalance=rs={shift:.3f}:bs={-shift:.3f}:rm={shift * 0.6:.3f}:bm={-shift * 0.6:.3f}")
    if a["blur"] > 0.2:
        r = max(1, min(30, int(round(a["blur"]))))
        filters.append(f"boxblur={r}:1")
    if a["sharpen"] > 0.05:
        amt = max(0.2, min(2.5, a["sharpen"] * 1.2))
        filters.append(f"unsharp=5:5:{amt:.2f}:5:5:0.0")
    if a["grain"] > 0.5:
        g = max(1, min(40, int(round(a["grain"]))))
        filters.append(f"noise=alls={g}:allf=t")
    if a["vignette"] > 0.05:
        ang = max(0.2, min(1.2, a["vignette"] * 0.78))
        filters.append(f"vignette=angle={ang:.3f}")

    # Visual effect preset
    eff_k = max(0.1, min(1.0, float(intensity or 0.5)))
    if effect == "blur":
        filters.append(f"boxblur={max(2, int(round(12 * eff_k)))}:2")
    elif effect == "vignette":
        filters.append("vignette=angle=0.65")
    elif effect == "grain":
        filters.append(f"noise=alls={max(6, int(round(22 * eff_k)))}:allf=t+u")
    elif effect == "sharpen":
        filters.append(f"unsharp=5:5:{1.4 * eff_k:.2f}:5:5:0.0")
    elif effect == "glow":
        filters.append(f"eq=brightness={0.05 * eff_k:.3f}:contrast={1.0 + 0.15 * eff_k:.3f}:saturation={1.0 + 0.2 * eff_k:.3f}")
    elif effect == "rgb_shift":
        px = max(2, int(round(8 * eff_k)))
        filters.append(f"chromashift=cbh={px}:crh=-{px}")
    elif effect == "sepia":
        filters.append("colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131")
    elif effect == "grayscale":
        filters.append("hue=s=0")
    return filters


def _render_mask_png(mask: dict, w: int, h: int, path: Path) -> Path | None:
    shape = (mask or {}).get("shape", "none")
    if shape not in ("rect", "circle"):
        return None
    bg_val = 255 if mask.get("invert") else 0
    fg_val = 0 if mask.get("invert") else 255
    im = Image.new("L", (w, h), bg_val)
    draw = ImageDraw.Draw(im)
    x0 = int(round(w * float(mask.get("x", 0.0)) / 100.0))
    y0 = int(round(h * float(mask.get("y", 0.0)) / 100.0))
    mw = int(round(w * float(mask.get("w", 100.0)) / 100.0))
    mh = int(round(h * float(mask.get("h", 100.0)) / 100.0))
    x1, y1 = min(w - 1, max(x0 + 4, x0 + mw)), min(h - 1, max(y0 + 4, y0 + mh))
    if shape == "circle":
        draw.ellipse((x0, y0, x1, y1), fill=fg_val)
    else:
        rad = int(round(min(x1 - x0, y1 - y0) * float(mask.get("radius", 0.0)) / 100.0))
        draw.rounded_rectangle((x0, y0, x1, y1), radius=rad, fill=fg_val)
    im.save(path)
    return path


def _render_text_png(item: dict, cw: int, ch: int, path: Path) -> tuple[Path, int, int]:
    """Render a text or sticker overlay item to a transparent RGBA PNG for crisp positioning & keyframing."""
    font_name = item.get("font") if item.get("font") in templates.FONTS else "Poppins ExtraBold"
    font_file = Path(render.__file__).resolve().parent / "fonts" / templates.FONTS[font_name]
    fsize = max(20, min(220, int(item.get("font_size") or 72)))
    try:
        font = ImageFont.truetype(str(font_file), fsize)
    except Exception:  # noqa: BLE001
        font = ImageFont.load_default()

    if item.get("kind") == "sticker":
        st = next((s for s in STICKER_CATALOG if s["id"] == item.get("sticker_id")), STICKER_CATALOG[0])
        text = st["glyph"]
        if st["kind"] == "emoji":
            if render.emoji_png(text, path, int(round(fsize * 1.8))):
                with Image.open(path) as eim:
                    return path, eim.width, eim.height
        bg_box = st["kind"] == "badge"
        bg_col = st["color"]
        fg_col = "#FFFFFF"
    else:
        text = str(item.get("text") or "Text").strip() or "Text"
        bg_box = bool(item.get("bg_box", True))
        bg_col = _hex_color(item.get("bg_color"), "#14100E")
        fg_col = _hex_color(item.get("color"), "#FFFFFF")

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()] or [text]
    dummy = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dummy)
    outline = int(item.get("outline") or 0)
    line_boxes = [dd.textbbox((0, 0), ln, font=font, stroke_width=outline) for ln in lines]
    line_ws = [max(4, b[2] - b[0]) for b in line_boxes]
    line_hs = [max(fsize, b[3] - b[1]) for b in line_boxes]
    pad_x, pad_y = (32, 20) if bg_box else (outline + 12, outline + 12)
    box_w = max(32, min(cw, int(max(line_ws) + pad_x * 2)))
    gap_y = max(6, int(fsize * 0.16))
    box_h = max(32, min(ch, int(sum(line_hs) + gap_y * (len(lines) - 1) + pad_y * 2)))
    if box_w % 2:
        box_w += 1
    if box_h % 2:
        box_h += 1

    im = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)

    def rgb(h: str) -> tuple[int, int, int, int]:
        h = h.lstrip("#")
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 255)

    if bg_box:
        draw.rounded_rectangle((0, 0, box_w - 1, box_h - 1), radius=min(24, box_h // 2), fill=rgb(bg_col))

    cur_y = pad_y
    align = item.get("align", "center")
    for ln, lw, lh in zip(lines, line_ws, line_hs):
        if align == "left":
            lx = pad_x
        elif align == "right":
            lx = max(pad_x, box_w - pad_x - lw)
        else:
            lx = (box_w - lw) // 2
        draw.text(
            (lx, cur_y),
            ln,
            font=font,
            fill=rgb(fg_col),
            stroke_width=0 if bg_box else outline,
            stroke_fill=(0, 0, 0, 255),
        )
        cur_y += lh + gap_y

    im.save(path)
    return path, box_w, box_h


def _atempo_chain(speed: float) -> str:
    """Build valid FFmpeg `atempo` filters for `speed` in `0.25 .. 4.0` (`atempo` accepts `0.5 .. 2.0` per stage)."""
    s = max(0.25, min(4.0, float(speed or 1.0)))
    if abs(s - 1.0) < 0.01:
        return ""
    stages = []
    while s < 0.5:
        stages.append("atempo=0.5")
        s /= 0.5
    while s > 2.0:
        stages.append("atempo=2.0")
        s /= 2.0
    stages.append(f"atempo={s:.3f}")
    return ",".join(stages)


def export_project(pid: str, save_to_library: bool = False) -> dict:
    """Render multi-track project `pid` into `<projects>/<pid>/export.mp4` (and `.jpg` cover) using PeakCut's GPU encoder."""
    proj = get_project(pid)
    pdir = projects_dir() / pid
    pdir.mkdir(parents=True, exist_ok=True)
    canvas = proj["canvas"]
    cw, ch = int(canvas["width"]), int(canvas["height"])
    fps = int(canvas.get("fps") or 30)
    total_dur = max(1.0, min(1800.0, project_duration(proj) or 5.0))
    bg_hex = canvas.get("bg_color", "#0E0B09").lstrip("#")

    tracks_by_id = {t["id"]: t for t in proj.get("tracks", [])}
    active_items = []
    for it in proj.get("items", []):
        tr = tracks_by_id.get(it.get("track"), {})
        if tr.get("hidden") and it.get("kind") in ("video", "image", "text", "sticker", "caption"):
            continue
        active_items.append(it)

    work = Path(tempfile.mkdtemp(prefix="pked-"))
    try:
        (work / "f").mkdir(exist_ok=True)
        for f in config.FONTS_DIR.glob("*.ttf"):
            shutil.copyfile(f, work / "f" / f.name)

        # Base canvas input [0:v]
        inputs = ["-f", "lavfi", "-i", f"color=c=0x{bg_hex}:s={cw}x{ch}:r={fps}:d={total_dur:.2f}"]
        next_in = 1
        fc = ["[0:v]format=yuv420p,setsar=1[vbase0]"]
        v_stage = "vbase0"
        audio_branches = []

        # Order visual items bottom-to-top: V1 first, then V2.., then S1, then T1
        track_order = {t["id"]: idx for idx, t in enumerate(proj.get("tracks", []))}
        visual_items = [
            it for it in active_items
            if it["kind"] in ("video", "image", "text", "sticker")
        ]
        # Sort so V1 is lowest layer, V2 above V1, S1/T1 above video tracks, and within a track by start time
        def _layer_priority(it: dict) -> tuple[int, int, float]:
            kind_p = {"video": 0, "image": 0, "sticker": 1, "text": 2}.get(it["kind"], 1)
            return (kind_p, track_order.get(it.get("track"), 0), float(it.get("start", 0.0)))

        visual_items.sort(key=_layer_priority)

        for idx, it in enumerate(visual_items):
            kind = it["kind"]
            st = float(it.get("start", 0.0))
            dur = max(0.1, float(it.get("duration", 3.0)))
            end_t = round(st + dur, 3)
            in_pt = max(0.0, float(it.get("in_point", 0.0)))
            speed = max(0.25, min(4.0, float(it.get("speed", 1.0))))
            src_span = dur * speed

            if kind in ("video", "image"):
                mpath, mkind = resolve_media_path(it.get("media_id", ""))
                if not mpath or not mpath.is_file():
                    continue
                in_idx = next_in
                next_in += 1
                if mkind == "image" or mpath.suffix.lower() in IMAGE_EXT:
                    inputs += ["-loop", "1", "-t", f"{dur:.2f}", "-i", str(mpath)]
                    v_chain = [f"[{in_idx}:v]fps={fps},format=rgba"]
                else:
                    inputs += ["-accurate_seek", "-ss", f"{in_pt:.3f}", "-t", f"{src_span:.3f}", "-i", str(mpath)]
                    pts_mult = 1.0 / speed
                    v_chain = [f"[{in_idx}:v]setpts={pts_mult:.4f}*(PTS-STARTPTS),fps={fps},format=rgba"]

                    # Collect audio from video clips unless track or item is muted
                    tr = tracks_by_id.get(it.get("track"), {})
                    if not it.get("muted") and not tr.get("muted") and float(it.get("volume", 1.0)) > 0.01:
                        try:
                            pinfo = media.probe(mpath)
                        except Exception:  # noqa: BLE001
                            pinfo = {}
                        if pinfo.get("has_audio", True):
                            audio_branches.append((in_idx, it, st, dur, speed, False))

                # Scale item to target scale relative to canvas (or cover-crop into Top / Bottom half slot)
                slot = it.get("slot", "full")
                base_scale = max(0.05, min(4.0, float(it.get("scale", 1.0))))
                if slot in ("top", "bottom"):
                    half_h = (ch // 4) * 2
                    slot_h = half_h if slot == "top" else ((ch - half_h) // 2) * 2
                    tw, th = cw, max(16, slot_h)
                    v_chain.append(f"scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th}")
                else:
                    tw = max(16, (int(round(cw * base_scale)) // 2) * 2)
                    th = max(16, (int(round(ch * base_scale)) // 2) * 2)
                    v_chain.append(f"scale={tw}:{th}:force_original_aspect_ratio=decrease")

                if it.get("flip_h"):
                    v_chain.append("hflip")
                if it.get("flip_v"):
                    v_chain.append("vflip")

                # Item-level adjustments & effects
                v_chain.extend(_adjustment_filters(it.get("adjustments") or {}, it.get("effect", "none"), it.get("effect_intensity", 0.5)))

                # Rotation
                rot = float(it.get("rotation", 0.0))
                if abs(rot) > 0.5:
                    rad = rot * math.pi / 180.0
                    v_chain.append(f"rotate={rad:.4f}:c=none:ow=rotw({rad:.4f}):oh=roth({rad:.4f})")

                # Opacity & fade transitions
                op = max(0.0, min(1.0, float(it.get("opacity", 1.0))))
                if op < 0.995:
                    v_chain.append(f"colorchannelmixer=aa={op:.3f}")
                tr_in = it.get("transition_in", "none")
                tr_d = min(dur * 0.45, max(0.1, float(it.get("transition_dur", 0.35))))
                if tr_in in ("fade", "dissolve", "fadeblack", "fadewhite"):
                    v_chain.append(f"fade=t=in:st=0:d={tr_d:.2f}:alpha=1")
                if float(it.get("fade_in", 0.0)) > 0.05:
                    fi = min(dur * 0.45, float(it["fade_in"]))
                    v_chain.append(f"fade=t=in:st=0:d={fi:.2f}:alpha=1")
                if float(it.get("fade_out", 0.0)) > 0.05:
                    fo = min(dur * 0.45, float(it["fade_out"]))
                    v_chain.append(f"fade=t=out:st={max(0.0, dur - fo):.2f}:d={fo:.2f}:alpha=1")

                v_chain.append(f"setpts=PTS-STARTPTS+{st:.3f}/TB")
                lbl = f"vi{idx}"
                fc.append(",".join(v_chain) + f"[{lbl}]")

                # Shape mask (rect / circle / invert)
                mask_png = _render_mask_png(it.get("mask") or {}, tw, th, work / f"mask_{idx}.png")
                if mask_png and mask_png.is_file():
                    m_idx = next_in
                    next_in += 1
                    inputs += ["-loop", "1", "-t", f"{dur:.2f}", "-i", str(mask_png)]
                    fc.append(
                        f"[{m_idx}:v]fps={fps},format=gray,setpts=PTS-STARTPTS+{st:.3f}/TB[mk0_{idx}];"
                        f"[mk0_{idx}][{lbl}]scale2ref=flags=bilinear[mk{idx}][vref{idx}];"
                        f"[vref{idx}][mk{idx}]alphamerge[vm{idx}]"
                    )
                    lbl = f"vm{idx}"

            else:
                # Text or Sticker PNG overlay
                png_path, _pw, _ph = _render_text_png(it, cw, ch, work / f"ov_{idx}.png")
                in_idx = next_in
                next_in += 1
                inputs += ["-loop", "1", "-t", f"{dur:.2f}", "-i", str(png_path)]
                base_scale = max(0.1, min(4.0, float(it.get("scale", 1.0))))
                v_chain = [f"[{in_idx}:v]fps={fps},format=rgba"]
                if abs(base_scale - 1.0) > 0.02:
                    v_chain.append(f"scale=trunc(iw*{base_scale:.3f}/2)*2:trunc(ih*{base_scale:.3f}/2)*2")
                op = max(0.0, min(1.0, float(it.get("opacity", 1.0))))
                if op < 0.995:
                    v_chain.append(f"colorchannelmixer=aa={op:.3f}")
                v_chain.append(f"fade=t=in:st=0:d=0.15:alpha=1,setpts=PTS-STARTPTS+{st:.3f}/TB")
                lbl = f"vi{idx}"
                fc.append(",".join(v_chain) + f"[{lbl}]")

            # Position expression (supports Top/Bottom split slots, keyframes, and slide transitions)
            kfs = it.get("keyframes") or []
            slot = it.get("slot", "full")
            if kind in ("video", "image") and slot == "top":
                x_expr, y_expr = "0", "0"
            elif kind in ("video", "image") and slot == "bottom":
                x_expr, y_expr = "0", str((ch // 4) * 2)
            else:
                x_expr = f"({cw}*{keyframe_expr(kfs, 'x', float(it.get('x', 50.0)), st, 0.01)}-w/2)"
                y_expr = f"({ch}*{keyframe_expr(kfs, 'y', float(it.get('y', 50.0)), st, 0.01)}-h/2)"
            tr_in = it.get("transition_in", "none")
            tr_d = min(dur * 0.45, max(0.1, float(it.get("transition_dur", 0.35))))
            if tr_in == "wipeleft":
                x_expr = f"if(lt(t-{st:.3f},{tr_d:.3f}),{cw}-({cw}-({x_expr}))*((t-{st:.3f})/{tr_d:.3f}),{x_expr})"
            elif tr_in == "wiperight":
                x_expr = f"if(lt(t-{st:.3f},{tr_d:.3f}),-w+(({x_expr})+w)*((t-{st:.3f})/{tr_d:.3f}),{x_expr})"
            elif tr_in == "slideup":
                y_expr = f"if(lt(t-{st:.3f},{tr_d:.3f}),{ch}-({ch}-({y_expr}))*((t-{st:.3f})/{tr_d:.3f}),{y_expr})"
            elif tr_in == "slidedown":
                y_expr = f"if(lt(t-{st:.3f},{tr_d:.3f}),-h+(({y_expr})+h)*((t-{st:.3f})/{tr_d:.3f}),{y_expr})"

            nxt_stage = f"vstage{idx}"
            fc.append(
                f"[{v_stage}][{lbl}]overlay=x='{x_expr}':y='{y_expr}':"
                f"enable='between(t,{st:.3f},{end_t:.3f})':eof_action=pass:format=auto[{nxt_stage}]"
            )
            v_stage = nxt_stage

        # Word-by-word animated captions track (C1) rendered via PeakCut's ASS engine
        cap_items = [it for it in active_items if it["kind"] == "caption" and it.get("words")]
        if cap_items:
            all_words = []
            hl_words = []
            cap_y_pct = 74.0
            cap_item = cap_items[0]
            for cit in cap_items:
                cap_y_pct = float(cit.get("y", 74.0))
                for w in cit.get("words", []):
                    all_words.append({"w": w["w"], "s": float(w["s"]), "e": float(w["e"])})
                    if w.get("hl"):
                        hl_words.append(w["w"])
            all_words.sort(key=lambda w: w["s"])
            cap_style = {
                "show": True,
                "anim": "pop",
                "font": cap_item.get("font") if cap_item.get("font") in templates.FONTS else "Poppins ExtraBold",
                "color": cap_item.get("color", "#FFFFFF").lstrip("#"),
                "hi": cap_item.get("hi_color", "#FFF000").lstrip("#"),
                "key": cap_item.get("hi_color", "#FFF000").lstrip("#"),
                "outline": int(cap_item.get("outline", 7)),
                "shadow": False,
                "size": int(cap_item.get("font_size", 112)),
                "per": 3,
                "upper": True,
                "pop": 112,
                "y": cap_y_pct,
                "bg": False,
                "bgc": "000000",
            }
            ass_text = render.build_ass(
                all_words, 0.0, total_dur, "", cap_style, hl_words,
                hook_y=220, cap_y=int(ch * cap_y_pct / 100.0),
                show_hook=False, frame=(cw, ch),
            )
            (work / "captions.ass").write_text(ass_text, encoding="utf-8")
            fc.append(f"[{v_stage}]ass=captions.ass:fontsdir=f[vcap]")
            v_stage = "vcap"

        # Global adjustment layer
        g_filters = _adjustment_filters(proj.get("adjustments") or {})
        if g_filters:
            fc.append(f"[{v_stage}]{','.join(g_filters)},format=yuv420p[vout]")
        else:
            fc.append(f"[{v_stage}]format=yuv420p[vout]")
        v_stage = "vout"

        # Dedicated audio track items (A1, A2...)
        for it in active_items:
            if it["kind"] != "audio":
                continue
            tr = tracks_by_id.get(it.get("track"), {})
            if it.get("muted") or tr.get("muted") or float(it.get("volume", 1.0)) <= 0.01:
                continue
            mpath, _mk = resolve_media_path(it.get("media_id", ""))
            if not mpath or not mpath.is_file():
                continue
            st = float(it.get("start", 0.0))
            dur = max(0.1, float(it.get("duration", 3.0)))
            in_pt = max(0.0, float(it.get("in_point", 0.0)))
            speed = max(0.25, min(4.0, float(it.get("speed", 1.0))))
            is_loop = str(it.get("media_id") or "").startswith("bgm:")
            in_idx = next_in
            next_in += 1
            if is_loop:
                inputs += ["-stream_loop", "-1", "-t", f"{dur:.2f}", "-i", str(mpath)]
            else:
                inputs += ["-ss", f"{in_pt:.2f}", "-t", f"{dur * speed:.2f}", "-i", str(mpath)]
            audio_branches.append((in_idx, it, st, dur, speed, is_loop))

        # Mix all active audio streams
        mix_labels = []
        for a_idx, (in_idx, it, st, dur, speed, _is_loop) in enumerate(audio_branches):
            vol = max(0.0, min(2.0, float(it.get("volume", 1.0))))
            a_chain = [
                f"[{in_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
            ]
            atempo = _atempo_chain(speed)
            if atempo:
                a_chain.append(atempo)
            a_chain.append(f"atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,volume={vol:.3f}")
            fi = float(it.get("fade_in", 0.0))
            fo = float(it.get("fade_out", 0.0))
            if fi > 0.02:
                a_chain.append(f"afade=t=in:st=0:d={min(dur * 0.5, fi):.2f}")
            if fo > 0.02:
                a_chain.append(f"afade=t=out:st={max(0.0, dur - min(dur * 0.5, fo)):.2f}:d={min(dur * 0.5, fo):.2f}")
            delay_ms = max(0, int(round(st * 1000)))
            if delay_ms > 0:
                a_chain.append(f"adelay={delay_ms}|{delay_ms}")
            albl = f"aud{a_idx}"
            fc.append(",".join(a_chain) + f"[{albl}]")
            mix_labels.append(f"[{albl}]")

        if not mix_labels:
            # Synthesize silent stereo audio track so output MP4 always has valid H.264 + AAC streams
            s_idx = next_in
            next_in += 1
            inputs += ["-f", "lavfi", "-t", f"{total_dur:.2f}", "-i", "anullsrc=r=48000:cl=stereo"]
            fc.append(f"[{s_idx}:a]atrim=0:{total_dur:.2f},asetpts=PTS-STARTPTS[aout]")
        elif len(mix_labels) == 1:
            fc.append(f"{mix_labels[0]}apad=whole_dur={total_dur:.2f},atrim=0:{total_dur:.2f}[aout]")
        else:
            fc.append(
                "".join(mix_labels)
                + f"amix=inputs={len(mix_labels)}:duration=longest:dropout_transition=0:normalize=0,"
                + f"alimiter=limit=0.95,apad=whole_dur={total_dur:.2f},atrim=0:{total_dur:.2f}[aout]"
            )

        out_mp4 = work / "export.mp4"
        out_jpg = work / "export.jpg"
        cmd_before = [
            "ffmpeg", "-y", "-v", "error", "-t", f"{total_dur:.2f}",
            *inputs,
            "-filter_complex", ";".join(fc),
            "-map", f"[{v_stage}]", "-map", "[aout]",
        ]
        encoder_used = render.encode(
            cmd_before,
            ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart"],
            str(out_mp4),
            cwd=work,
        )
        cov_t = min(1.0, total_dur / 2.0)
        media.run(
            ["ffmpeg", "-y", "-v", "error", "-ss", f"{cov_t:.2f}", "-i", str(out_mp4),
             "-frames:v", "1", "-q:v", "3", str(out_jpg)],
            cwd=work,
            timeout=30,
        )

        final_mp4 = pdir / "export.mp4"
        final_jpg = pdir / "export.jpg"
        shutil.move(str(out_mp4), str(final_mp4))
        if out_jpg.is_file():
            shutil.move(str(out_jpg), str(final_jpg))

        export_info = {
            "url": f"/api/editor/projects/{pid}/download",
            "cover": f"/api/editor/projects/{pid}/cover.jpg",
            "duration": round(total_dur, 2),
            "width": cw,
            "height": ch,
            "aspect": canvas["aspect"],
            "encoder": encoder_used,
            "size": final_mp4.stat().st_size,
            "exported_at": time.time(),
        }

        if save_to_library:
            lib_job = _save_export_to_library(proj, final_mp4, final_jpg, total_dur, cw, ch)
            export_info["job_id"] = lib_job["id"]
            export_info["clip_id"] = "clip01"

        proj["export"] = export_info
        save_project(proj)
        return {"project": proj, "export": export_info}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _save_export_to_library(proj: dict, mp4_path: Path, jpg_path: Path, dur: float, cw: int, ch: int) -> dict:
    """Create a finished job in All Videos so an OpenCut timeline export can be scheduled or posted to social apps."""
    job = jobs.create(
        {"type": "file", "path": str(mp4_path), "name": proj["name"] + ".mp4"},
        {},
        enqueue=False,
    )
    jdir = Path(job["dir"])
    cdir = jdir / "clips"
    cdir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(mp4_path, cdir / "clip01.mp4")
    if jpg_path.is_file():
        shutil.copyfile(jpg_path, cdir / "clip01.jpg")
        shutil.copyfile(jpg_path, jdir / "thumb.jpg")
    job.update(
        title=proj["name"],
        uploader="Timeline Editor",
        duration=dur,
        width=cw,
        height=ch,
        thumb=jpg_path.is_file(),
        status="done",
        stage="Done (Timeline Export)",
        progress=1.0,
        clips=[{
            "id": "clip01",
            "start": 0.0,
            "end": dur,
            "score": 95,
            "asked": True,
            "aspect": proj["canvas"]["aspect"],
            "hook": "",
            "title": proj["name"][:100],
            "description": f"Edited in PeakCut Timeline Studio ({proj['canvas']['aspect']})",
            "hashtags": ["peakcut", "edited"],
            "style": "bounce",
            "layout": "crop",
            "captions": True,
            "file": "clip01.mp4",
            "cover": "clip01.jpg",
            "status": "done",
            "version": 1,
            "made_at": time.time(),
        }],
    )
    jobs.save(job)
    return job

