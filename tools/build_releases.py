"""Build clean, distributable Windows and macOS release packages into `Releases/`.

Run from the PeakCut root:
    python tools/build_releases.py

Outputs inside `Releases/`:
  - `PeakCut-v<ver>-Windows-x64.zip`         (ready to extract to C:\\PeakCut on Windows 10/11)
  - `PeakCut-v<ver>-macOS-Universal.zip`     (preserves Unix 0755 bits for PeakCut.app & .command scripts)
  - `PeakCut-v<ver>-macOS-Universal.tar.gz`  (POSIX tarball for macOS Apple Silicon & Intel)
  - `Windows/PeakCut/`                       (unpacked Windows release folder)
  - `macOS/PeakCut/`                         (unpacked macOS release folder)
  - `SHA256SUMS.txt`                         (SHA-256 fingerprints of all archives)
  - `RELEASE-NOTES.md`                       (ready-to-paste GitHub Release notes)
"""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio import launcher  # noqa: E402

VERSION = "2.1.0"
OUT_DIR = ROOT / "Releases"

# Core tracked directories & common files shipped in both releases
SHARED_PREFIXES = ("studio/", "web/")
SHARED_FILES = (
    ".env.example",
    "LICENSE",
    "TRADEMARKS.md",
    "README.md",
    "GAMING.md",
    "requirements.txt",
)

WIN_ONLY = (
    "PeakCut.exe",
    "setup.bat",
    "start.bat",
    "Launcher.bat",
    "requirements-gpu.txt",
    "tools/win_setup.ps1",
)

MAC_ONLY_PREFIXES = ("PeakCut.app/",)
MAC_ONLY_FILES = (
    "setup.command",
    "start.command",
    "Launcher.command",
)

MAC_EXEC_PATHS = {
    "PeakCut.app/Contents/MacOS/PeakCut",
    "setup.command",
    "start.command",
    "Launcher.command",
}

TEXT_UNIX_EXTS = {".command", ".sh", ".py", ".html", ".css", ".js", ".md", ".txt", ".svg", ".plist", ".json", ".example"}

WIN_QUICKSTART = """PeakCut Studio v{ver} — Windows 10/11 (x64 + NVIDIA RTX GPU)
============================================================

1. Extract the `PeakCut` folder to a short path such as:
       C:\\PeakCut
   (Avoid deep Desktop/OneDrive folders over 260 characters.)

2. First-time setup (run once):
   Double-click `setup.bat` (or double-click `PeakCut.exe`, which launches setup automatically).
   - Installs Python packages into `.venv`
   - Checks/installs FFmpeg and optional NVIDIA CUDA 12 GPU speech libraries
   - Downloads the offline English speech model (~480 MB)
   - Adds PeakCut shortcuts to your Desktop and Start Menu

3. Launch anytime:
   Double-click `PeakCut.exe` (or your Desktop PeakCut icon).

Repository & Updates:
   https://github.com/ChaniduRathnayake/PeakCut
"""

MAC_QUICKSTART = """PeakCut Studio v{ver} — macOS (Apple Silicon M1/M2/M3/M4 & Intel)
=================================================================

1. Move the `PeakCut` folder to a permanent location such as:
       ~/PeakCut   or   /Applications/PeakCut

2. If macOS Gatekeeper shows an "unidentified developer" prompt on downloaded files,
   open Terminal once and clear quarantine on the folder:
       xattr -cr ~/PeakCut

3. First-time setup (run once):
   Double-click `setup.command` (or double-click `PeakCut.app`, which opens setup automatically).
   - Installs Homebrew `ffmpeg-full` (Apple VideoToolbox GPU encoding + libass captions)
   - Creates `.venv` and installs Python packages
   - Downloads the offline English speech model (~480 MB)

4. Launch anytime:
   Double-click `PeakCut.app` (you can drag it to your Dock!).

Repository & Updates:
   https://github.com/ChaniduRathnayake/PeakCut
"""

RELEASE_NOTES = """# PeakCut Studio v{ver}

Cross-platform, self-hosted AI video clipping, multi-track timeline editing, movie studio, and social auto-publishing for **Windows (NVIDIA RTX NVENC/CUDA)** and **macOS (Apple Silicon VideoToolbox)**.

## Downloads

| Platform | Package | Notes |
|---|---|---|
| **Windows 10 / 11 (x64)** | `{win_zip}` | Includes native `PeakCut.exe` launcher, `setup.bat`, NVENC + CUDA 12 support |
| **macOS (Apple Silicon & Intel)** | `{mac_zip}` / `{mac_tgz}` | Includes native `PeakCut.app` Retina bundle, `setup.command`, VideoToolbox GPU support |

## Highlights in v{ver}
- **OpenCut Multi-Track Timeline Editor:** Full-frame non-linear editor with Video, PiP Overlay, Text, Stickers, Auto-Captions, Main Audio & BGM/SFX tracks, ease keyframes, shape masks, color grading LUTs, transitions, and GPU MP4 export.
- **Sinhala (`සිංහල`) & Singlish First-Class Support:** Sinhala speech-to-text (`faster-whisper`), Sinhala script & Singlish caption translation, native Sinhala font shaping, and Discover filters across all main menus.
- **Movie Studio:** Split movies by timeframe or interval, AI Story Highlights (`9:16` & `16:9`), AI Recap Narrator (neural voices), MKV/MP4 subtitle extraction, smart camera-cut snapping, and looping top/bottom background videos.
- **Social Auto-Posting:** YouTube Shorts, Instagram Reels, TikTok, Facebook Page Reels, and X (Twitter) chunked video publishing + content calendar.
- **Native Desktop Launchers & One-Click GitHub Auto-Updates:** `PeakCut.exe` (Windows) and `PeakCut.app` (macOS) with live update notifications from `ChaniduRathnayake/PeakCut`.

## SHA-256 Checksums
```text
{checksums}```
"""


def tracked_files() -> list[str]:
    out = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True)
    return [line.strip().replace("\\", "/") for line in out.splitlines() if line.strip()]


def collect_platform_files(all_tracked: list[str], platform: str) -> list[str]:
    selected: list[str] = []
    for rel in all_tracked:
        if any(rel.startswith(p) for p in SHARED_PREFIXES) or rel in SHARED_FILES:
            selected.append(rel)
        elif platform == "windows" and rel in WIN_ONLY:
            selected.append(rel)
        elif platform == "macos" and (any(rel.startswith(p) for p in MAC_ONLY_PREFIXES) or rel in MAC_ONLY_FILES):
            selected.append(rel)
    # Ensure PeakCut.exe and PeakCut.app exist even if invoked before git add
    if platform == "windows" and "PeakCut.exe" not in selected and (ROOT / "PeakCut.exe").is_file():
        selected.append("PeakCut.exe")
    if platform == "macos":
        for p in sorted((ROOT / "PeakCut.app").rglob("*")):
            if p.is_file():
                rel = p.relative_to(ROOT).as_posix()
                if not rel.endswith("Icon\r") and rel not in selected:
                    selected.append(rel)
    return sorted(set(selected))


def read_normalized_bytes(src: Path, rel: str, platform: str) -> bytes:
    raw = src.read_bytes()
    ext = src.suffix.lower()
    if platform == "macos" and (ext in TEXT_UNIX_EXTS or rel in MAC_EXEC_PATHS):
        return raw.replace(b"\r\n", b"\n")
    if platform == "windows" and ext == ".bat":
        lf = raw.replace(b"\r\n", b"\n")
        return lf.replace(b"\n", b"\r\n")
    return raw


def stage_folder(dest_pkg: Path, files: list[str], platform: str, quickstart_name: str, quickstart_body: str) -> None:
    if dest_pkg.exists():
        shutil.rmtree(dest_pkg)
    dest_pkg.mkdir(parents=True, exist_ok=True)
    for rel in files:
        src = ROOT / rel
        if not src.is_file():
            continue
        out = dest_pkg / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(read_normalized_bytes(src, rel, platform))
        if platform == "macos" and rel in MAC_EXEC_PATHS:
            try:
                out.chmod(0o755)
            except OSError:
                pass
    qs = dest_pkg / quickstart_name
    nl = "\r\n" if platform == "windows" else "\n"
    qs.write_bytes(quickstart_body.replace("\r\n", "\n").replace("\n", nl).encode("utf-8"))


def write_zip(src_root: Path, zip_path: Path, platform: str) -> None:
    """Create a clean `.zip` with `PeakCut/` top-level prefix and proper Unix mode bits for macOS."""
    zip_path.unlink(missing_ok=True)
    now_tuple = time.localtime()[:6]
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for p in sorted(src_root.rglob("*")):
            rel_inside = p.relative_to(src_root).as_posix()
            arcname = f"PeakCut/{rel_inside}"
            if p.is_dir():
                continue
            data = p.read_bytes()
            zi = zipfile.ZipInfo(arcname, date_time=now_tuple)
            zi.compress_type = zipfile.ZIP_DEFLATED
            if platform == "macos":
                zi.create_system = 3  # Unix
                mode = 0o100755 if rel_inside in MAC_EXEC_PATHS else 0o100644
                zi.external_attr = (mode & 0xFFFF) << 16
            zf.writestr(zi, data)


def write_macos_targz(src_root: Path, tgz_path: Path) -> None:
    """Create a POSIX `.tar.gz` with `PeakCut/` prefix and 0755 executable permissions on `.app` & `.command`."""
    tgz_path.unlink(missing_ok=True)
    mtime = int(time.time())
    with tarfile.open(tgz_path, "w:gz", format=tarfile.PAX_FORMAT) as tf:
        for p in sorted(src_root.rglob("*")):
            if p.is_dir():
                continue
            rel_inside = p.relative_to(src_root).as_posix()
            arcname = f"PeakCut/{rel_inside}"
            data = p.read_bytes()
            ti = tarfile.TarInfo(name=arcname)
            ti.size = len(data)
            ti.mtime = mtime
            ti.uid = 0
            ti.gid = 0
            ti.uname = "root"
            ti.gname = "wheel"
            ti.mode = 0o755 if rel_inside in MAC_EXEC_PATHS else 0o644
            tf.addfile(ti, io.BytesIO(data))


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    commit = ""
    try:
        commit = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
    except Exception:
        commit = "local"

    print(f"Building PeakCut v{VERSION} ({commit}) releases into {OUT_DIR} ...")
    launcher.build_mac_app()
    if os.name == "nt":
        launcher.build_windows_app()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tracked = tracked_files()

    win_files = collect_platform_files(tracked, "windows")
    mac_files = collect_platform_files(tracked, "macos")

    win_stage = OUT_DIR / "Windows" / "PeakCut"
    mac_stage = OUT_DIR / "macOS" / "PeakCut"

    stage_folder(win_stage, win_files, "windows", "QUICKSTART-WINDOWS.txt", WIN_QUICKSTART.format(ver=VERSION))
    stage_folder(mac_stage, mac_files, "macos", "QUICKSTART-MACOS.txt", MAC_QUICKSTART.format(ver=VERSION))

    win_zip = OUT_DIR / f"PeakCut-v{VERSION}-Windows-x64.zip"
    mac_zip = OUT_DIR / f"PeakCut-v{VERSION}-macOS-Universal.zip"
    mac_tgz = OUT_DIR / f"PeakCut-v{VERSION}-macOS-Universal.tar.gz"

    write_zip(win_stage, win_zip, "windows")
    write_zip(mac_stage, mac_zip, "macos")
    write_macos_targz(mac_stage, mac_tgz)

    archives = [win_zip, mac_zip, mac_tgz]
    sums_lines = [f"{sha256_of(a)}  {a.name}" for a in archives]
    sums_txt = "\n".join(sums_lines) + "\n"
    (OUT_DIR / "SHA256SUMS.txt").write_text(sums_txt, encoding="utf-8")

    notes = RELEASE_NOTES.format(
        ver=VERSION,
        win_zip=win_zip.name,
        mac_zip=mac_zip.name,
        mac_tgz=mac_tgz.name,
        checksums=sums_txt,
    )
    (OUT_DIR / "RELEASE-NOTES.md").write_text(notes, encoding="utf-8")

    print("\nRelease artifacts created:")
    for a in archives:
        mb = a.stat().st_size / (1024 * 1024)
        print(f"  - {a.name:42s}  {mb:6.2f} MB")
    print(f"  - Windows/PeakCut/                          ({len(win_files) + 1} files)")
    print(f"  - macOS/PeakCut/                            ({len(mac_files) + 1} files)")
    print("  - SHA256SUMS.txt")
    print("  - RELEASE-NOTES.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
