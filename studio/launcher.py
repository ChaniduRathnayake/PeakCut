"""PeakCut Desktop Launcher (macOS & Windows).

Provides:
1. A native desktop Control Center GUI (`python -m studio.launcher`) showing live server status, detected GPU video &
   speech hardware, one-click Start & Open Studio, Stop Server, Open Data Folder, and live server logs.
2. Automatic fallback to `studio.launch` (frameless Chrome/Edge app window) when run with `--quick` or on headless/
   no-Tk Python builds so launching never fails.
3. `build_mac_app()` (`python -m studio.launcher --make-app`) which creates a native double-clickable `PeakCut.app`
   macOS bundle with PeakCut's icon.
"""
import os
import plistlib
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

from . import config, launch, render, tools, transcribe


def server_running(port: int = None) -> bool:
    return launch._running(port or config.PORT)


def stop_server(port: int = None) -> bool:
    p = port or config.PORT
    if not server_running(p):
        return True
    base = f"http://127.0.0.1:{p}"
    try:
        httpx.post(base + "/api/app/quit", headers={"Origin": base}, timeout=4)
    except httpx.HTTPError:
        pass
    for _ in range(15):
        if not server_running(p):
            return True
        time.sleep(0.3)
    return not server_running(p)


def hardware_summary() -> dict:
    tools.setup()
    ff = shutil.which("ffmpeg") or ""
    vid = render.encoder_status()["label"]
    asr = transcribe.device_status()["label"]
    return {"ffmpeg": bool(ff), "ffmpeg_path": ff, "video": vid, "speech": asr}


def open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def _stamp_mac_icon(png_path: Path, targets: list[Path]) -> None:
    """Stamp `png_path` as the Finder / Dock icon on macOS files and `.app` bundles via NSWorkspace."""
    if sys.platform != "darwin" or not png_path.is_file() or not shutil.which("osascript"):
        return
    existing = [str(t.resolve()) for t in targets if t.exists()]
    if not existing:
        return
    import json as _json
    js = (
        'ObjC.import("AppKit");'
        f'var img = $.NSImage.alloc.initWithContentsOfFile({ _json.dumps(str(png_path.resolve())) });'
        'var ws = $.NSWorkspace.sharedWorkspace;'
        f'var list = { _json.dumps(existing) };'
        'for (var i = 0; i < list.length; i++) { ws.setIconForFileOptions(img, list[i], 0); }'
    )
    subprocess.run(["osascript", "-l", "JavaScript", "-e", js], capture_output=True, timeout=15)


def build_mac_app(dest_dir: Path = None) -> Path:
    """Create a native macOS `PeakCut.app` bundle with PeakCut's square orange winking play-button icon."""
    target_root = Path(dest_dir) if dest_dir else config.ROOT
    app_path = target_root / "PeakCut.app"
    contents = app_path / "Contents"
    macos = contents / "MacOS"
    res = contents / "Resources"
    for d in (macos, res):
        d.mkdir(parents=True, exist_ok=True)

    # Use 1024x1024 square app-icon.png (rendered from favicon.svg), falling back to peakcut.ico
    png = config.ROOT / "web" / "brand" / "app-icon.png"
    icns = res / "AppIcon.icns"
    if sys.platform == "darwin" and png.is_file() and shutil.which("sips") and shutil.which("iconutil"):
        iconset = contents / "AppIcon.iconset"
        shutil.rmtree(iconset, ignore_errors=True)
        iconset.mkdir(exist_ok=True)
        try:
            for sz in (16, 32, 128, 256, 512):
                subprocess.run(["sips", "-z", str(sz), str(sz), str(png), "--out", str(iconset / f"icon_{sz}x{sz}.png")],
                               capture_output=True, timeout=15)
                subprocess.run(["sips", "-z", str(sz * 2), str(sz * 2), str(png), "--out", str(iconset / f"icon_{sz}x{sz}@2x.png")],
                               capture_output=True, timeout=15)
            subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(icns)], capture_output=True, timeout=15)
        finally:
            shutil.rmtree(iconset, ignore_errors=True)

    plist = {
        "CFBundleName": "PeakCut",
        "CFBundleDisplayName": "PeakCut",
        "CFBundleIdentifier": "app.peakcut.launcher",
        "CFBundleVersion": "2.0.1",
        "CFBundleShortVersionString": "2.0",
        "CFBundlePackageType": "APPL",
        "CFBundleExecutable": "PeakCut",
        "CFBundleIconFile": "AppIcon",
        "CFBundleIconName": "AppIcon",
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
    }
    with (contents / "Info.plist").open("wb") as f:
        plistlib.dump(plist, f)

    py = config.ROOT / ".venv" / "bin" / "python"
    py_cmd = str(py) if py.is_file() else sys.executable
    script = (
        "#!/usr/bin/env bash\n"
        "export PATH=\"/opt/homebrew/opt/ffmpeg-full/bin:/usr/local/opt/ffmpeg-full/bin:/opt/homebrew/bin:/usr/local/bin:$PATH\"\n"
        f"cd { _sh_quote(str(config.ROOT)) } || exit 1\n"
        f"exec { _sh_quote(py_cmd) } -m studio.launcher\n"
    )
    exe = macos / "PeakCut"
    exe.write_text(script, encoding="utf-8")
    exe.chmod(0o755)

    targets = [app_path]
    if target_root == config.ROOT:
        targets += [config.ROOT / "Launcher.command", config.ROOT / "start.command", config.ROOT / "setup.command"]
    _stamp_mac_icon(png, targets)
    subprocess.run(["touch", str(app_path)], capture_output=True)
    return app_path


def _sh_quote(s: str) -> str:
    import shlex
    return shlex.quote(s)


def run_gui(port: int = None) -> bool:
    """Open the native Tkinter PeakCut Control Center window. Returns False if Tkinter is unavailable."""
    try:
        import tkinter as tk
        from tkinter import scrolledtext
    except Exception:  # noqa: BLE001
        return False

    port = port or config.PORT
    url = f"http://127.0.0.1:{port}/app"
    log_file = config.DATA_DIR / "peakcut.log"

    root = tk.Tk()
    root.title("PeakCut Launcher")
    root.geometry("560x440")
    root.minsize(520, 400)
    root.configure(bg="#111318")
    icon_png = config.ROOT / "web" / "brand" / "app-icon.png"
    icon_ico = config.ROOT / "web" / "brand" / "peakcut.ico"
    if os.name == "nt" and icon_ico.is_file():
        try:
            root.iconbitmap(str(icon_ico))
        except Exception:  # noqa: BLE001
            pass
    elif icon_png.is_file():
        try:
            _icon_img = tk.PhotoImage(file=str(icon_png))
            root.iconphoto(True, _icon_img)
            root._icon_ref = _icon_img  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass

    BG, CARD, FG, DIM, ACCENT, OK, WARN = "#111318", "#1A1D24", "#F3F4F6", "#9CA3AF", "#FF7A1A", "#22C55E", "#F59E0B"

    head = tk.Frame(root, bg=BG, padx=20, pady=16)
    head.pack(fill="x")
    tk.Label(head, text="PeakCut Studio", font=("Helvetica", 18, "bold"), bg=BG, fg=FG).pack(side="left")
    status_lbl = tk.Label(head, text="Checking…", font=("Helvetica", 11, "bold"), bg=CARD, fg=WARN, padx=10, pady=4)
    status_lbl.pack(side="right")

    hw = hardware_summary()
    info = tk.Frame(root, bg=CARD, padx=16, pady=12)
    info.pack(fill="x", padx=20, pady=(0, 12))
    tk.Label(info, text=f"Video GPU:  {hw['video']}", font=("Helvetica", 11), bg=CARD, fg=FG, anchor="w").pack(fill="x")
    tk.Label(info, text=f"Speech ASR: {hw['speech']}", font=("Helvetica", 11), bg=CARD, fg=FG, anchor="w").pack(fill="x", pady=(3, 0))
    ff_txt = "FFmpeg: Ready" if hw["ffmpeg"] else "FFmpeg: Missing (run setup script)"
    tk.Label(info, text=f"{ff_txt}   ·   Address: http://127.0.0.1:{port}", font=("Helvetica", 10), bg=CARD, fg=DIM, anchor="w").pack(fill="x", pady=(4, 0))

    btns = tk.Frame(root, bg=BG, padx=20)
    btns.pack(fill="x", pady=(0, 12))

    def do_start_open():
        status_lbl.config(text="Starting…", fg=WARN)
        def bg():
            if not server_running(port):
                launch._start(port)
                for _ in range(90):
                    if server_running(port):
                        break
                    time.sleep(0.5)
            if server_running(port):
                launch._window(url)
        threading.Thread(target=bg, daemon=True).start()

    def do_stop():
        status_lbl.config(text="Stopping…", fg=WARN)
        threading.Thread(target=lambda: stop_server(port), daemon=True).start()

    tk.Button(btns, text="▶  Start & Open PeakCut", command=do_start_open, bg=ACCENT, fg="#111318",
              activebackground="#FF9240", font=("Helvetica", 11, "bold"), relief="flat", padx=14, pady=8).pack(side="left", padx=(0, 8))
    tk.Button(btns, text="Stop Server", command=do_stop, bg=CARD, fg=FG,
              activebackground="#272B36", font=("Helvetica", 11), relief="flat", padx=12, pady=8).pack(side="left", padx=(0, 8))
    tk.Button(btns, text="Data Folder", command=lambda: open_folder(config.DATA_DIR), bg=CARD, fg=FG,
              activebackground="#272B36", font=("Helvetica", 11), relief="flat", padx=12, pady=8).pack(side="left")

    tk.Label(root, text="Server Activity Log", font=("Helvetica", 10, "bold"), bg=BG, fg=DIM, anchor="w", padx=20).pack(fill="x")
    log_box = scrolledtext.ScrolledText(root, height=10, bg="#0B0D11", fg="#D1D5DB", insertbackground=FG,
                                        font=("Courier", 10), relief="flat", padx=10, pady=8)
    log_box.pack(fill="both", expand=True, padx=20, pady=(4, 16))
    log_box.config(state="disabled")

    last_tail = [""]

    def refresh():
        up = server_running(port)
        status_lbl.config(text="● Running" if up else "○ Stopped", fg=OK if up else DIM)
        try:
            tail = log_file.read_text(encoding="utf-8", errors="replace")[-3500:] if log_file.is_file() else "Ready. Click 'Start & Open PeakCut' to begin.\n"
        except OSError:
            tail = ""
        if tail != last_tail[0]:
            last_tail[0] = tail
            log_box.config(state="normal")
            log_box.delete("1.0", "end")
            log_box.insert("end", tail)
            log_box.see("end")
            log_box.config(state="disabled")
        root.after(1500, refresh)

    # Auto-start server on launch unless --no-autostart was given
    if "--no-autostart" not in sys.argv and not server_running(port):
        threading.Thread(target=lambda: launch._start(port), daemon=True).start()

    refresh()
    root.mainloop()
    return True


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if "--make-app" in argv:
        app = build_mac_app()
        print(f"Created macOS app bundle: {app}")
        return 0
    port = int(argv[argv.index("--port") + 1]) if "--port" in argv else config.PORT
    if "--quick" in argv:
        launch.main(["--port", str(port)])
        return 0
    if not run_gui(port):
        launch.main(["--port", str(port)])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
