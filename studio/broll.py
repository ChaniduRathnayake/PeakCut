"""Dynamic zoom punch-ins and automatic Pexels vertical B-roll cutaways.

1. `zoom_filter(dur, words, highlight_words, clip_start)` builds a smooth, even-pixel FFmpeg `scale+crop` expression
   that punches in (`1.0x -> 1.12x`) on the opening hook and on emphasized words / beats so talking-head clips stay
   visually engaging without frame-rate jitter.
2. `plan_broll(clip, words, clip_start, dur)` picks 1–3 concrete visual topics from the clip's words/title, fetches
   cached portrait stock videos from Pexels (`PEXELS_API_KEY` or saved in Settings), and returns cutaway overlays
   placed after the opening 1.8s hook so captions and headings render cleanly on top.
"""
import hashlib
import json
import re
import threading
from pathlib import Path

import httpx

from . import config

_lock = threading.Lock()
PEXELS_URL = "https://api.pexels.com/videos/search"

STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "you", "your", "are", "was", "were", "have", "has", "had", "not",
    "but", "what", "when", "where", "who", "why", "how", "from", "they", "them", "their", "there", "here", "just",
    "like", "really", "very", "about", "into", "over", "after", "before", "because", "would", "could", "should",
    "going", "gonna", "wanna", "thing", "things", "stuff", "people", "something", "anything", "nothing", "actually",
    "literally", "bro", "man", "guys", "know", "think", "said", "make", "made", "even", "more", "most", "some",
    "only", "also", "back", "still", "well", "way", "time", "clip", "video", "stream", "watch", "wait",
}


def _pexels_file() -> Path:
    return config.DATA_DIR / "pexels.json"


def pexels_key() -> str:
    try:
        saved = json.loads(_pexels_file().read_text(encoding="utf-8")).get("key", "")
        if saved:
            return str(saved).strip()
    except (OSError, ValueError):
        pass
    return (config.env("PEXELS_API_KEY") or "").strip()


def pexels_public() -> dict:
    k = pexels_key()
    return {"ready": bool(k), "key_hint": k[-4:] if len(k) >= 6 else ("set" if k else "")}


def save_pexels_key(key: str) -> dict:
    k = str(key or "").strip()[:200]
    with _lock:
        f = _pexels_file()
        if not k:
            f.unlink(missing_ok=True)
        else:
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps({"key": k}), encoding="utf-8")
            try:
                tmp.chmod(0o600)
            except OSError:
                pass
            tmp.replace(f)
    return pexels_public()


def punch_windows(dur: float, words: list[dict], highlight_words: list[str] = None, clip_start: float = 0.0) -> list[tuple[float, float, float]]:
    """Return `[(t_start, t_end, zoom_amount), ...]` in clip-relative seconds (`0 .. dur`).
    Punches in on emphasized words and every ~6–8s so the camera feels edited by a human."""
    if dur < 3.0:
        return []
    hl = {re.sub(r"\W", "", str(h).lower()) for h in (highlight_words or []) if h}
    beats = []
    # Opening hook punch right after the first beat (0.7s .. 2.7s)
    if dur >= 4.5:
        beats.append((0.7, min(dur - 0.5, 2.7), 0.11))
    for w in words or []:
        plain = re.sub(r"\W", "", str(w.get("w", "")).lower())
        t = float(w.get("s", 0.0)) - clip_start
        if plain and plain in hl and 1.2 <= t <= dur - 1.8:
            if all(abs(t - b[0]) >= 4.2 for b in beats):
                beats.append((round(t, 2), round(min(dur - 0.3, t + 2.2), 2), 0.12))
    # Fill long stretches (> 7s without a punch) with a gentle 1.10x punch
    t = 5.5
    while t < dur - 2.5 and len(beats) < 8:
        if all(not (a - 3.5 <= t <= b + 2.5) for a, b, _ in beats):
            beats.append((round(t, 2), round(min(dur - 0.4, t + 2.3), 2), 0.10))
        t += 6.5
    beats.sort()
    return beats[:8]


def zoom_filter(dur: float, words: list[dict], highlight_words: list[str] = None, clip_start: float = 0.0, w: int = 1080, h: int = 1920) -> str:
    """FFmpeg filter snippet (`scale=...:eval=frame,crop=1080:1920`) applying smooth zoom punch-ins onto `[v0]`."""
    wins = punch_windows(dur, words, highlight_words, clip_start)
    if not wins:
        return ""
    terms = []
    ramp = 0.14
    for a, b, amt in wins:
        # Smooth ease-in over 0.14s, hold, smooth ease-out over 0.18s
        terms.append(f"{amt:.3f}*min(clip((t-{a:.2f})/{ramp:.2f},0,1),clip(({b:.2f}-t)/0.18,0,1))")
    z = "1+" + "+".join(terms)
    hw, hh = w // 2, h // 2
    return f"scale='trunc({hw}*({z}))*2':'trunc({hh}*({z}))*2':eval=frame,crop={w}:{h}"


def extract_queries(clip: dict, words: list[dict], clip_start: float, dur: float, max_clips: int = 3) -> list[tuple[float, float, str]]:
    """Pick up to `max_clips` `(t0, t1, query)` B-roll cutaways spaced across `2.0s .. dur - 1.2s`."""
    if dur < 6.0:
        return []
    custom = clip.get("broll_queries")
    if isinstance(custom, list) and custom:
        qs = [re.sub(r"[^\w\s]", " ", str(q)).strip()[:40] for q in custom if str(q).strip()]
        out = []
        step = max(4.5, (dur - 2.5) / max(1, len(qs)))
        for i, q in enumerate(qs[:max_clips]):
            t0 = round(2.0 + i * step, 2)
            if t0 + 2.0 <= dur - 0.6:
                out.append((t0, round(min(dur - 0.5, t0 + 2.4), 2), q))
        return out

    # Score candidate topic words across 3 time buckets after the opening 2s hook
    n_slots = min(max_clips, max(1, int((dur - 2.0) // 7.0)))
    slot_len = (dur - 2.5) / n_slots
    used = set()
    out = []
    for i in range(n_slots):
        sa = 2.0 + i * slot_len
        sb = sa + slot_len
        slot_words = [re.sub(r"[^\w]", "", str(w.get("w", "")).lower())
                      for w in words if sa <= (float(w.get("s", 0)) - clip_start) < sb]
        cands = [w for w in slot_words if len(w) >= 4 and not w.isdigit() and w not in STOPWORDS and w not in used]
        if not cands:
            title_words = [re.sub(r"[^\w]", "", x.lower()) for x in (clip.get("title") or clip.get("hook") or "").split()]
            cands = [w for w in title_words if len(w) >= 4 and w not in STOPWORDS and w not in used]
        if not cands:
            continue
        best = max(cands, key=len)
        used.add(best)
        t0 = round(sa + 0.3, 2)
        t1 = round(min(dur - 0.5, t0 + 2.3), 2)
        if t1 - t0 >= 1.4:
            out.append((t0, t1, best))
    return out


def fetch_pexels_clip(query: str) -> Path | None:
    """Search Pexels for a portrait HD MP4 matching `query` and cache it on disk. Returns Path or None."""
    key = pexels_key()
    if not key or not query.strip():
        return None
    cache = config.DATA_DIR / "broll_cache"
    cache.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"\W+", "_", query.lower()).strip("_")[:28] + "_" + hashlib.sha1(query.lower().encode()).hexdigest()[:8]
    dest = cache / f"{slug}.mp4"
    if dest.is_file() and dest.stat().st_size > 10_000:
        return dest
    try:
        r = httpx.get(PEXELS_URL, params={"query": query, "orientation": "portrait", "size": "medium", "per_page": 5},
                      headers={"Authorization": key}, timeout=15)
        if r.status_code != 200:
            return None
        videos = (r.json() or {}).get("videos") or []
        best_link = ""
        for v in videos:
            files = [f for f in (v.get("video_files") or []) if str(f.get("file_type", "")).endswith("mp4") and f.get("link")]
            # Prefer portrait 720p..1080p so downloads are fast (~2-5 MB) and crisp
            portrait = [f for f in files if int(f.get("height") or 0) > int(f.get("width") or 0)]
            pool = portrait or files
            if pool:
                picked = min(pool, key=lambda f: abs(int(f.get("width") or 720) - 1080))
                best_link = picked["link"]
                break
        if not best_link:
            return None
        dl = httpx.get(best_link, follow_redirects=True, timeout=45)
        if dl.status_code == 200 and len(dl.content) > 10_000:
            tmp = dest.with_suffix(".tmp")
            tmp.write_bytes(dl.content)
            tmp.replace(dest)
            return dest
    except Exception:  # noqa: BLE001 - never fail clip rendering if Pexels is offline
        return None
    return None


def plan_broll(clip: dict, words: list[dict], clip_start: float, dur: float) -> list[dict]:
    """Return `[{'path': Path, 'start': float, 'end': float, 'query': str}, ...]` ready to overlay onto `[v0]`."""
    if not pexels_key():
        return []
    slots = extract_queries(clip, words, clip_start, dur)
    out = []
    for t0, t1, q in slots:
        mp4 = fetch_pexels_clip(q)
        if mp4 and mp4.is_file():
            out.append({"path": mp4, "start": t0, "end": t1, "query": q})
    return out
