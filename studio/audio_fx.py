"""Background music library, whoosh/pop sound effects, and automatic voice-ducked FFmpeg audio mixing.

Includes 4 royalty-free built-in tracks synthesized once with NumPy (warm Lo-Fi pad, upbeat creator pulse, deep
cinematic drone, hype bass drive — zero external downloads, zero copyright claims), plus user-uploaded `.mp3`/`.wav`/
`.m4a` tracks, plus studio `whoosh` and `pop` SFX cues.

When mixed with a clip's voice (`audio_graph`), FFmpeg's `sidechaincompress` automatically ducks the background music
underneath the speaker whenever they talk and lets it breathe gently in pauses.
"""
import math
import re
import shutil
import wave
from pathlib import Path

import numpy as np

from . import config

SR = 44100
BUILTIN_TRACKS = {
    "chill": ("Lo-Fi Warm Pad", "Warm Rhodes chords & gentle pulse (podcasts / talking-head)"),
    "upbeat": ("Creator Pluck", "Bright rhythmic synth groove (vlogs / tutorials / tips)"),
    "cinematic": ("Deep Story Drone", "Atmospheric fifths & warm sub (storytelling / finance)"),
    "hype": ("Hype Bass Drive", "Energetic tempo pulse (gaming / sports / reactions)"),
}
ALLOWED_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}


def audio_dir() -> Path:
    d = config.DATA_DIR / "audio"
    d.mkdir(parents=True, exist_ok=True)
    return d


def custom_dir() -> Path:
    d = audio_dir() / "custom"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write_wav(path: Path, samples: np.ndarray, sr: int = SR) -> Path:
    """Write stereo or mono float32 `[-1, 1]` samples to 16-bit PCM WAV atomically."""
    pcm = np.clip(samples * 32767.0, -32768, 32767).astype("<i2")
    ch = 2 if pcm.ndim == 2 else 1
    tmp = path.with_suffix(".tmp.wav")
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(ch)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    tmp.replace(path)
    return path


def _synth_track(kind: str) -> np.ndarray:
    """Synthesize a seamless 16-second stereo music loop in float32 `[-1, 1]`."""
    dur = 16.0
    n = int(SR * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    two_pi = np.float32(2.0 * math.pi)
    left = np.zeros(n, dtype=np.float32)
    right = np.zeros(n, dtype=np.float32)

    if kind == "chill":
        # 4-bar warm major-7th / minor-7th progression (Fmaj7 -> Em7 -> Dm7 -> Cmaj7)
        chords = [(174.61, 220.00, 261.63, 329.63), (164.81, 196.00, 246.94, 293.66),
                  (146.83, 174.61, 220.00, 261.63), (130.81, 164.81, 196.00, 246.94)]
        bar = n // 4
        for i, freqs in enumerate(chords):
            sl = slice(i * bar, (i + 1) * bar)
            tb = t[sl] - t[i * bar]
            env = np.minimum(1.0, tb / 0.18) * np.exp(-tb * 0.28)
            for j, f in enumerate(freqs):
                w_l = np.sin(two_pi * f * tb + j * 0.3) * env * 0.16
                w_r = np.sin(two_pi * (f * 1.002) * tb + j * 0.5) * env * 0.16
                left[sl] += w_l
                right[sl] += w_r
        pulse = 0.85 + 0.15 * np.sin(two_pi * 1.5 * t)
        left *= pulse
        right *= pulse
    elif kind == "upbeat":
        # 120 BPM pluck arpeggio
        notes = [261.63, 329.63, 392.00, 523.25, 220.00, 261.63, 329.63, 440.00,
                 174.61, 220.00, 261.63, 349.23, 196.00, 246.94, 293.66, 392.00]
        step = int(SR * 0.25)
        for idx in range(n // step):
            a = idx * step
            b = min(n, a + step)
            ts = t[a:b] - t[a]
            f = notes[idx % len(notes)]
            env = np.exp(-ts * 11.0) * np.minimum(1.0, ts / 0.008)
            sig = (np.sin(two_pi * f * ts) + 0.35 * np.sin(two_pi * 2 * f * ts)) * env * 0.26
            bass = np.sin(two_pi * (f * 0.25) * ts) * np.exp(-ts * 4.5) * 0.22 if idx % 2 == 0 else 0.0
            left[a:b] += sig * (1.0 if idx % 2 == 0 else 0.75) + bass
            right[a:b] += sig * (0.75 if idx % 2 == 0 else 1.0) + bass
    elif kind == "cinematic":
        # Deep A1/E2 drone + slow swelling harmonic shimmer
        for f, amp in ((55.0, 0.28), (82.41, 0.20), (110.0, 0.16), (164.81, 0.11), (220.0, 0.08)):
            lfo = 0.65 + 0.35 * np.sin(two_pi * (0.125 if f < 100 else 0.25) * t + f * 0.01)
            left += np.sin(two_pi * f * t) * lfo * amp
            right += np.sin(two_pi * (f * 1.0015) * t + 0.4) * lfo * amp
    else:  # hype
        # 128 BPM punchy sub kick + synth stab
        beat = int(SR * (60.0 / 128.0))
        stabs = [146.83, 146.83, 174.61, 196.00, 146.83, 146.83, 220.00, 196.00]
        for idx in range(n // beat):
            a = idx * beat
            b = min(n, a + beat)
            ts = t[a:b] - t[a]
            # Kick pitch drop 130 Hz -> 48 Hz
            kick_phase = two_pi * (48.0 * ts + 82.0 * (1.0 - np.exp(-ts * 28.0)) / 28.0)
            kick = np.sin(kick_phase) * np.exp(-ts * 9.0) * 0.38
            f = stabs[idx % len(stabs)]
            stab = np.tanh((np.sin(two_pi * f * ts) + 0.5 * np.sin(two_pi * 1.5 * f * ts)) * 1.6) * np.exp(-ts * 7.5) * 0.18
            left[a:b] += kick + stab
            right[a:b] += kick + stab * 0.92

    # Smooth 0.15s loop cross-edges so `-stream_loop -1` has zero seam click
    fade = int(SR * 0.15)
    ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
    left[:fade] *= ramp
    right[:fade] *= ramp
    left[-fade:] *= ramp[::-1]
    right[-fade:] *= ramp[::-1]
    return np.stack([left, right], axis=1)


def ensure_sfx() -> dict[str, Path]:
    """Ensure `whoosh.wav` and `pop.wav` exist on disk and return their paths."""
    d = audio_dir() / "sfx"
    d.mkdir(parents=True, exist_ok=True)
    whoosh_p = d / "whoosh.wav"
    pop_p = d / "pop.wav"
    if not whoosh_p.is_file():
        n = int(SR * 0.34)
        t = np.linspace(0.0, 0.34, n, endpoint=False, dtype=np.float32)
        rng = np.random.default_rng(42)
        noise = rng.standard_normal(n).astype(np.float32)
        # Moving bandpass-like sweep + bell envelope
        sweep = np.sin(2.0 * math.pi * (180.0 * t + 1400.0 * (t ** 2)))
        bell = np.sin(math.pi * (t / 0.34)) ** 1.8
        # Smooth low-pass via short moving average
        kernel = np.ones(18, dtype=np.float32) / 18.0
        shaped = np.convolve(noise, kernel, mode="same") * 0.55 + sweep * 0.25
        sig = np.clip(shaped * bell * 0.55, -0.95, 0.95)
        _write_wav(whoosh_p, np.stack([sig, sig * 0.92], axis=1))
    if not pop_p.is_file():
        n = int(SR * 0.11)
        t = np.linspace(0.0, 0.11, n, endpoint=False, dtype=np.float32)
        phase = 2.0 * math.pi * (95.0 * t + 320.0 * (1.0 - np.exp(-t * 55.0)) / 55.0)
        sig = np.sin(phase) * np.exp(-t * 36.0) * 0.65
        _write_wav(pop_p, np.stack([sig, sig], axis=1))
    return {"whoosh": whoosh_p, "pop": pop_p}


def track_path(track_id: str) -> Path | None:
    """Resolve `track_id` (`chill`, `upbeat`, `cinematic`, `hype`, or `custom:<filename>`) to an audio file."""
    tid = (track_id or "").strip()
    if not tid or tid == "none":
        return None
    if tid in BUILTIN_TRACKS:
        p = audio_dir() / f"bgm_{tid}.wav"
        if not p.is_file():
            _write_wav(p, _synth_track(tid))
        return p
    clean = re.sub(r"[^\w.\-]", "", tid.replace("custom:", ""))
    cand = custom_dir() / clean
    return cand if cand.is_file() and cand.suffix.lower() in ALLOWED_EXT else None


def list_tracks() -> list[dict]:
    items = [{"id": k, "name": v[0], "note": v[1], "builtin": True} for k, v in BUILTIN_TRACKS.items()]
    for f in sorted(custom_dir().iterdir()):
        if f.is_file() and f.suffix.lower() in ALLOWED_EXT:
            items.append({"id": f.name, "name": f.stem.replace("_", " "), "note": "Uploaded track", "builtin": False})
    return items


def save_custom_track(filename: str, data: bytes) -> dict:
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXT:
        raise ValueError("Upload an audio file (.mp3, .wav, .m4a, .aac or .ogg).")
    if len(data) < 500 or len(data) > 40 * 1024 * 1024:
        raise ValueError("Audio tracks must be under 40 MB.")
    stem = re.sub(r"[^\w\-]+", "_", Path(filename).stem).strip("_")[:40] or "track"
    dest = custom_dir() / f"{stem}{ext}"
    tmp = dest.with_suffix(ext + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return {"id": dest.name, "name": stem.replace("_", " "), "tracks": list_tracks()}


def delete_custom_track(track_id: str) -> list[dict]:
    clean = re.sub(r"[^\w.\-]", "", str(track_id or ""))
    if clean in BUILTIN_TRACKS or not clean:
        raise ValueError("Built-in tracks cannot be deleted.")
    (custom_dir() / clean).unlink(missing_ok=True)
    return list_tracks()


def build_audio_mix(dur: float, bgm_id: str = "", bgm_vol: int = 16, use_sfx: bool = False,
                    sfx_times: list[tuple[float, str]] = None, next_input_idx: int = 1) -> tuple[list[str], str, str, int]:
    """Build extra FFmpeg input args and filter_complex audio chain with voice-ducked BGM + whoosh/pop SFX.
    Returns `(extra_inputs, audio_filter_chain, audio_map_spec, updated_next_input_idx)`.
    When neither BGM nor SFX is active, returns `([], '', '0:a:0', next_input_idx)` so standard `-af loudnorm` runs."""
    bgm = track_path(bgm_id)
    sfx_files = ensure_sfx() if use_sfx else {}
    cues = []
    if use_sfx and dur >= 2.0:
        cues.append((0.06, "whoosh"))
        for ts, kind in (sfx_times or [])[:5]:
            if 0.6 <= ts <= dur - 0.3 and kind in sfx_files:
                cues.append((round(ts, 2), kind))

    if not bgm and not cues:
        return [], "", "0:a:0", next_input_idx

    more = []
    n = next_input_idx
    chain = [f"[0:a:0]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[voice]"]
    mix_labels = []

    if bgm:
        vol = max(0.03, min(0.55, float(bgm_vol or 16) / 100.0))
        fade_out = max(0.0, dur - 0.8)
        more += ["-stream_loop", "-1", "-i", str(bgm)]
        bgm_in = n
        n += 1
        chain.append("[voice]asplit=2[vmain][vsc]")
        chain.append(f"[{bgm_in}:a]atrim=0:{dur:.2f},asetpts=PTS-STARTPTS,aresample=48000,"
                     f"aformat=sample_fmts=fltp:channel_layouts=stereo,volume={vol:.3f},"
                     f"afade=t=in:st=0:d=0.35,afade=t=out:st={fade_out:.2f}:d=0.8[bgm0]")
        chain.append("[bgm0][vsc]sidechaincompress=threshold=0.025:ratio=6:attack=25:release=380[bgm]")
        mix_labels = ["[vmain]", "[bgm]"]
    else:
        mix_labels = ["[voice]"]

    for i, (ts, kind) in enumerate(cues):
        more += ["-i", str(sfx_files[kind])]
        sfx_in = n
        n += 1
        ms = max(0, int(round(ts * 1000)))
        gain = 0.32 if kind == "whoosh" else 0.28
        chain.append(f"[{sfx_in}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                     f"volume={gain:.2f},adelay={ms}|{ms}[sfx{i}]")
        mix_labels.append(f"[sfx{i}]")

    if len(mix_labels) == 1:
        return more, ";".join(chain), "[voice]", n
    chain.append("".join(mix_labels) + f"amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0,"
                 f"alimiter=limit=0.95[aout]")
    return more, ";".join(chain), "[aout]", n
