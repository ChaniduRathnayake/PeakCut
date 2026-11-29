"""PeakCut Desktop Launcher (macOS & Windows).

Provides:
1. A native desktop Control Center GUI (`python -m studio.launcher`) showing live server status, detected GPU video &
   speech hardware, one-click Start & Open Studio, Stop Server, Desktop Icon creation, Data Folder, and live logs.
2. Automatic fallback to `studio.launch` (frameless Chrome/Edge app window) when run with `--quick` or on headless/
   no-Tk Python builds so launching never fails.
3. Native app builders (`python -m studio.launcher --make-app`):
   - macOS: `build_mac_app()` creates `PeakCut.app` with Retina `AppIcon.icns` from `web/brand/app-icon.png`.
   - Windows: `build_windows_app()` compiles a native windowless `PeakCut.exe` with embedded `web/brand/peakcut.ico`
     using Windows' built-in .NET C# compiler (`csc.exe`) and optionally adds Desktop & Start Menu shortcuts.
"""
import ctypes
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

from . import config, launch, render, shortcut, tools, transcribe

_WIN_LAUNCHER_CS = r"""using System;
using System.Diagnostics;
using System.IO;

static class PeakCutLauncher
{
    [STAThread]
    static int Main(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
        string pyw = Path.Combine(root, ".venv", "Scripts", "pythonw.exe");
        string py = Path.Combine(root, ".venv", "Scripts", "python.exe");
        string setup = Path.Combine(root, "setup.bat");
        string argTail = args.Length > 0 ? " \"" + string.Join("\" \"", args) + "\"" : "";

        ProcessStartInfo psi = new ProcessStartInfo();
        psi.WorkingDirectory = root;
        if (File.Exists(pyw))
        {
            psi.FileName = pyw;
            psi.Arguments = "-m studio.launcher" + argTail;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
        }
        else if (File.Exists(py))
        {
            psi.FileName = py;
            psi.Arguments = "-m studio.launcher" + argTail;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
        }
        else if (File.Exists(setup))
        {
            psi.FileName = "cmd.exe";
            psi.Arguments = "/c \"" + setup + "\"";
            psi.UseShellExecute = true;
        }
        else
        {
            return 1;
        }
        Process.Start(psi);
        return 0;
    }
}
"""

_WIN_SHORTCUT_PS = r"""
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
$made = @()
foreach ($folder in $env:PC_FOLDERS.Split('|')) {
  if (-not $folder) { continue }
  if (-not (Test-Path $folder)) { continue }
  $path = Join-Path $folder 'PeakCut.lnk'
  $link = $shell.CreateShortcut($path)
  $link.TargetPath = $env:PC_TARGET
  if ($env:PC_ARGS) { $link.Arguments = $env:PC_ARGS }
  $link.WorkingDirectory = $env:PC_ROOT
  if ($env:PC_ICON -and (Test-Path $env:PC_ICON)) { $link.IconLocation = $env:PC_ICON }
  $link.Description = 'PeakCut Studio Launcher'
  $link.Save()
  $made += $path
}
$made -join "`n"
"""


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
    try:
        os.utime(app_path, None)
    except OSError:
        pass
    return app_path


def _find_windows_csc() -> str:
    """Locate the built-in .NET C# compiler (`csc.exe`) shipped with Windows 10/11."""
    if os.name != "nt":
        return ""
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    candidates = [
        windir / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe",
        windir / "Microsoft.NET" / "Framework" / "v4.0.30319" / "csc.exe",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return shutil.which("csc") or ""


def build_windows_app(dest_dir: Path = None, install_shortcuts: bool = False) -> list[Path]:
    """Build native `PeakCut.exe` (with `peakcut.ico`) on Windows and optionally create Desktop/Start Menu shortcuts."""
    target_root = Path(dest_dir) if dest_dir else config.ROOT
    target_root.mkdir(parents=True, exist_ok=True)
    ico = config.ROOT / "web" / "brand" / "peakcut.ico"
    exe_out = target_root / "PeakCut.exe"
    created: list[Path] = []

    csc = _find_windows_csc()
    if os.name == "nt" and csc:
        tmp_dir = Path(tempfile.mkdtemp(prefix="pc-csc-"))
        try:
            cs_file = tmp_dir / "PeakCutLauncher.cs"
            cs_file.write_text(_WIN_LAUNCHER_CS, encoding="utf-8")
            cmd = [csc, "/nologo", "/target:winexe", "/optimize+", f"/out:{exe_out}"]
            if ico.is_file():
                cmd.append(f"/win32icon:{ico}")
            cmd.append(str(cs_file))
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=30, creationflags=flags)
            if r.returncode == 0 and exe_out.is_file():
                created.append(exe_out)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    if os.name == "nt":
        pyw = config.ROOT / ".venv" / "Scripts" / "pythonw.exe"
        py = config.ROOT / ".venv" / "Scripts" / "python.exe"
        if exe_out.is_file():
            sc_target, sc_args = str(exe_out), ""
        elif pyw.is_file():
            sc_target, sc_args = str(pyw), "-m studio.launcher"
        else:
            sc_target, sc_args = str(py if py.is_file() else Path(sys.executable)), "-m studio.launcher"

        folders: list[str] = []
        if not exe_out.is_file():
            folders.append(str(target_root))
        if install_shortcuts:
            desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
            start_menu = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
            for d in (desktop, start_menu):
                if d.is_dir():
                    folders.append(str(d))
        if folders:
            env = {
                **os.environ,
                "PC_FOLDERS": "|".join(folders),
                "PC_TARGET": sc_target,
                "PC_ARGS": sc_args,
                "PC_ROOT": str(config.ROOT),
                "PC_ICON": str(ico),
            }
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            r = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", _WIN_SHORTCUT_PS],
                env=env, capture_output=True, text=True, timeout=45, creationflags=flags,
            )
            if r.returncode == 0:
                for line in r.stdout.splitlines():
                    p = Path(line.strip())
                    if line.strip() and p.is_file():
                        created.append(p)
    return created


def create_desktop_launcher(port: int = None) -> list[str]:
    """Create Desktop (and Start Menu on Windows) launcher icons pointing to PeakCut."""
    p = port or config.PORT
    if os.name == "nt":
        made = build_windows_app(install_shortcuts=True)
        return [str(x) for x in made] if made else shortcut.create(p)
    if sys.platform == "darwin":
        app = build_mac_app()
        desktop = Path.home() / "Desktop"
        if desktop.is_dir():
            dest = desktop / "PeakCut.app"
            shutil.rmtree(dest, ignore_errors=True)
            shutil.copytree(app, dest)
            _stamp_mac_icon(config.ROOT / "web" / "brand" / "app-icon.png", [dest])
            return [str(dest)]
        return [str(app)]
    return shortcut.create(p)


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

    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("app.peakcut.launcher")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass

    port = port or config.PORT
    url = f"http://127.0.0.1:{port}/app"
    log_file = config.DATA_DIR / "peakcut.log"

    root = tk.Tk()
    root.title("PeakCut Launcher")
    root.geometry("590x450")
    root.minsize(540, 410)
    root.configure(bg="#111318")
    icon_png = config.ROOT / "web" / "brand" / "app-icon.png"
    icon_ico = config.ROOT / "web" / "brand" / "peakcut.ico"
    header_logo = None
    if icon_png.is_file():
        try:
            _icon_img = tk.PhotoImage(file=str(icon_png))
            if os.name != "nt":
                root.iconphoto(True, _icon_img)
            root._icon_ref = _icon_img  # type: ignore[attr-defined]
            scale = max(1, _icon_img.width() // 32)
            header_logo = _icon_img.subsample(scale, scale)
            root._logo_ref = header_logo  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    if os.name == "nt" and icon_ico.is_file():
        try:
            root.iconbitmap(default=str(icon_ico))
        except Exception:  # noqa: BLE001
            pass

    BG, CARD, FG, DIM, ACCENT, OK, WARN = "#111318", "#1A1D24", "#F3F4F6", "#9CA3AF", "#FF7A1A", "#22C55E", "#F59E0B"

    head = tk.Frame(root, bg=BG, padx=20, pady=16)
    head.pack(fill="x")
    if header_logo is not None:
        tk.Label(head, image=header_logo, bg=BG).pack(side="left", padx=(0, 10))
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

    def do_make_icon():
        status_lbl.config(text="Creating icon…", fg=WARN)
        def bg():
            try:
                create_desktop_launcher(port)
                root.after(0, lambda: status_lbl.config(text="✓ Desktop Icon Ready", fg=OK))
            except Exception:  # noqa: BLE001
                root.after(0, lambda: status_lbl.config(text="Icon failed", fg=WARN))
        threading.Thread(target=bg, daemon=True).start()

    tk.Button(btns, text="▶  Start & Open PeakCut", command=do_start_open, bg=ACCENT, fg="#111318",
              activebackground="#FF9240", font=("Helvetica", 11, "bold"), relief="flat", padx=14, pady=8).pack(side="left", padx=(0, 8))
    tk.Button(btns, text="Stop Server", command=do_stop, bg=CARD, fg=FG,
              activebackground="#272B36", font=("Helvetica", 11), relief="flat", padx=12, pady=8).pack(side="left", padx=(0, 8))
    tk.Button(btns, text="Desktop Icon", command=do_make_icon, bg=CARD, fg=FG,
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
        if status_lbl.cget("text") not in ("✓ Desktop Icon Ready", "Creating icon…"):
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

    if "--no-autostart" not in sys.argv and not server_running(port):
        threading.Thread(target=lambda: launch._start(port), daemon=True).start()

    refresh()
    root.mainloop()
    return True


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if "--make-app" in argv:
        if os.name == "nt":
            made = build_windows_app(install_shortcuts=("--shortcuts" in argv))
            for item in made:
                print(f"Created Windows launcher: {item}")
        else:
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
