"""Movie Studio engine: range parsing, interval splitting, fast/styled part rendering, and multi-scene stitching.

Supports:
1. `split`: Cut a whole movie into separate files from typed timeframes (`parse_ranges`) or every N minutes (`every`),
   either via instant stream-copy (`fast_copy=True`) or GPU-encoded styled renders (`9:16` / `16:9`, captions,
   `"Part N/M"` badge, background video split).
2. `highlights` & `recap`: Join AI-selected scenes into a single new video (`stitch`) with 0.35s `xfade` + `acrossfade`
   transitions in `9:16` (`1080×1920`) and/or `16:9` (`1920×1080`), remapped captions, optional `bgsplit` background
   video, and neural voiceover narration with sidechain audio ducking (`recap`).
"""
import re
import shutil
import tempfile
from pathlib import Path

from . import audio_fx, background, brain, config, media, narrate, render, roman, scenes, templates

MODES = ("split", "highlights", "recap")
ASPECTS = ("9:16", "16:9")
FRAME_OF = {"9:16": (1080, 1920), "16:9": (1920, 1080)}
XFADE_DUR = 0.35
MAX_PARTS = 180

_RANGE_LINE_RE = re.compile(
    r"^\s*([0-9]+(?::[0-9]{1,2}){0,2}(?:\.[0-9]+)?)\s*(?:[-–—~]|\bto\b)\s*"
    r"([0-9]+(?::[0-9]{1,2}){0,2}(?:\.[0-9]+)?)(?:\s*[|:\-–—]?\s*(.*))?$",
    re.I,
)


def parse_ts(raw: str) -> float:
    """Parse `'90'`, `'01:30'`, or `'1:02:03.5'` into seconds."""
    s = str(raw or "").strip()
    if not s:
        raise ValueError("Empty timestamp.")
    parts = s.split(":")
    if len(parts) > 3:
        raise ValueError(f"Invalid timestamp '{s}'. Use MM:SS, HH:MM:SS, or seconds.")
    vals = []
    for i, p in enumerate(parts):
        try:
            v = float(p)
        except ValueError as e:
            raise ValueError(f"Invalid timestamp '{s}'.") from e
        if v < 0 or (i > 0 and v >= 60):
            raise ValueError(f"Minutes/seconds out of range in '{s}'.")
        vals.append(v)
    if len(vals) == 1:
        return round(vals[0], 2)
    if len(vals) == 2:
        return round(vals[0] * 60 + vals[1], 2)
    return round(vals[0] * 3600 + vals[1] * 60 + vals[2], 2)


def fmt_ts(sec: float) -> str:
    sec = max(0.0, float(sec))
    h, m = int(sec // 3600), int((sec % 3600) // 60)
    s = sec % 60
    if h:
        return f"{h}:{m:02d}:{s:04.1f}" if s % 1 >= 0.1 else f"{h}:{m:02d}:{int(s):02d}"
    return f"{m}:{s:04.1f}" if s % 1 >= 0.1 else f"{m}:{int(s):02d}"


def parse_ranges(text: str, duration: float | None = None) -> list[dict]:
    """Parse multi-line or comma-separated timeframes into validated part dicts:
    `[{'index': 1, 'start': float, 'end': float, 'duration': float, 'label': str}, ...]`."""
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("Enter at least one timeframe (for example: 00:00 - 02:30 Opening).")
    entries = []
    for chunk in re.split(r"[\r\n,;]+", raw):
        line = chunk.strip()
        if not line or line.startswith("#"):
            continue
        m = _RANGE_LINE_RE.match(line)
        if not m:
            raise ValueError(f"Could not understand '{line}'. Write each part as Start - End (e.g. 01:30 - 03:10).")
        s = parse_ts(m.group(1))
        e = parse_ts(m.group(2))
        label = re.sub(r"\s+", " ", (m.group(3) or "").strip())[:80]
        if e <= s:
            raise ValueError(f"End time must be after start time in '{line}' ({fmt_ts(s)} – {fmt_ts(e)}).")
        if e - s < 2.0:
            raise ValueError(f"Each part must be at least 2 seconds long ('{line}').")
        if duration and duration > 0:
            if s >= duration - 0.5:
                raise ValueError(f"Start time {fmt_ts(s)} is past the end of the video ({fmt_ts(duration)}).")
            e = min(round(float(duration), 2), e)
            if e - s < 2.0:
                raise ValueError(f"Part '{line}' leaves less than 2 seconds inside the video.")
        entries.append((s, e, label))

    if not entries:
        raise ValueError("Enter at least one timeframe.")
    if len(entries) > MAX_PARTS:
        raise ValueError(f"At most {MAX_PARTS} parts can be made in one split.")

    out = []
    prev_end = -1.0
    for idx, (s, e, label) in enumerate(entries, 1):
        if idx > 1 and s < entries[idx - 2][0]:
            raise ValueError(f"Part {idx} ({fmt_ts(s)} – {fmt_ts(e)}) starts before Part {idx - 1}. Keep timeframes in order.")
        if prev_end > 0 and s < prev_end - 0.05:
            raise ValueError(
                f"Part {idx} ({fmt_ts(s)} – {fmt_ts(e)}) overlaps Part {idx - 1} (ends at {fmt_ts(prev_end)})."
            )
        prev_end = e
        out.append({
            "index": idx,
            "start": round(s, 2),
            "end": round(e, 2),
            "duration": round(e - s, 2),
            "label": label or f"Part {idx}",
        })
    return out


def every(duration: float, minutes: float, overlap: float = 0.0, lo: float = 0.0, hi: float | None = None,
          words: list[dict] | None = None, cut_times: list[float] | None = None) -> list[dict]:
    """Split `[lo, hi]` (default `[0, duration]`) into consecutive parts of `minutes` length."""
    dur = float(duration or 0.0)
    start0 = max(0.0, float(lo or 0.0))
    end0 = min(dur, float(hi)) if (hi and dur > 0) else (float(hi) if hi else dur)
    if end0 - start0 < 3.0:
        raise ValueError("The video (or chosen range) must be at least 3 seconds long to split.")
    step = float(minutes or 0.0) * 60.0
    if step < 5.0:
        raise ValueError("Split interval must be at least 5 seconds (0.1 minutes).")
    ov = max(0.0, min(step * 0.25, float(overlap or 0.0)))

    raw_bounds = []
    cur = start0
    while cur < end0 - 0.05 and len(raw_bounds) < MAX_PARTS:
        nxt = min(end0, cur + step)
        # Merge a tiny remainder (< 25% of step) into the last part so the final clip isn't a 4-second stub
        if end0 - nxt > 0 and (end0 - nxt) < step * 0.25:
            nxt = end0
        raw_bounds.append((cur, nxt))
        if nxt >= end0 - 0.05:
            break
        cur = nxt - ov

    stops = brain.sentence_ends(words) if words else []
    parts = []
    for idx, (a, b) in enumerate(raw_bounds, 1):
        sa, sb = a, b
        if idx > 1 and ov == 0.0 and parts:
            sa = parts[-1]["end"]
        if sb < end0 - 0.1 and ov == 0.0:
            if stops:
                near = [x for x in stops if abs(x - sb) <= min(4.0, step * 0.15)]
                if near:
                    sb = min(near, key=lambda x: abs(x - sb))
            if cut_times:
                sb = scenes.snap(sb, cut_times, window=min(1.5, step * 0.1), side="end")
        sb = max(sa + 2.0, min(end0, sb))
        parts.append({
            "index": idx,
            "start": round(sa, 2),
            "end": round(sb, 2),
            "duration": round(sb - sa, 2),
            "label": f"Part {idx}",
        })
    return parts


def _seek_pair(start_sec: float) -> tuple[list[str], list[str]]:
    """Two-stage fast + frame-accurate seek: coarse keyframe jump 3s before `start_sec` (before `-i`),
    followed by exact frame decode `rem` seconds (after `-i`)."""
    s = max(0.0, float(start_sec))
    pre = max(0.0, round(s - 3.0, 3))
    rem = round(s - pre, 3)
    before = ["-ss", f"{pre:.3f}"] if pre > 0 else []
    after = ["-ss", f"{rem:.3f}"] if rem > 0 else []
    return before, after


def _has_audio_stream(src: Path) -> bool:
    try:
        out = media.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(src)],
            timeout=20,
        )
        return bool(out.strip())
    except Exception:  # noqa: BLE001
        return True


def render_part(src: Path, out_dir: Path, name: str, part: dict, total_parts: int,
                opts: dict, words: list[dict], src_w: int, src_h: int, movie_title: str = "") -> dict:
    """Render one movie split part via either fast original-frame GPU cut (`fast_copy`) or full styled GPU encode."""
    out_dir.mkdir(parents=True, exist_ok=True)
    a, b = float(part["start"]), float(part["end"])
    dur = max(0.5, b - a)
    idx = int(part["index"])
    label = part.get("label") or f"Part {idx}"
    title = f"{movie_title} — {label}".strip(" —") if movie_title and label == f"Part {idx}" else (label or f"Part {idx}")

    if opts.get("fast_copy"):
        mp4 = out_dir / f"{name}.mp4"
        jpg = out_dir / f"{name}.jpg"
        pre_ss, post_ss = _seek_pair(a)
        # Frame-exact GPU cut at original resolution (avoids 5-10s keyframe drift of raw `-c copy`)
        render.encode(
            ["ffmpeg", "-y", "-v", "error", *pre_ss, "-i", str(src), *post_ss, "-t", f"{dur:.3f}",
             "-map", "0:v:0", "-map", "0:a:0?"],
            ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"],
            str(mp4),
            timeout=1800,
        )
        cov_t = min(1.0, dur / 2.0)
        media.run(
            ["ffmpeg", "-y", "-v", "error", "-ss", f"{cov_t:.2f}", "-i", str(mp4),
             "-frames:v", "1", "-q:v", "3", str(jpg)],
            timeout=60,
        )
        return {"file": f"{name}.mp4", "cover": f"{name}.jpg", "title": title[:100]}

    aspect = opts.get("aspect") if opts.get("aspect") in FRAME_OF else (
        (opts.get("aspects") or ["9:16"])[0] if isinstance(opts.get("aspects"), list) and opts.get("aspects") else "9:16"
    )
    frame = FRAME_OF.get(aspect, (1080, 1920))
    bg_id = opts.get("bg") or ""
    layout = "bgsplit" if (bg_id and aspect == "9:16") else opts.get("layout", "blur")
    look = opts.get("look")
    if isinstance(look, dict) and layout == "bgsplit":
        look = {**look, "layout": "bgsplit"}
    badge = f"Part {idx}/{total_parts}" if opts.get("part_badge", True) else ""
    hook = opts.get("hook_text") or (label if label != f"Part {idx}" else "")
    clip_spec = {
        "start": a,
        "end": b,
        "hook": hook,
        "title": title[:100],
        "description": opts.get("description_text") or "",
        "style": opts.get("style", "bounce"),
        "layout": layout,
        "look": look,
        "captions": opts.get("captions", True),
        "bg_video": bg_id if aspect == "9:16" else "",
        "bg_ratio": opts.get("bg_ratio", 58),
        "part_badge": badge,
        "bgm": opts.get("bgm", ""),
        "bgm_vol": int(opts.get("bgm_vol") or 16),
        "sfx": bool(opts.get("sfx")),
        "punch_zoom": bool(opts.get("punch_zoom")),
        "highlight_words": [],
    }
    near = [w for w in (words or []) if a - 0.5 <= w["s"] <= b + 0.5]
    near = roman.words(near) if near else []
    got = render.render_clip(src, out_dir, name, clip_spec, near, src_w, src_h, frame=frame)
    return {**got, "title": title[:100]}


def remap_scene_words(words: list[dict], segments: list[dict], xfade_dur: float = XFADE_DUR) -> tuple[list[dict], list[tuple[float, float]], float]:
    """Map source `words` onto the stitched timeline accounting for `xfade_dur` overlaps between consecutive scenes.
    Returns `(stitched_words, scene_timeline_windows, total_stitched_duration)`."""
    timeline: list[tuple[float, float]] = []
    cur = 0.0
    for i, seg in enumerate(segments):
        sdur = max(0.5, float(seg["end"]) - float(seg["start"]))
        if i > 0 and len(segments) > 1:
            ov = min(xfade_dur, sdur * 0.3)
            cur = max(0.0, cur - ov)
        timeline.append((round(cur, 3), round(cur + sdur, 3)))
        cur += sdur

    total_dur = round(max(0.5, cur), 2)
    if not words:
        return [], timeline, total_dur

    remapped = []
    for seg, (dst0, dst1) in zip(segments, timeline):
        s0, e0 = float(seg["start"]), float(seg["end"])
        for w in words:
            ws, we = float(w["s"]), float(w["e"])
            mid = (ws + we) / 2.0
            if s0 + 0.05 <= mid <= e0 - 0.05:
                ns = dst0 + max(0.0, ws - s0)
                ne = min(dst1, dst0 + max(ws - s0 + 0.06, we - s0))
                remapped.append(dict(w, s=round(ns, 2), e=round(ne, 2)))
    remapped.sort(key=lambda w: (w["s"], w["e"]))
    return remapped, timeline, total_dur


def _seg_visual_filter(aspect: str, fw: int, fh: int, layout: str) -> str:
    fps = config.OUT_FPS
    if aspect == "16:9":
        return (
            f"[0:v]fps={fps},format=yuv420p,"
            f"scale={fw}:{fh}:force_original_aspect_ratio=decrease,"
            f"pad={fw}:{fh}:(ow-iw)/2:(oh-ih)/2:black,setsar=1[vout]"
        )
    if layout in ("crop", "bgsplit"):
        return f"[0:v]fps={fps},format=yuv420p,scale={fw}:{fh}:force_original_aspect_ratio=increase,crop={fw}:{fh},setsar=1[vout]"
    fg_h = min(fh, max(2, (int(round(fw * 9 / 16)) // 2) * 2))
    return (
        f"[0:v]fps={fps},split=2[a][b];"
        f"[a]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=6:2,"
        f"scale={fw}:{fh},eq=brightness=-0.14:saturation=1.15[bg];"
        f"[b]scale={fw}:{fg_h}:force_original_aspect_ratio=increase,crop={fw}:{fg_h}[fg];"
        f"[bg][fg]overlay=0:(H-h)/2,format=yuv420p,setsar=1[vout]"
    )


def stitch(src: Path, segments: list[dict], out_dir: Path, name: str, aspect: str,
           opts: dict, words: list[dict], src_w: int, src_h: int,
           story_meta: dict | None = None, voice_mode: bool = False) -> dict:
    """Stitch ordered `segments` (`[{'start','end','narration','why'}]`) into a single `9:16` or `16:9` MP4 with
    0.35s crossfades, optional top/bottom background video, captions, and (when `voice_mode=True`) neural narration."""
    if not segments:
        raise ValueError("No scenes were selected to stitch.")
    out_dir.mkdir(parents=True, exist_ok=True)
    story_meta = story_meta or {}
    aspect = aspect if aspect in FRAME_OF else "9:16"
    fw, fh = FRAME_OF[aspect]
    bg_id = (opts.get("bg") or "") if aspect == "9:16" else ""
    bg_path = background.resolve_background(bg_id) if bg_id else None
    if opts.get("layout") == "bgsplit" and aspect == "9:16" and not bg_path:
        bg_path = background.resolve_background("neon")
    use_bg = bg_path is not None and aspect == "9:16"

    work = Path(tempfile.mkdtemp(prefix="pkmv"))
    try:
        # 1. Normalize each scene to uniform resolution, FPS, pixel format, and 48 kHz stereo audio
        seg_files: list[tuple[Path, float]] = []
        seg_w, seg_h = (fw, background.seam_y(fh, opts.get("bg_ratio", 58))) if use_bg else (fw, fh)
        v_graph = (
            f"[0:v]fps={config.OUT_FPS},format=yuv420p,"
            f"scale={seg_w}:{seg_h}:force_original_aspect_ratio=increase,crop={seg_w}:{seg_h},setsar=1[vout]"
            if use_bg else _seg_visual_filter(aspect, fw, fh, opts.get("layout", "blur"))
        )
        has_aud = _has_audio_stream(src)
        for idx, seg in enumerate(segments):
            s0, e0 = float(seg["start"]), float(seg["end"])
            sdur = max(0.6, e0 - s0)
            seg_mp4 = work / f"seg_{idx:03d}.mp4"
            v_trim_graph = v_graph.replace("[0:v]", f"[0:v]trim=0:{sdur:.3f},setpts=PTS-STARTPTS,", 1)
            if has_aud:
                in_args = ["-accurate_seek", "-ss", f"{s0:.3f}", "-t", f"{sdur:.3f}", "-i", str(src)]
                a_graph = f";[0:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,atrim=0:{sdur:.3f},asetpts=PTS-STARTPTS[aout]"
            else:
                in_args = ["-accurate_seek", "-ss", f"{s0:.3f}", "-t", f"{sdur:.3f}", "-i", str(src),
                           "-f", "lavfi", "-t", f"{sdur:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
                a_graph = f";[1:a:0]aformat=sample_fmts=fltp:channel_layouts=stereo,atrim=0:{sdur:.3f},asetpts=PTS-STARTPTS[aout]"
            render.encode(
                ["ffmpeg", "-y", "-v", "error", *in_args,
                 "-filter_complex", v_trim_graph + a_graph,
                 "-map", "[vout]", "-map", "[aout]"],
                ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"],
                str(seg_mp4),
                timeout=600,
            )
            seg_files.append((seg_mp4, sdur))

        # 2. Join normalized scenes with 0.35s xfade + acrossfade into joined_raw.mp4
        remapped_words, timeline, est_dur = remap_scene_words(words, segments, xfade_dur=XFADE_DUR if len(seg_files) > 1 else 0.0)
        joined_mp4 = work / "joined.mp4"
        if len(seg_files) == 1:
            shutil.copyfile(seg_files[0][0], joined_mp4)
            total_dur = seg_files[0][1]
        else:
            inputs = []
            for p, _ in seg_files:
                inputs += ["-i", str(p)]
            fc_parts = []
            cur_offset = seg_files[0][1]
            v_prev, a_prev = "0:v", "0:a"
            for i in range(1, len(seg_files)):
                sdur = seg_files[i][1]
                ov = min(XFADE_DUR, sdur * 0.3, cur_offset * 0.45)
                offset = max(0.05, cur_offset - ov)
                v_out = "vj" if i == len(seg_files) - 1 else f"vx{i}"
                a_out = "aj" if i == len(seg_files) - 1 else f"ax{i}"
                fc_parts.append(f"[{v_prev}][{i}:v]xfade=transition=fade:duration={ov:.3f}:offset={offset:.3f}[{v_out}]")
                fc_parts.append(f"[{a_prev}][{i}:a]acrossfade=d={ov:.3f}:c1=tri:c2=tri[{a_out}]")
                v_prev, a_prev = v_out, a_out
                cur_offset = offset + sdur
            total_dur = round(cur_offset, 2)
            render.encode(
                ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(fc_parts),
                 "-map", "[vj]", "-map", "[aj]"],
                ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"],
                str(joined_mp4),
                timeout=1200,
            )

        # 3. Optional neural narration track (Recap mode)
        nar_wav, nar_words = (None, [])
        if voice_mode:
            nar_wav, nar_words = narrate.build_track(
                segments, timeline, total_dur, voice=opts.get("voice") or narrate.DEFAULT_VOICE, work=work
            )

        # 4. Build ASS captions + hook + final composite (optional bgsplit + audio ducking/BGM)
        cap_words = nar_words if (voice_mode and nar_words) else roman.words(remapped_words)
        show_caps = opts.get("captions", True) is not False
        look = templates.clean_look(opts.get("look")) if isinstance(opts.get("look"), dict) else templates.legacy(
            opts.get("style", "bounce"), "bgsplit" if use_bg else opts.get("layout", "blur")
        )
        if aspect == "16:9":
            hook_y = int(fh * 0.14)
            cap_y = int(fh * 0.84)
            cap_cfg = {**look["cap"], "size": max(56, int(look["cap"]["size"] * 0.68))}
            hook_cfg = {**look["hook"], "size": max(48, int(look["hook"].get("size", 96) * 0.72))}
        elif use_bg:
            cap_y = background.seam_y(fh, opts.get("bg_ratio", 58))
            hook_y = max(180, int(cap_y * 0.22))
            cap_cfg, hook_cfg = look["cap"], look["hook"]
        else:
            _, _, hook_y, cap_y = render.geometry(src_w, src_h, look["layout"], frame=(fw, fh))
            cap_cfg, hook_cfg = look["cap"], look["hook"]

        hook_text = opts.get("hook_text") or story_meta.get("hook") or ""
        ass = render.build_ass(
            cap_words if show_caps else [], 0.0, total_dur, hook_text, cap_cfg,
            story_meta.get("highlight_words") or [], hook_y, cap_y,
            show_hook=bool(hook_text and look["hook"]["show"]), hook_look=hook_cfg, frame=(fw, fh),
        )
        (work / f"{name}.ass").write_text(ass, encoding="utf-8")
        (work / "f").mkdir(exist_ok=True)
        for f in config.FONTS_DIR.glob("*.ttf"):
            shutil.copyfile(f, work / "f" / f.name)

        more = []
        n = 1
        fc_final = []
        if use_bg and bg_path:
            off = background.random_offset(bg_path, float(segments[0]["start"]))
            more += ["-stream_loop", "-1", "-ss", f"{off:.2f}", "-i", str(bg_path)]
            bg_in = n
            n += 1
            bot_h = max(2, fh - seg_h)
            fc_final.append(
                f"[{bg_in}:v]fps={config.OUT_FPS},format=yuv420p,"
                f"scale={fw}:{bot_h}:force_original_aspect_ratio=increase,crop={fw}:{bot_h},setsar=1[vbot]"
            )
            fc_final.append(f"[0:v][vbot]vstack=inputs=2,setsar=1,ass={name}.ass:fontsdir=f[vfinal]")
        else:
            fc_final.append(f"[0:v]ass={name}.ass:fontsdir=f[vfinal]")

        if nar_wav and nar_wav.is_file():
            a_in, a_fc, a_map, n = narrate.duck_mix_args(
                nar_wav, total_dur, "0:a:0", bgm_id=opts.get("bgm", ""), bgm_vol=int(opts.get("bgm_vol") or 14),
                next_input_idx=n,
            )
            more += a_in
            fc_final.append(a_fc)
            audio_args = ["-map", a_map, "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
        else:
            a_in, a_fc, a_map, n = audio_fx.build_audio_mix(
                total_dur, opts.get("bgm", ""), int(opts.get("bgm_vol") or 16), bool(opts.get("sfx")), [], n
            )
            if a_fc:
                more += a_in
                fc_final.append(a_fc)
                audio_args = ["-map", a_map, "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
            else:
                audio_args = ["-map", "0:a:0", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]

        render.encode(
            ["ffmpeg", "-y", "-v", "error", "-t", f"{total_dur:.2f}", "-i", str(joined_mp4), *more,
             "-filter_complex", ";".join(fc_final), "-map", "[vfinal]", *audio_args],
            ["-movflags", "+faststart"],
            f"{name}.mp4",
            cwd=work,
            timeout=1800,
        )
        cov_t = min(1.2, total_dur / 2.0)
        media.run(
            ["ffmpeg", "-y", "-v", "error", "-ss", f"{cov_t:.2f}", "-i", f"{name}.mp4",
             "-frames:v", "1", "-q:v", "3", f"{name}.jpg"],
            cwd=work,
        )
        for ext in ("mp4", "jpg", "ass"):
            shutil.move(str(work / f"{name}.{ext}"), str(out_dir / f"{name}.{ext}"))
        return {
            "file": f"{name}.mp4",
            "cover": f"{name}.jpg",
            "duration": round(total_dur, 2),
            "aspect": aspect,
            "narrated": bool(nar_wav),
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)
