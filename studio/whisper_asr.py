"""Multilingual speech-to-text (99 spoken languages + auto-detect) with word-level timestamps.

English and Arabic keep PeakCut's ultra-fast sherpa-onnx transducer models by default. Every other language — Sinhala,
Tamil, Hindi, Spanish, French, German, Japanese, Korean, Chinese, Portuguese, Russian, Turkish, Indonesian, and 85+
more, plus `"auto"` language detection — runs locally through `faster-whisper` (CUDA float16 on NVIDIA RTX cards,
ARM64/x86 int8 on Mac and CPU), or `mlx-whisper` on Apple Silicon when installed.

Models live inside `config.MODELS_DIR / "whisper"` and unload after sitting idle so 8 GB Macs and 8 GB GPUs stay light.
"""
import os
import shutil
import sys
import threading
import time
from pathlib import Path

import numpy as np

from . import config

MODEL_NAME = (config.env("PEAKCUT_WHISPER_MODEL") or "small").strip()   # "tiny", "base", "small", "medium", "turbo", "large-v3-turbo"
MODEL_SIZES_MB = {"tiny": 75, "base": 145, "small": 465, "medium": 1500, "turbo": 810, "large-v3-turbo": 810, "large-v3": 1550}
IDLE_SECONDS = int(os.environ.get("PEAKCUT_ASR_IDLE_MINUTES", "15")) * 60

# Popular spoken languages shown at the top of the picker, followed by the full Whisper ISO-639-1 set.
POPULAR_LANGS = {
    "auto": "Auto-detect (99 languages)",
    "si": "Sinhala · සිංහල",
    "ta": "Tamil · தமிழ்",
    "hi": "Hindi · हिन्दी",
    "ur": "Urdu · اردو",
    "bn": "Bengali · বাংলা",
    "es": "Spanish · Español",
    "fr": "French · Français",
    "de": "German · Deutsch",
    "pt": "Portuguese · Português",
    "it": "Italian · Italiano",
    "ru": "Russian · Русский",
    "ja": "Japanese · 日本語",
    "ko": "Korean · 한국어",
    "zh": "Chinese · 中文",
    "tr": "Turkish · Türkçe",
    "id": "Indonesian · Bahasa Indonesia",
    "ms": "Malay · Bahasa Melayu",
    "tl": "Tagalog / Filipino",
    "vi": "Vietnamese · Tiếng Việt",
    "th": "Thai · ไทย",
    "nl": "Dutch · Nederlands",
    "pl": "Polish · Polski",
    "uk": "Ukrainian · Українська",
    "sv": "Swedish · Svenska",
    "ro": "Romanian · Română",
    "el": "Greek · Ελληνικά",
    "cs": "Czech · Čeština",
    "hu": "Hungarian · Magyar",
    "fa": "Persian · فارسی",
    "he": "Hebrew · עברית",
}

# Full set of ISO codes Whisper supports (excludes made-up codes like "xx").
WHISPER_CODES = set(POPULAR_LANGS) | {
    "af", "am", "as", "az", "ba", "be", "bg", "bo", "br", "bs", "ca", "cy", "da", "et", "eu", "fi", "fo",
    "gl", "gu", "ha", "haw", "hr", "ht", "hy", "is", "jw", "ka", "kk", "km", "kn", "la", "lb", "ln", "lo",
    "lt", "lv", "mg", "mi", "mk", "ml", "mn", "mr", "mt", "my", "ne", "nn", "no", "oc", "pa", "ps", "sa",
    "sd", "sk", "sl", "sn", "so", "sq", "sr", "su", "sw", "te", "tg", "tk", "tt", "uz", "yi", "yo", "yue",
}

_lock = threading.Lock()
_dl_lock = threading.Lock()
_holder = {"model": None, "backend": "", "device": "", "used": 0.0, "busy": 0}
state = {"doing": False, "percent": 0, "error": ""}


def cache_dir(create: bool = False) -> Path:
    d = config.MODELS_DIR / "whisper"
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def known(lang) -> bool:
    """Is `lang` a valid Whisper language code (excluding 'en'/'ar' which use sherpa-onnx)?"""
    if not isinstance(lang, str):
        return False
    code = lang.strip().lower()
    return code in WHISPER_CODES and code not in ("en", "ar")


def label(lang: str) -> str:
    return POPULAR_LANGS.get(lang, lang.upper())


def available() -> bool:
    """Is either `faster_whisper` or `mlx_whisper` installed?"""
    import importlib.util
    return bool(importlib.util.find_spec("faster_whisper") or importlib.util.find_spec("mlx_whisper"))


def ready() -> bool:
    """Has the Whisper model already been downloaded into MODELS_DIR/whisper?"""
    d = cache_dir(create=False)
    if not d.is_dir():
        return False
    return any(d.rglob("model.bin")) or any(d.rglob("weights.npz")) or any(d.rglob("*.safetensors"))


def status() -> dict:
    st = "ready" if ready() else "downloading" if state["doing"] else "missing"
    return {
        "model": MODEL_NAME,
        "size_mb": MODEL_SIZES_MB.get(MODEL_NAME, 465),
        "state": st,
        "percent": state["percent"],
        "error": state["error"],
        "installed": available(),
        "device": _holder["device"] or _preferred_device()[0],
        "langs": POPULAR_LANGS,
    }


def _preferred_device() -> tuple[str, str]:
    """(device, compute_type) for faster-whisper: CUDA float16 on NVIDIA GPUs, CPU int8 everywhere else."""
    forced = (os.environ.get("PEAKCUT_WHISPER_DEVICE") or "auto").strip().lower()
    if forced == "cpu":
        return "cpu", "int8"
    if sys.platform != "darwin":
        from . import transcribe as _tr
        if forced == "cuda" or _tr._has_nvidia_gpu():
            try:
                import ctranslate2
                if ctranslate2.get_cuda_device_count() > 0:
                    return "cuda", "float16"
            except Exception:  # noqa: BLE001
                pass
    return "cpu", "int8"


def ensure() -> None:
    """Download the Whisper model if not already cached."""
    if ready():
        return
    if not available():
        raise RuntimeError("Multilingual speech needs `faster-whisper`. Run `pip install faster-whisper` and try again.")
    with _dl_lock:
        if ready():
            return
        state.update(doing=True, percent=10, error="")
        try:
            from faster_whisper.utils import download_model
            download_model(MODEL_NAME, output_dir=str(cache_dir(create=True) / MODEL_NAME))
            state.update(doing=False, percent=100, error="")
        except Exception as e:
            state.update(doing=False, percent=0, error=str(e)[:240])
            shutil.rmtree(cache_dir() / MODEL_NAME, ignore_errors=True)
            raise RuntimeError(f"Could not download the multilingual Whisper model ({MODEL_NAME}): {e}") from e


def start_download() -> None:
    if ready() or state["doing"]:
        return
    threading.Thread(target=lambda: _quiet_ensure(), daemon=True).start()


def _quiet_ensure():
    try:
        ensure()
    except Exception:  # noqa: BLE001
        pass


def unload(force: bool = False) -> bool:
    """Free the loaded Whisper model from RAM / VRAM."""
    with _lock:
        if _holder["busy"] > 0:
            return False
        if force or (_holder["model"] is not None and time.time() - _holder["used"] > IDLE_SECONDS):
            _holder["model"] = None
            _holder["backend"] = ""
    return True


def remove() -> bool:
    if not unload(force=True):
        return False
    shutil.rmtree(cache_dir(), ignore_errors=True)
    return True


def _load_model():
    ensure()
    with _lock:
        if _holder["model"] is not None:
            _holder["used"] = time.time()
            return _holder["model"], _holder["backend"]
    from . import transcribe as _tr
    _tr._add_nvidia_dlls()
    from faster_whisper import WhisperModel
    loc = cache_dir() / MODEL_NAME
    model_ref = str(loc) if (loc / "model.bin").is_file() else MODEL_NAME
    dev, ctype = _preferred_device()
    threads = max(2, min(8, (os.cpu_count() or 4)))
    try:
        m = WhisperModel(model_ref, device=dev, compute_type=ctype, cpu_threads=threads, download_root=str(cache_dir()))
    except Exception as e:
        if dev == "cuda":
            print(f"Whisper on CUDA could not start ({e}); falling back to CPU int8.", flush=True)
            dev, ctype = "cpu", "int8"
            m = WhisperModel(model_ref, device="cpu", compute_type="int8", cpu_threads=threads, download_root=str(cache_dir()))
        else:
            raise
    with _lock:
        _holder.update(model=m, backend="faster-whisper", device=f"{dev} ({ctype})", used=time.time())
        return m, "faster-whisper"


def words_from_segments(segments) -> list:
    """Convert faster-whisper segments (with word timestamps) into PeakCut's `[{'w', 's', 'e'}, ...]` list."""
    out = []
    for seg in segments:
        seg_words = getattr(seg, "words", None) or (seg.get("words") if isinstance(seg, dict) else None)
        if seg_words:
            for w in seg_words:
                txt = (getattr(w, "word", None) if not isinstance(w, dict) else w.get("word")) or ""
                txt = txt.strip()
                if not txt:
                    continue
                ws = float(getattr(w, "start", 0.0) if not isinstance(w, dict) else w.get("start", 0.0))
                we = float(getattr(w, "end", ws + 0.12) if not isinstance(w, dict) else w.get("end", ws + 0.12))
                out.append({"w": txt, "s": round(max(0.0, ws), 2), "e": round(max(ws + 0.08, we), 2)})
        else:
            txt = ((getattr(seg, "text", None) if not isinstance(seg, dict) else seg.get("text")) or "").strip()
            if not txt:
                continue
            ss = float(getattr(seg, "start", 0.0) if not isinstance(seg, dict) else seg.get("start", 0.0))
            se = float(getattr(seg, "end", ss + 0.5) if not isinstance(seg, dict) else seg.get("end", ss + 0.5))
            parts = txt.split()
            step = max(0.08, (se - ss) / max(1, len(parts)))
            for i, p in enumerate(parts):
                ws = ss + i * step
                out.append({"w": p, "s": round(ws, 2), "e": round(min(se, ws + step), 2)})
    for i, w in enumerate(out):
        nxt = out[i + 1]["s"] if i + 1 < len(out) else w["e"] + 0.35
        w["e"] = round(max(w["s"] + 0.08, min(nxt, max(w["e"], w["s"] + 0.55))), 2)
    return out


def transcribe(audio: np.ndarray, on_progress=None, lang: str = "auto") -> list:
    """Transcribe 16 kHz int16 or float32 mono PCM audio into `[{'w', 's', 'e'}, ...]`."""
    if len(audio) < 4800:
        return []
    wav = audio.astype(np.float32) / 32768.0 if audio.dtype != np.float32 else audio
    if float(np.sqrt((wav ** 2).mean())) < 0.0025:
        return []
    total_s = max(1.0, len(wav) / 16000.0)
    code = None if not lang or lang == "auto" else lang.strip().lower()
    m, _ = _load_model()
    with _lock:
        _holder["busy"] += 1
    try:
        segs_iter, _info = m.transcribe(
            wav,
            language=code,
            word_timestamps=True,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 400},
            beam_size=2,
        )
        collected = []
        for seg in segs_iter:
            collected.append(seg)
            if on_progress:
                on_progress(min(0.99, float(getattr(seg, "end", 0.0)) / total_s))
        if on_progress:
            on_progress(1.0)
        return words_from_segments(collected)
    finally:
        with _lock:
            _holder["busy"] = max(0, _holder["busy"] - 1)
            _holder["used"] = time.time()
        # On 8 GB cards / 8 GB Macs, release CUDA Whisper immediately if idle and using GPU so VRAM is free
        if _holder["device"].startswith("cuda") and os.environ.get("PEAKCUT_WHISPER_KEEP_LOADED") != "1":
            unload(force=True)
