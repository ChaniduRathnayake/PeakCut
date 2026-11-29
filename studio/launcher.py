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
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;

[assembly: AssemblyTitle("PeakCut Studio")]
[assembly: AssemblyDescription("PeakCut AI Video Clipping & Multi-Track Studio Launcher")]
[assembly: AssemblyCompany("PeakCut")]
[assembly: AssemblyProduct("PeakCut Studio")]
[assembly: AssemblyVersion("2.1.0.0")]
[assembly: AssemblyFileVersion("2.1.0.0")]

static class PeakCutLauncher
{
    [DllImport("shell32.dll", SetLastError = true)]
    static extern void SetCurrentProcessExplicitAppUserModelID([MarshalAs(UnmanagedType.LPWStr)] string AppID);

    [DllImport("user32.dll")]
    static extern bool SetForegroundWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr FindWindow(string lpClassName, string lpWindowName);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    static string QuoteArg(string a)
    {
        if (string.IsNullOrEmpty(a)) return "\"\"";
        if (a.IndexOfAny(new char[] { ' ', '\t', '"' }) < 0) return a;
        return "\"" + a.Replace("\"", "\\\"") + "\"";
    }

    static bool PythonWorks(string pyExe, string root)
    {
        if (!File.Exists(pyExe)) return false;
        try
        {
            // Check pyvenv.cfg home directory exists on THIS PC first (fast & avoids broken-stub popups)
            string cfg = Path.Combine(root, ".venv", "pyvenv.cfg");
            if (File.Exists(cfg))
            {
                foreach (string line in File.ReadAllLines(cfg))
                {
                    int eq = line.IndexOf('=');
                    if (eq > 0 && line.Substring(0, eq).Trim().Equals("home", StringComparison.OrdinalIgnoreCase))
                    {
                        string homeDir = line.Substring(eq + 1).Trim();
                        if (!Directory.Exists(homeDir)) return false;
                    }
                }
            }
            ProcessStartInfo chk = new ProcessStartInfo();
            chk.FileName = pyExe;
            chk.Arguments = "-c \"import sys\"";
            chk.WorkingDirectory = root;
            chk.UseShellExecute = false;
            chk.CreateNoWindow = true;
            using (Process p = Process.Start(chk))
            {
                if (p == null) return false;
                if (!p.WaitForExit(5000)) { try { p.Kill(); } catch { } return false; }
                return p.ExitCode == 0;
            }
        }
        catch { return false; }
    }

    [STAThread]
    static int Main(string[] args)
    {
        try { SetCurrentProcessExplicitAppUserModelID("app.peakcut.launcher"); } catch { }

        bool quick = false;
        foreach (string a in args) { if (a == "--quick") quick = true; }

        bool createdNew = true;
        using (Mutex mtx = new Mutex(true, "Local\\PeakCutStudioLauncherSingleInstance", out createdNew))
        {
            if (!createdNew && !quick)
            {
                IntPtr existing = FindWindow(null, "PeakCut Studio");
                if (existing == IntPtr.Zero) existing = FindWindow(null, "PeakCut Launcher");
                if (existing != IntPtr.Zero)
                {
                    ShowWindow(existing, 9); // SW_RESTORE
                    SetForegroundWindow(existing);
                    return 0;
                }
            }

            string root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
            string pyw = Path.Combine(root, ".venv", "Scripts", "pythonw.exe");
            string py = Path.Combine(root, ".venv", "Scripts", "python.exe");
            string setup = Path.Combine(root, "setup.bat");

            string argTail = "";
            foreach (string a in args) { argTail += " " + QuoteArg(a); }

            bool venvOk = PythonWorks(py, root);

            ProcessStartInfo psi = new ProcessStartInfo();
            psi.WorkingDirectory = root;
            if (venvOk && File.Exists(pyw))
            {
                psi.FileName = pyw;
                psi.Arguments = "-m studio.launcher" + argTail;
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
            }
            else if (venvOk && File.Exists(py))
            {
                psi.FileName = py;
                psi.Arguments = "-m studio.launcher" + argTail;
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
            }
            else if (File.Exists(setup))
            {
                // .venv is missing OR was copied from another PC: run setup.bat in a visible console to set up / repair!
                psi.FileName = "cmd.exe";
                psi.Arguments = "/c call \"" + setup + "\"";
                psi.UseShellExecute = true;
            }
            else
            {
                MessageBoxW(IntPtr.Zero, "PeakCut virtual environment (.venv) was not found in:\n" + root + "\n\nRun setup.bat first.", "PeakCut Studio", 0x10);
                return 1;
            }

            try
            {
                Process.Start(psi);
            }
            catch (Exception ex)
            {
                MessageBoxW(IntPtr.Zero, "Could not launch PeakCut:\n" + ex.Message, "PeakCut Studio", 0x10);
                return 1;
            }
            return 0;
        }
    }
}
"""

_WIN_SHORTCUT_PS = r"""
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
$made = @()
$raw = $env:PC_FOLDERS
$targets = @()
if ($raw -eq '__AUTO__') {
  $targets += [Environment]::GetFolderPath('Desktop')
  $targets += [Environment]::GetFolderPath('Programs')
} else {
  $targets += $raw.Split('|')
}
foreach ($folder in ($targets | Select-Object -Unique)) {
  if (-not $folder) { continue }
  if (-not (Test-Path $folder)) { continue }
  $path = Join-Path $folder 'PeakCut.lnk'
  $link = $shell.CreateShortcut($path)
  $link.TargetPath = $env:PC_TARGET
  if ($env:PC_ARGS) { $link.Arguments = $env:PC_ARGS }
  $link.WorkingDirectory = $env:PC_ROOT
  if ($env:PC_ICON -and (Test-Path $env:PC_ICON)) { $link.IconLocation = "$($env:PC_ICON),0" }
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


def _write_icns_from_png(png_path: Path, icns_path: Path) -> bool:
    """Write a standard Apple `.icns` icon bundle using PNG-compressed icon chunks (`icp4`..`ic10`).
    Works identically on Windows, macOS, and Linux so `PeakCut.app` is portable in Git."""
    if not png_path.is_file():
        return False
    try:
        import io
        import struct
        from PIL import Image
        src = Image.open(png_path).convert("RGBA")
        chunks = []
        for ostype, px in ((b"icp4", 16), (b"icp5", 32), (b"ic07", 128), (b"ic08", 256), (b"ic09", 512), (b"ic10", 1024)):
            buf = io.BytesIO()
            src.resize((px, px), Image.Resampling.LANCZOS).save(buf, format="PNG", optimize=True)
            data = buf.getvalue()
            chunks.append(ostype + struct.pack(">I", 8 + len(data)) + data)
        body = b"".join(chunks)
        icns_path.write_bytes(b"icns" + struct.pack(">I", 8 + len(body)) + body)
        return True
    except Exception:  # noqa: BLE001
        return False


def build_mac_app(dest_dir: Path = None, force: bool = False) -> Path:
    """Create a portable macOS `PeakCut.app` bundle with PeakCut's square orange winking play-button icon."""
    target_root = Path(dest_dir) if dest_dir else config.ROOT
    app_path = target_root / "PeakCut.app"
    contents = app_path / "Contents"
    macos = contents / "MacOS"
    res = contents / "Resources"
    png = config.ROOT / "web" / "brand" / "app-icon.png"
    icns = res / "AppIcon.icns"
    plist_file = contents / "Info.plist"
    exe = macos / "PeakCut"

    if not force and plist_file.is_file() and exe.is_file() and icns.is_file():
        if target_root == config.ROOT:
            _stamp_mac_icon(png, [app_path, config.ROOT / "Launcher.command", config.ROOT / "start.command", config.ROOT / "setup.command"])
        return app_path

    for d in (macos, res):
        d.mkdir(parents=True, exist_ok=True)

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
    if not icns.is_file():
        _write_icns_from_png(png, icns)

    plist = {
        "CFBundleName": "PeakCut",
        "CFBundleDisplayName": "PeakCut",
        "CFBundleIdentifier": "app.peakcut.launcher",
        "CFBundleVersion": "2.1.0",
        "CFBundleShortVersionString": "2.1",
        "CFBundlePackageType": "APPL",
        "CFBundleExecutable": "PeakCut",
        "CFBundleIconFile": "AppIcon",
        "CFBundleIconName": "AppIcon",
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
    }
    with plist_file.open("wb") as f:
        plistlib.dump(plist, f)

    # Portable relative launcher: resolves the folder containing PeakCut.app on any Mac,
    # never embedding personal paths, and runs setup.command automatically on a fresh clone.
    script = (
        "#!/usr/bin/env bash\n"
        "export PATH=\"/opt/homebrew/opt/ffmpeg-full/bin:/usr/local/opt/ffmpeg-full/bin:/opt/homebrew/bin:/usr/local/bin:$PATH\"\n"
        "ROOT=\"$(cd \"$(dirname \"$0\")/../../..\" && pwd)\"\n"
        "cd \"$ROOT\" || exit 1\n"
        "if [ -x \"$ROOT/.venv/bin/python\" ]; then\n"
        "  exec \"$ROOT/.venv/bin/python\" -m studio.launcher \"$@\"\n"
        "elif [ -f \"$ROOT/setup.command\" ]; then\n"
        "  exec open -a Terminal \"$ROOT/setup.command\"\n"
        "else\n"
        "  exec python3 -m studio.launcher \"$@\"\n"
        "fi\n"
    )
    exe.write_text(script, encoding="utf-8", newline="\n")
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


def build_windows_app(dest_dir: Path = None, install_shortcuts: bool = False, force: bool = False) -> list[Path]:
    """Build native `PeakCut.exe` (with `peakcut.ico`) on Windows and optionally create Desktop/Start Menu shortcuts.
    Leaves an existing `PeakCut.exe` untouched unless `force=True` so Git working trees stay clean for auto-updates."""
    target_root = Path(dest_dir) if dest_dir else config.ROOT
    target_root.mkdir(parents=True, exist_ok=True)
    ico = config.ROOT / "web" / "brand" / "peakcut.ico"
    exe_out = target_root / "PeakCut.exe"
    created: list[Path] = []

    csc = _find_windows_csc()
    if exe_out.is_file() and exe_out.stat().st_size > 2048 and not force:
        created.append(exe_out)
    elif os.name == "nt" and csc:
        tmp_dir = Path(tempfile.mkdtemp(prefix="pc-csc-"))
        try:
            cs_file = tmp_dir / "PeakCutLauncher.cs"
            cs_file.write_text(_WIN_LAUNCHER_CS, encoding="utf-8")
            # /debug- + /deterministic ensures zero host-PC PDB paths or random timestamps are embedded in PeakCut.exe
            cmd = [csc, "/nologo", "/target:winexe", "/optimize+", "/debug-", f"/out:{exe_out}"]
            if ico.is_file():
                cmd.append(f"/win32icon:{ico}")
            cmd.append(str(cs_file))
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=30, creationflags=flags)
            if r.returncode == 0 and exe_out.is_file():
                created.append(exe_out)
            elif r.stderr or r.stdout:
                print(f"[PeakCut] csc.exe warning: {(r.stderr or r.stdout).strip()[:300]}", flush=True)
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
            folders.append("__AUTO__")
        if folders:
            env = {
                **os.environ,
                "PC_FOLDERS": "__AUTO__" if folders == ["__AUTO__"] else "|".join(folders),
                "PC_TARGET": sc_target,
                "PC_ARGS": sc_args,
                "PC_ROOT": str(config.ROOT),
                "PC_ICON": str(exe_out if exe_out.is_file() else ico),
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


def _enable_windows_dpi_awareness() -> None:
    """Enable Per-Monitor v2 High-DPI awareness on Windows 10/11 so fonts and icons never look blurry."""
    if os.name != "nt":
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # type: ignore[attr-defined]
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass


def _apply_windows_dark_titlebar(root) -> None:
    """Apply Windows 10/11 immersive dark mode (`DWMWA_USE_IMMERSIVE_DARK_MODE`) to the Tkinter window caption."""
    if os.name != "nt":
        return
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()  # type: ignore[attr-defined]
        val = ctypes.c_int(1)
        for attr in (20, 19):  # 20 = Win11 / Win10 20H1+, 19 = older Win10
            ctypes.windll.dwmapi.DwmSetWindowAttribute(  # type: ignore[attr-defined]
                hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)
            )
    except Exception:  # noqa: BLE001
        pass


def _read_log_tail(log_file: Path, max_bytes: int = 8192) -> str:
    """Read only the last `max_bytes` of `peakcut.log` so multi-megabyte server logs never slow down the GUI."""
    if not log_file.is_file():
        return "Ready. Click 'Start & Open PeakCut' to begin.\n"
    try:
        with log_file.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes), os.SEEK_SET)
            raw = f.read()
        text = raw.decode("utf-8", errors="replace")
        if size > max_bytes and "\n" in text:
            text = text.split("\n", 1)[1]
        return text[-4000:]
    except OSError:
        return ""


def run_gui(port: int = None) -> bool:
    """Open the native Tkinter PeakCut Control Center window. Returns False if Tkinter is unavailable."""
    _enable_windows_dpi_awareness()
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
    ui_font = "Segoe UI" if os.name == "nt" else "Helvetica"
    mono_font = "Consolas" if os.name == "nt" else "Courier"

    root = tk.Tk()
    root.title("PeakCut Studio")
    win_w, win_h = 640, 480
    scr_w, scr_h = root.winfo_screenwidth(), root.winfo_screenheight()
    pos_x = max(20, (scr_w - win_w) // 2)
    pos_y = max(20, (scr_h - win_h) // 2)
    root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
    root.minsize(580, 430)
    root.configure(bg="#14100E")
    _apply_windows_dark_titlebar(root)

    icon_png = config.ROOT / "web" / "brand" / "app-icon.png"
    icon_ico = config.ROOT / "web" / "brand" / "peakcut.ico"
    header_logo = None
    if icon_png.is_file():
        try:
            _icon_img = tk.PhotoImage(file=str(icon_png))
            if os.name != "nt":
                root.iconphoto(True, _icon_img)
            root._icon_ref = _icon_img  # type: ignore[attr-defined]
            scale = max(1, _icon_img.width() // 36)
            header_logo = _icon_img.subsample(scale, scale)
            root._logo_ref = header_logo  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    if os.name == "nt" and icon_ico.is_file():
        try:
            root.iconbitmap(default=str(icon_ico))
        except Exception:  # noqa: BLE001
            pass

    BG, CARD, FG, DIM, ACCENT, OK, WARN = "#14100E", "#221A16", "#F4EEEA", "#A99A91", "#FF8B33", "#22C55E", "#F59E0B"

    head = tk.Frame(root, bg=BG, padx=22, pady=16)
    head.pack(fill="x")
    if header_logo is not None:
        tk.Label(head, image=header_logo, bg=BG).pack(side="left", padx=(0, 12))
    title_col = tk.Frame(head, bg=BG)
    title_col.pack(side="left")
    tk.Label(title_col, text="PeakCut Studio", font=(ui_font, 16, "bold"), bg=BG, fg=FG, anchor="w").pack(anchor="w")
    tk.Label(title_col, text="AI Clipping · Movie Studio · OpenCut Timeline Editor", font=(ui_font, 9), bg=BG, fg=DIM, anchor="w").pack(anchor="w")

    status_lbl = tk.Label(head, text="Checking…", font=(ui_font, 10, "bold"), bg=CARD, fg=WARN, padx=12, pady=5)
    status_lbl.pack(side="right")

    info = tk.Frame(root, bg=CARD, padx=16, pady=12)
    info.pack(fill="x", padx=22, pady=(0, 12))
    vid_lbl = tk.Label(info, text="Video GPU:  Detecting hardware…", font=(ui_font, 10), bg=CARD, fg=FG, anchor="w")
    vid_lbl.pack(fill="x")
    asr_lbl = tk.Label(info, text="Speech ASR: Detecting hardware…", font=(ui_font, 10), bg=CARD, fg=FG, anchor="w")
    asr_lbl.pack(fill="x", pady=(3, 0))
    addr_lbl = tk.Label(info, text=f"Checking FFmpeg…   ·   http://127.0.0.1:{port}", font=(ui_font, 9), bg=CARD, fg=DIM, anchor="w")
    addr_lbl.pack(fill="x", pady=(4, 0))

    # Warn if running on Windows inside a path > 100 chars (260-char DLL limit)
    if os.name == "nt" and len(str(config.ROOT)) > 100:
        tk.Label(
            info,
            text=f"⚠ Long folder path ({len(str(config.ROOT))} chars). C:\\PeakCut is recommended for speech DLLs.",
            font=(ui_font, 9, "bold"), bg=CARD, fg=WARN, anchor="w",
        ).pack(fill="x", pady=(4, 0))

    upd_bar = tk.Frame(root, bg="#2E2014", padx=14, pady=8)
    upd_txt = tk.Label(upd_bar, text="", font=(ui_font, 9, "bold"), bg="#2E2014", fg="#FFD9BC", anchor="w")
    upd_txt.pack(side="left", fill="x", expand=True)

    def do_launcher_update():
        set_notice("Updating from GitHub…", WARN, 30.0)

        def bg():
            base = f"http://127.0.0.1:{port}"
            if server_running(port):
                try:
                    httpx.post(base + "/api/update/install", headers={"Origin": base}, timeout=8)
                    root.after(0, upd_bar.pack_forget)
                    set_notice("✓ Installing & restarting…", OK, 12.0)
                    return
                except Exception:  # noqa: BLE001
                    pass
            try:
                from . import updates as _upd
                _upd._download()
                root.after(0, upd_bar.pack_forget)
                set_notice("✓ Updated! Starting server…", OK, 5.0)
                launch._start(port)
            except Exception as e:  # noqa: BLE001
                set_notice(f"Update error: {str(e)[:32]}", WARN, 6.0)
        threading.Thread(target=bg, daemon=True).start()

    tk.Button(
        upd_bar, text="Update Now", command=do_launcher_update,
        bg=ACCENT, fg="#1E140E", activebackground="#F27A1F",
        font=(ui_font, 9, "bold"), relief="flat", bd=0, cursor="hand2", padx=10, pady=3,
    ).pack(side="right")

    btns = tk.Frame(root, bg=BG, padx=22)
    btns.pack(fill="x", pady=(0, 12))

    state = {"up": False, "tail": "", "alive": True, "notice_until": 0.0, "upd": None}

    def set_notice(txt: str, color: str, seconds: float = 3.5):
        state["notice_until"] = time.time() + seconds
        root.after(0, lambda: status_lbl.config(text=txt, fg=color))

    def do_start_open():
        set_notice("Starting…", WARN, 8.0)

        def bg():
            if not server_running(port):
                launch._start(port)
                for _ in range(90):
                    if server_running(port):
                        break
                    time.sleep(0.4)
            if server_running(port):
                state["up"] = True
                set_notice("● Running", OK, 1.0)
                launch._window(url)
            else:
                set_notice("Start failed — check log", WARN, 6.0)
        threading.Thread(target=bg, daemon=True).start()

    def do_restart():
        set_notice("Restarting…", WARN, 10.0)

        def bg():
            stop_server(port)
            time.sleep(0.5)
            launch._start(port)
            for _ in range(90):
                if server_running(port):
                    state["up"] = True
                    set_notice("● Running", OK, 1.5)
                    return
                time.sleep(0.4)
            set_notice("Restart timed out", WARN, 5.0)
        threading.Thread(target=bg, daemon=True).start()

    def do_stop():
        set_notice("Stopping…", WARN, 5.0)

        def bg():
            stop_server(port)
            state["up"] = False
            set_notice("○ Stopped", DIM, 1.0)
        threading.Thread(target=bg, daemon=True).start()

    def do_make_icon():
        set_notice("Creating icon…", WARN, 10.0)

        def bg():
            try:
                create_desktop_launcher(port)
                set_notice("✓ Desktop & Start Menu Ready", OK, 4.0)
            except Exception:  # noqa: BLE001
                set_notice("Shortcut failed", WARN, 4.0)
        threading.Thread(target=bg, daemon=True).start()

    def mk_btn(parent, text, cmd, primary=False):
        b = tk.Button(
            parent, text=text, command=cmd,
            bg=ACCENT if primary else CARD,
            fg="#1E140E" if primary else FG,
            activebackground="#F27A1F" if primary else "#312520",
            activeforeground="#1E140E" if primary else FG,
            font=(ui_font, 10, "bold" if primary else "normal"),
            relief="flat", bd=0, cursor="hand2",
            padx=14 if primary else 11, pady=7,
        )
        b.pack(side="left", padx=(0, 7))
        return b

    mk_btn(btns, "▶  Start & Open Studio", do_start_open, primary=True)
    mk_btn(btns, "Restart", do_restart)
    mk_btn(btns, "Stop", do_stop)
    mk_btn(btns, "Desktop Icon", do_make_icon)
    mk_btn(btns, "Data Folder", lambda: open_folder(config.DATA_DIR))

    tk.Label(root, text="Server Activity Log", font=(ui_font, 9, "bold"), bg=BG, fg=DIM, anchor="w", padx=22).pack(fill="x")
    log_box = scrolledtext.ScrolledText(
        root, height=10, bg="#0D0A08", fg="#E5DDD7", insertbackground=FG,
        font=(mono_font, 9), relief="flat", bd=0, padx=10, pady=8,
    )
    log_box.pack(fill="both", expand=True, padx=22, pady=(4, 18))
    log_box.config(state="disabled")

    # Detect GPU / FFmpeg hardware asynchronously so window opens instantaneously
    def load_hw_bg():
        try:
            hw = hardware_summary()
            ff_txt = "FFmpeg: Ready" if hw["ffmpeg"] else "FFmpeg: Missing (run setup.bat)"

            def apply_hw():
                if not state["alive"]:
                    return
                vid_lbl.config(text=f"Video GPU:  {hw['video']}")
                asr_lbl.config(text=f"Speech ASR: {hw['speech']}")
                addr_lbl.config(text=f"{ff_txt}   ·   http://127.0.0.1:{port}")
            root.after(0, apply_hw)
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=load_hw_bg, daemon=True).start()

    # Background health, log tail & GitHub update watcher (zero main-thread HTTP blocking!)
    def monitor_loop():
        from . import updates as _upd
        ticks = 0
        while state["alive"]:
            state["up"] = server_running(port)
            state["tail"] = _read_log_tail(log_file)
            if ticks % 45 == 0:
                try:
                    state["upd"] = _upd.check()
                except Exception:  # noqa: BLE001
                    pass
            ticks += 1
            time.sleep(1.2)

    threading.Thread(target=monitor_loop, daemon=True).start()

    last_tail = [""]
    shown_upd = [""]

    def paint_ui():
        if not state["alive"]:
            return
        if time.time() >= state["notice_until"]:
            status_lbl.config(text="● Running" if state["up"] else "○ Stopped", fg=OK if state["up"] else DIM)
        u = state.get("upd")
        u_key = u["latest"] if isinstance(u, dict) and u.get("latest") else ""
        if u_key != shown_upd[0]:
            shown_upd[0] = u_key
            if u_key:
                behind_s = f"{u['behind']} new commit{'s' if u['behind'] != 1 else ''}" if u.get("behind") else f"commit {u_key}"
                upd_txt.config(text=f"⬆ Update available on {u.get('repo', 'GitHub')} ({behind_s})")
                upd_bar.pack(fill="x", padx=22, pady=(0, 10), before=btns)
            else:
                upd_bar.pack_forget()
        tail = state["tail"]
        if tail and tail != last_tail[0]:
            last_tail[0] = tail
            log_box.config(state="normal")
            log_box.delete("1.0", "end")
            log_box.insert("end", tail)
            log_box.see("end")
            log_box.config(state="disabled")
        root.after(600, paint_ui)

    def on_close():
        state["alive"] = False
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)

    if "--no-autostart" not in sys.argv and not server_running(port):
        threading.Thread(target=lambda: launch._start(port), daemon=True).start()

    paint_ui()
    root.mainloop()
    return True


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    for _flag, _name in (("--data", "PEAKCUT_DATA"), ("--models", "PEAKCUT_MODELS")):
        if _flag in argv[:-1]:
            os.environ[_name] = argv[argv.index(_flag) + 1]
    if "--make-app" in argv:
        rebuild = "--rebuild" in argv
        if os.name == "nt":
            made = build_windows_app(install_shortcuts=("--shortcuts" in argv), force=rebuild)
            for item in made:
                print(f"Created Windows launcher: {item}")
        else:
            app = build_mac_app(force=rebuild)
            print(f"Created macOS app bundle: {app}")
        return 0
    port = int(argv[argv.index("--port") + 1]) if "--port" in argv else config.PORT
    if "--quick" in argv:
        launch.main(argv)
        return 0
    if not run_gui(port):
        launch.main(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
