"""Smart trim, inline caption word editing, and automatic filler-word / long-silence jump-cuts.

Given a clip's `[start, end]` and word list `[{'w', 's', 'e'}, ...]`:
1. `clean_edited_words()` validates user-edited caption words (typo fixes, deleted words, custom timings).
2. `plan_jump_cuts()` finds filler words ("um", "uh", "erm", "hmm"...) and dead-air silences longer than `max_pause`
   seconds, returning tight keep-segments `[(a, b), ...]` in clip-relative seconds (`0 .. end - start`).
3. `remap_words()` shifts every remaining caption word onto the new jump-cut clock so animated word-by-word captions
   stay in exact sync with the shortened video.
4. `render_jump_cut()` cuts and concatenates those segments with micro audio fades so cuts never click.
"""
import math
import re
import subprocess
from pathlib import Path

from .media import NO_WINDOW

FILLERS = {"um", "uh", "umm", "uhh", "erm", "er", "ah", "ahh", "hmm", "hm", "uhm", "mm"}
MAX_PAUSE = 0.75      # silences longer than this are trimmed down to KEEP_BREATH
KEEP_BREATH = 0.22    # natural short breath kept where a long pause used to be
PAD = 0.04            # padding around a cut filler word so adjacent consonants aren't clipped


def is_filler(word: str) -> bool:
    plain = re.sub(r"[^\w']", "", (word or "").lower()).strip("'")
    return plain in FILLERS


def clean_edited_words(items, lo: float = 0.0, hi: float = 72000.0) -> list[dict]:
    """Validate and sort an edited word list `[{"w": str, "s": float, "e": float}, ...]`."""
    if not isinstance(items, list):
        raise ValueError("Edited words must be a list.")
    out = []
    for it in items[:2000]:
        if not isinstance(it, dict):
            continue
        w = re.sub(r"[\x00-\x1f\x7f{}]+", " ", str(it.get("w") or "")).strip()[:60]
        if not w:
            continue
        try:
            s, e = round(float(it["s"]), 2), round(float(it["e"]), 2)
        except (KeyError, TypeError, ValueError):
            continue
        if not (math.isfinite(s) and math.isfinite(e)) or s < lo - 2 or e > hi + 5:
            continue
        e = max(round(s + 0.06, 2), e)
        out.append({"w": w, "s": s, "e": e})
    out.sort(key=lambda x: (x["s"], x["e"]))
    return out


def analyze_clip_words(words: list[dict], start: float, end: float, highlights: list[str] = None) -> dict:
    """Return clip words plus counts of filler words and long pauses for the Clip Editor UI."""
    hl_set = {re.sub(r"\W", "", h.lower()) for h in (highlights or []) if h}
    clip_words = [dict(w) for w in words if start - 0.15 <= float(w.get("s", -1)) < end]
    fillers = sum(1 for w in clip_words if is_filler(w.get("w", "")))
    pauses = 0
    saved_s = 0.0
    prev_e = start
    for w in clip_words:
        gap = float(w["s"]) - prev_e
        if gap > MAX_PAUSE:
            pauses += 1
            saved_s += gap - KEEP_BREATH
        if is_filler(w.get("w", "")):
            saved_s += max(0.0, float(w["e"]) - float(w["s"]))
        prev_e = max(prev_e, float(w["e"]))
    if end - prev_e > MAX_PAUSE:
        pauses += 1
        saved_s += (end - prev_e) - KEEP_BREATH
    items = []
    for w in clip_words:
        plain = re.sub(r"\W", "", str(w.get("w", "")).lower())
        items.append({
            "w": w["w"],
            "s": round(float(w["s"]), 2),
            "e": round(float(w["e"]), 2),
            "filler": is_filler(w["w"]),
            "hl": bool(plain and plain in hl_set),
        })
    return {"words": items, "fillers": fillers, "pauses": pauses, "saved_seconds": round(saved_s, 1)}


def plan_jump_cuts(words: list[dict], start: float, end: float, cut_fillers: bool = True, max_pause: float = MAX_PAUSE) -> list[tuple[float, float]]:
    """Return `[(a, b), ...]` keep-intervals in clip-relative seconds (`0 .. dur`).
    If nothing meaningful would be saved (< 0.35s) or the remaining clip would be < 2.5s, returns `[(0.0, dur)]`."""
    dur = round(max(0.1, end - start), 3)
    rel = []
    for w in words:
        ws, we = float(w.get("s", -1)) - start, float(w.get("e", -1)) - start
        if we <= 0.02 or ws >= dur - 0.02:
            continue
        rel.append({"w": str(w.get("w", "")), "s": max(0.0, ws), "e": min(dur, we)})
    if not rel:
        return [(0.0, dur)]

    cuts = []
    # 1. Cut filler words
    if cut_fillers:
        for w in rel:
            if is_filler(w["w"]) and (w["e"] - w["s"]) >= 0.08:
                ca, cb = max(0.0, w["s"] + PAD * 0.5), min(dur, w["e"] - PAD * 0.5)
                if cb - ca >= 0.06:
                    cuts.append((ca, cb))

    # 2. Trim dead-air silences > max_pause down to KEEP_BREATH
    half = KEEP_BREATH / 2
    lead_gap = rel[0]["s"]
    if lead_gap > max_pause:
        cuts.append((0.0, max(0.0, lead_gap - KEEP_BREATH)))
    for prev, cur in zip(rel, rel[1:]):
        gap = cur["s"] - prev["e"]
        if gap > max_pause:
            cuts.append((prev["e"] + half, cur["s"] - half))
    tail_gap = dur - rel[-1]["e"]
    if tail_gap > max_pause:
        cuts.append((min(dur, rel[-1]["e"] + KEEP_BREATH), dur))

    if not cuts:
        return [(0.0, dur)]

    # Merge overlapping cuts
    cuts.sort()
    merged = [list(cuts[0])]
    for ca, cb in cuts[1:]:
        if ca <= merged[-1][1] + 0.08:
            merged[-1][1] = max(merged[-1][1], cb)
        else:
            merged.append([ca, cb])

    # Invert cuts into keep segments
    keeps = []
    pos = 0.0
    for ca, cb in merged:
        if ca - pos >= 0.12:
            keeps.append((round(pos, 3), round(ca, 3)))
        pos = max(pos, cb)
    if dur - pos >= 0.12:
        keeps.append((round(pos, 3), round(dur, 3)))

    kept_dur = sum(b - a for a, b in keeps)
    if not keeps or kept_dur < 2.5 or (dur - kept_dur) < 0.35:
        return [(0.0, dur)]
    return keeps[:60]


def remap_words(words: list[dict], keeps: list[tuple[float, float]], clip_start: float) -> tuple[list[dict], float]:
    """Map words (with timestamps relative to `src`) onto the compacted jump-cut timeline starting at `0.0`.
    Returns `(new_words_at_zero_origin, new_duration)`."""
    new_dur = round(sum(b - a for a, b in keeps), 3)
    if len(keeps) == 1 and keeps[0][0] == 0.0:
        out = [dict(w, s=round(w["s"] - clip_start, 2), e=round(w["e"] - clip_start, 2))
               for w in words if clip_start - 0.1 <= w["s"] <= clip_start + new_dur + 0.1 and not is_filler(w.get("w", ""))]
        return out, new_dur

    offsets = []
    acc = 0.0
    for a, b in keeps:
        offsets.append((a, b, acc))
        acc += b - a

    out = []
    for w in words:
        if is_filler(w.get("w", "")):
            continue
        rs, re_ = float(w["s"]) - clip_start, float(w["e"]) - clip_start
        mid = (rs + re_) / 2
        for a, b, dst0 in offsets:
            if a - 0.06 <= mid <= b + 0.06:
                ns = dst0 + max(0.0, rs - a)
                ne = dst0 + min(b - a, max(rs - a + 0.08, re_ - a))
                out.append(dict(w, s=round(ns, 2), e=round(ne, 2)))
                break
    return out, round(acc, 2)


def render_jump_cut(src: Path, start: float, keeps: list[tuple[float, float]], out_mp4: Path) -> bool:
    """Slice `src` (starting at `start`) into `keeps` segments with 25ms audio micro-fades and concat into `out_mp4`."""
    n = len(keeps)
    if n <= 1:
        return False
    span = keeps[-1][1] + 0.25
    parts = [f"[0:v]split={n}" + "".join(f"[v{i}]" for i in range(n)),
             f"[0:a:0]asplit={n}" + "".join(f"[a{i}]" for i in range(n))]
    cat = []
    for i, (a, b) in enumerate(keeps):
        d = max(0.08, b - a)
        fd = min(0.025, d / 4)
        parts.append(f"[v{i}]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[vc{i}]")
        parts.append(f"[a{i}]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS,"
                     f"afade=t=in:st=0:d={fd:.3f},afade=t=out:st={max(0.0, d - fd):.3f}:d={fd:.3f}[ac{i}]")
        cat.append(f"[vc{i}][ac{i}]")
    parts.append("".join(cat) + f"concat=n={n}:v=1:a=1[vo][ao]")
    from . import render
    render.encode(
        ["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, start):.2f}", "-t", f"{span:.2f}", "-i", str(src),
         "-filter_complex", ";".join(parts), "-map", "[vo]", "-map", "[ao]"],
        ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"],
        str(out_mp4),
    )
    return out_mp4.is_file() and out_mp4.stat().st_size > 1000
