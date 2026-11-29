"""AI Movie Recap neural voiceover synthesis, scene-aligned track builder, and sidechain audio ducking.

Primary engine: `edge-tts` (free Microsoft neural voices, natural storyteller cadence, no API key required).
Offline fallbacks:
1. macOS `say` (`say -o line.aiff`)
2. Windows SAPI (`System.Speech.Synthesis.SpeechSynthesizer` via PowerShell)
3. Synthesized soft cadence tone if neither internet nor system TTS is reachable (e.g. headless Linux container).
"""
import asyncio
import importlib.util
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

from . import audio_fx, media
from .media import NO_WINDOW

VOICES = {
    "en-US-GuyNeural": "Guy (US Male · Recap)",
    "en-US-ChristopherNeural": "Christopher (US Deep Male)",
    "en-US-JennyNeural": "Jenny (US Female)",
    "en-US-AriaNeural": "Aria (US Expressive Female)",
    "en-GB-RyanNeural": "Ryan (UK Male)",
    "en-GB-SoniaNeural": "Sonia (UK Female)",
    "en-AU-WilliamNeural": "William (AU Male)",
}
DEFAULT_VOICE = "en-US-GuyNeural"


def edge_available() -> bool:
    return importlib.util.find_spec("edge_tts") is not None


def clean_voice(voice: str | None) -> str:
    v = str(voice or "").strip()
    return v if v in VOICES else DEFAULT_VOICE


def voices_public() -> dict:
    return {
        "voices": [{"id": k, "name": v} for k, v in VOICES.items()],
        "default": DEFAULT_VOICE,
        "neural": edge_available(),
    }


def _to_wav48(src_audio: Path, out_wav: Path) -> bool:
    try:
        media.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(src_audio),
             "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(out_wav)],
            timeout=60,
        )
        return out_wav.is_file() and out_wav.stat().st_size > 1000
    except Exception:  # noqa: BLE001
        return False


def _speak_edge(text: str, mp3_path: Path, voice: str) -> bool:
    if not edge_available():
        return False
    try:
        import edge_tts  # type: ignore[import-not-found]

        async def _run():
            comm = edge_tts.Communicate(text, voice)
            await comm.save(str(mp3_path))

        asyncio.run(_run())
        return mp3_path.is_file() and mp3_path.stat().st_size > 400
    except Exception:  # noqa: BLE001
        return False


def _speak_system(text: str, tmp_dir: Path, out_wav: Path) -> bool:
    if sys.platform == "darwin" and shutil.which("say"):
        aiff = tmp_dir / "sys_tts.aiff"
        r = subprocess.run(["say", "-o", str(aiff), "--", text], capture_output=True, timeout=60)
        if r.returncode == 0 and aiff.is_file():
            return _to_wav48(aiff, out_wav)
    if os.name == "nt":
        raw_wav = tmp_dir / "sapi.wav"
        ps = (
            "Add-Type -AssemblyName System.Speech;"
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            "$s.SetOutputToWaveFile($env:PC_TTS_OUT);"
            "$s.Speak($env:PC_TTS_TEXT);"
            "$s.Dispose()"
        )
        env = {**os.environ, "PC_TTS_OUT": str(raw_wav), "PC_TTS_TEXT": text}
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            env=env, capture_output=True, timeout=60, creationflags=NO_WINDOW,
        )
        if r.returncode == 0 and raw_wav.is_file():
            return _to_wav48(raw_wav, out_wav)
    return False


def _speak_synth_fallback(text: str, out_wav: Path) -> Path:
    """Last-resort offline cadence generator so headless CI / air-gapped Linux still produces valid narration audio."""
    words = max(1, len(text.split()))
    dur = max(0.8, min(20.0, words / 2.8))
    sr = 48000
    n = int(sr * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    env = 0.5 + 0.5 * np.sin(2.0 * math.pi * 3.2 * t)
    sig = (np.sin(2.0 * math.pi * 190.0 * t) * 0.18 + np.sin(2.0 * math.pi * 380.0 * t) * 0.08) * env
    fade = min(int(sr * 0.05), n // 4)
    if fade > 0:
        sig[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
        sig[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
    sf.write(str(out_wav), np.stack([sig, sig], axis=1), sr, subtype="PCM_16")
    return out_wav


def speak(text: str, out_wav: Path, voice: str = DEFAULT_VOICE) -> Path:
    """Synthesize `text` into a 48 kHz stereo PCM WAV at `out_wav`."""
    cleaned = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f<>]+", " ", str(text or ""))).strip()[:900]
    if not cleaned:
        cleaned = "Watch what happens next."
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    v = clean_voice(voice)
    mp3 = out_wav.with_suffix(".tts.mp3")
    try:
        if _speak_edge(cleaned, mp3, v) and _to_wav48(mp3, out_wav):
            return out_wav
    finally:
        mp3.unlink(missing_ok=True)
    if _speak_system(cleaned, out_wav.parent, out_wav):
        return out_wav
    return _speak_synth_fallback(cleaned, out_wav)


def _wav_duration(path: Path) -> float:
    try:
        info = sf.info(str(path))
        return float(info.duration)
    except Exception:  # noqa: BLE001
        return 0.0


def build_track(scenes: list[dict], timeline: list[tuple[float, float]], total_dur: float,
                voice: str, work: Path) -> tuple[Path | None, list[dict]]:
    """Generate per-scene voice lines aligned to `timeline` (`[(dst_start, dst_end), ...]`).
    Returns `(narration_wav_path_or_None, narrator_words_for_captions)`."""
    sr = 48000
    total_samples = max(int(sr * max(0.5, total_dur)), sr)
    master = np.zeros((total_samples, 2), dtype=np.float32)
    nar_words: list[dict] = []
    any_spoken = False

    for idx, (sc, (t0, t1)) in enumerate(zip(scenes, timeline)):
        line = str(sc.get("narration") or "").strip()
        if not line:
            continue
        slot = max(0.6, t1 - t0 - 0.15)
        seg_wav = work / f"nar_{idx:03d}.wav"
        speak(line, seg_wav, voice=voice)
        dur = _wav_duration(seg_wav)
        if dur <= 0.05:
            continue
        # Speed up gently (up to 1.28x) if narration runs slightly longer than the visual scene slot
        if dur > slot and dur / slot <= 1.35:
            ratio = min(1.28, max(1.02, dur / slot))
            fast_wav = work / f"nar_{idx:03d}_fast.wav"
            try:
                media.run(
                    ["ffmpeg", "-y", "-v", "error", "-i", str(seg_wav),
                     "-af", f"atempo={ratio:.3f}", "-ar", "48000", "-ac", "2", str(fast_wav)],
                    timeout=30,
                )
                if fast_wav.is_file():
                    seg_wav = fast_wav
                    dur = _wav_duration(seg_wav)
            except Exception:  # noqa: BLE001
                pass

        samples, file_sr = sf.read(str(seg_wav), dtype="float32", always_2d=True)
        if file_sr != sr:
            continue
        if samples.shape[1] == 1:
            samples = np.repeat(samples, 2, axis=1)
        start_idx = min(total_samples - 1, max(0, int((t0 + 0.08) * sr)))
        avail = min(len(samples), total_samples - start_idx)
        if avail <= 0:
            continue
        master[start_idx: start_idx + avail] += samples[:avail, :2]
        actual_dur = avail / sr
        any_spoken = True

        # Distribute word timestamps proportionally across the spoken segment for synced recap captions
        tokens = [tok for tok in line.split(" ") if tok]
        if tokens:
            weights = [max(1, len(tok)) for tok in tokens]
            tw = float(sum(weights))
            cur = t0 + 0.08
            for tok, wt in zip(tokens, weights):
                span = actual_dur * (wt / tw)
                nar_words.append({"w": tok, "s": round(cur, 2), "e": round(cur + max(0.05, span - 0.01), 2)})
                cur += span

    if not any_spoken:
        return None, []
    master = np.clip(master, -0.98, 0.98)
    out_wav = work / "narration_master.wav"
    sf.write(str(out_wav), master, sr, subtype="PCM_16")
    return out_wav, nar_words


def duck_mix_args(voice_wav: Path, dur: float, movie_a_label: str, bgm_id: str = "", bgm_vol: int = 14,
                  next_input_idx: int = 1) -> tuple[list[str], str, str, int]:
    """Build FFmpeg extra inputs + filtergraph mixing `voice_wav` over ducked `movie_a_label` (+ optional BGM).
    Returns `(extra_inputs, filter_chain, out_audio_map, next_input_idx)`."""
    more = ["-i", str(voice_wav)]
    v_in = next_input_idx
    n = next_input_idx + 1

    chain = [
        f"[{v_in}:a]atrim=0:{dur:.2f},asetpts=PTS-STARTPTS,loudnorm=I=-14:TP=-1.5:LRA=9,"
        f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,asplit=2[nvoice][nsc]",
        f"[{movie_a_label}]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=0.52[mraw]",
        "[mraw][nsc]sidechaincompress=threshold=0.018:ratio=8:attack=18:release=420[mduck]",
    ]
    mix_inputs = ["[nvoice]", "[mduck]"]

    bgm = audio_fx.track_path(bgm_id)
    if bgm:
        vol = max(0.03, min(0.35, float(bgm_vol or 14) / 100.0))
        fade_out = max(0.0, dur - 0.8)
        more += ["-stream_loop", "-1", "-i", str(bgm)]
        b_in = n
        n += 1
        chain.append(
            f"[{b_in}:a]atrim=0:{dur:.2f},asetpts=PTS-STARTPTS,aresample=48000,"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo,volume={vol:.3f},"
            f"afade=t=in:st=0:d=0.4,afade=t=out:st={fade_out:.2f}:d=0.8[mbgm]"
        )
        mix_inputs.append("[mbgm]")

    chain.append(
        "".join(mix_inputs)
        + f"amix=inputs={len(mix_inputs)}:duration=first:dropout_transition=0:normalize=0,"
        + "alimiter=limit=0.95[aout]"
    )
    return more, ";".join(chain), "[aout]", n
