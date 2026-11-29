"""Fast embedded subtitle stream inspection, extraction, and word-timestamp conversion for MKV / MP4 movies.

Movies and TV episodes often contain accurate studio subtitle tracks (`subrip`, `ass`, `ssa`, `mov_text`, `webvtt`).
Extracting text subtitles with FFmpeg takes ~1-3 seconds even on a 2.5-hour film, letting Movie Studio skip a 15-minute
speech-to-text pass while still getting clean dialogue timestamps. Bitmap subtitle streams (`hdmv_pgs_subtitle`,
`dvd_subtitle`, `dvb_subtitle`) cannot be converted to SRT without OCR, so `pick()` skips them automatically.
"""
import html
import json
import re
from pathlib import Path

from . import media

TEXT_SUB_CODECS = {"subrip", "srt", "ass", "ssa", "mov_text", "tx3g", "webvtt", "text"}

# Matches `00:01:23,450 --> 00:01:26,120` or `01:23.450 --> 01:26.120` (SRT and WebVTT)
_CUE_TIME_RE = re.compile(
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})[,.](\d{1,3})"
)
_TAG_RE = re.compile(r"<[^>]+>|\{\\[^}]*\}")
_BRACKET_NOTE_RE = re.compile(r"^\s*(?:\[[^\]]+\]|\([^)]+\)|♪[^♪]*♪)\s*$")


def streams(src: Path) -> list[dict]:
    """Return subtitle streams in `src` as `[{'index': int, 'sub_pos': int, 'codec': str, 'lang': str, 'title': str, 'text': bool}]`."""
    p = Path(src)
    if not p.is_file():
        return []
    try:
        raw = media.run(
            ["ffprobe", "-v", "error", "-select_streams", "s", "-show_entries",
             "stream=index,codec_name:stream_tags=language,title", "-of", "json", str(p)],
            timeout=30,
        )
        data = json.loads(raw)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for pos, s in enumerate(data.get("streams") or []):
        codec = str(s.get("codec_name") or "").lower()
        tags = s.get("tags") or {}
        lang = str(tags.get("language") or tags.get("LANGUAGE") or "und").lower().strip()
        title = str(tags.get("title") or tags.get("TITLE") or "").strip()
        out.append({
            "index": int(s.get("index", pos)),
            "sub_pos": pos,
            "codec": codec,
            "lang": lang,
            "title": title,
            "text": codec in TEXT_SUB_CODECS,
        })
    return out


_ISO3_TO_2 = {
    "eng": "en", "ara": "ar", "spa": "es", "fra": "fr", "fre": "fr", "deu": "de", "ger": "de",
    "ita": "it", "por": "pt", "rus": "ru", "jpn": "ja", "kor": "ko", "zho": "zh", "chi": "zh",
    "hin": "hi", "urd": "ur", "tam": "ta", "sin": "si", "tur": "tr", "ind": "id", "vie": "vi",
    "tha": "th", "nld": "nl", "dut": "nl", "pol": "pl", "ukr": "uk", "swe": "sv",
}


def _norm_lang(code: str) -> str:
    c = (code or "").lower().split("-")[0].strip()
    return _ISO3_TO_2.get(c, c[:2] if len(c) >= 2 and c != "und" else c)


def pick(sub_streams: list[dict], lang: str = "en") -> dict | None:
    """Choose the best text subtitle stream matching `lang` (avoiding commentary/SDH-only if a clean track exists),
    falling back to English or the first text subtitle track when `lang` is `'auto'` or unmatched."""
    text_subs = [s for s in (sub_streams or []) if s.get("text")]
    if not text_subs:
        return None
    want = _norm_lang(lang) if lang and lang != "auto" else ""

    def rank(s: dict) -> tuple:
        sl = _norm_lang(s.get("lang") or "")
        title_l = (s.get("title") or "").lower()
        commentary = "commentary" in title_l or "director" in title_l
        forced = "forced" in title_l or "signs" in title_l
        lang_match = 0 if (want and sl == want) else (1 if sl == "en" else 2)
        return (1 if commentary else 0, 1 if forced else 0, lang_match, s.get("sub_pos", 0))

    return min(text_subs, key=rank)


def extract(src: Path, stream_index: int, out_srt: Path) -> Path:
    """Extract subtitle stream `0:<stream_index>` from `src` to `out_srt` in UTF-8 SubRip (`.srt`) format."""
    out_srt.parent.mkdir(parents=True, exist_ok=True)
    media.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(src), "-map", f"0:{int(stream_index)}", "-c:s", "srt", str(out_srt)],
        timeout=180,
    )
    return out_srt


def _sec(h: str | None, m: str, s: str, ms: str) -> float:
    ms_val = int(ms.ljust(3, "0")[:3]) / 1000.0
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + ms_val


def _clean_cue_text(raw: str) -> str:
    lines = []
    for ln in raw.splitlines():
        cleaned = html.unescape(_TAG_RE.sub(" ", ln)).strip()
        cleaned = re.sub(r"^\s*-\s*", "", cleaned)
        if not cleaned or _BRACKET_NOTE_RE.match(cleaned):
            continue
        # Remove inline SDH tags like [sighs] or (music playing) while keeping spoken words
        cleaned = re.sub(r"\[[^\]]{1,40}\]|\([^)]{1,40}\)|♪+", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if cleaned:
            lines.append(cleaned)
    return " ".join(lines).strip()


def to_words(srt_text: str) -> list[dict]:
    """Convert SRT / WebVTT text into PeakCut word-timestamp format `[{'w': str, 's': float, 'e': float}]`,
    distributing each cue's duration proportionally across its words by character length."""
    if not srt_text:
        return []
    text = srt_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n", text)
    words_out: list[dict] = []
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        t_idx = next((i for i, ln in enumerate(lines[:3]) if _CUE_TIME_RE.search(ln)), None)
        if t_idx is None:
            continue
        m = _CUE_TIME_RE.search(lines[t_idx])
        if not m:
            continue
        s0 = _sec(m.group(1), m.group(2), m.group(3), m.group(4))
        e0 = _sec(m.group(5), m.group(6), m.group(7), m.group(8))
        if e0 <= s0:
            continue
        spoken = _clean_cue_text("\n".join(lines[t_idx + 1:]))
        if not spoken:
            continue
        tokens = [t for t in spoken.split(" ") if t]
        if not tokens:
            continue
        dur = max(0.12, min(e0 - s0, len(tokens) * 0.85))
        weights = [max(1, len(t)) for t in tokens]
        total_w = float(sum(weights))
        cur = s0
        for tok, wt in zip(tokens, weights):
            span = dur * (wt / total_w)
            ws = round(cur, 2)
            we = round(max(ws + 0.04, cur + span - 0.01), 2)
            words_out.append({"w": tok, "s": ws, "e": we})
            cur += span
    words_out.sort(key=lambda w: (w["s"], w["e"]))
    return words_out


def extract_words(src: Path, work_dir: Path, lang: str = "en", lo_sec: float = 0.0, hi_sec: float | None = None) -> tuple[list[dict], dict | None]:
    """Inspect `src` for embedded subtitles (or a sidecar `.srt` next to `src`), extract them, and return `(words, chosen_stream)`.
    Returns `([], None)` when no usable text subtitles exist or when the track is nearly empty."""
    sidecar = Path(src).with_suffix(".srt")
    chosen = None
    srt_path = work_dir / "embedded.srt"
    if sidecar.is_file():
        try:
            raw = sidecar.read_text(encoding="utf-8", errors="replace")
            chosen = {"index": -1, "sub_pos": 0, "codec": "srt", "lang": lang or "en", "title": sidecar.name, "text": True}
        except OSError:
            raw = ""
    else:
        found = streams(src)
        chosen = pick(found, lang=lang)
        if not chosen:
            return [], None
        try:
            extract(src, chosen["index"], srt_path)
            raw = srt_path.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            return [], None
    words = to_words(raw)
    if lo_sec > 0 or hi_sec is not None:
        hi = hi_sec if hi_sec is not None else 1e9
        words = [w for w in words if lo_sec - 0.2 <= w["s"] <= hi + 0.2]
    if len(words) < 5:
        return [], None
    return words, chosen
