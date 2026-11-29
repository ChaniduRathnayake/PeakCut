# PeakCut Windows First-Time & Cross-PC Setup Engine
# Invoked by setup.bat with: powershell -NoProfile -ExecutionPolicy Bypass -File tools\win_setup.ps1
$ErrorActionPreference = 'Continue'

$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $Root

Write-Host ''
Write-Host '========================================================' -ForegroundColor DarkYellow
Write-Host '  PeakCut Studio - Windows Setup & Environment Repair   ' -ForegroundColor Yellow
Write-Host '========================================================' -ForegroundColor DarkYellow
Write-Host "Folder: $Root"
Write-Host ''

if ($Root.Length -gt 95) {
    Write-Host '[WARNING] This folder path is over 95 characters long:' -ForegroundColor Yellow
    Write-Host "  $Root" -ForegroundColor Yellow
    Write-Host 'Windows cannot load speech/CUDA DLLs if paths exceed 260 characters.' -ForegroundColor Yellow
    Write-Host 'Recommended location: C:\PeakCut' -ForegroundColor Cyan
    Write-Host ''
}

# 1. Remove Windows "Mark of the Web" (Zone.Identifier) on unpacked ZIP files so SmartScreen never blocks PeakCut.exe
try {
    Get-ChildItem -LiteralPath $Root -Recurse -File -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue
} catch {}

function Refresh-SessionPath {
    $machinePath = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $userPath    = [Environment]::GetEnvironmentVariable('Path', 'User')
    $combined    = @($machinePath, $userPath) -join ';'

    # Also include common WinGet FFmpeg & Python install folders immediately
    $extra = @(
        Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312'
        Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\Scripts'
        Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311'
        Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\Scripts'
        'C:\Program Files\Python312'
        'C:\Program Files\Python311'
        'C:\ffmpeg\bin'
    )
    $wingetPkgs = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages'
    if (Test-Path -LiteralPath $wingetPkgs) {
        Get-ChildItem -LiteralPath $wingetPkgs -Directory -Filter '*FFmpeg*' -ErrorAction SilentlyContinue | ForEach-Object {
            Get-ChildItem -LiteralPath $_.FullName -Recurse -Filter 'ffmpeg.exe' -ErrorAction SilentlyContinue | ForEach-Object {
                $extra += $_.DirectoryName
            }
        }
    }
    foreach ($p in $extra) {
        if ($p -and (Test-Path -LiteralPath $p) -and ($combined -notlike "*$p*")) {
            $combined = "$p;$combined"
        }
    }
    $env:Path = $combined
}

Refresh-SessionPath

# 2. Link unpacked Release ZIP to GitHub repo if git is available (enables one-click Updates)
if (-not (Test-Path -LiteralPath (Join-Path $Root '.git'))) {
    if (Get-Command git -ErrorAction SilentlyContinue) {
        Write-Host 'Linking folder to ChaniduRathnayake/PeakCut for one-click updates...' -ForegroundColor Gray
        git init -b main *> $null
        git remote add origin https://github.com/ChaniduRathnayake/PeakCut.git *> $null
        git fetch --depth=1 origin main *> $null
        if ($LASTEXITCODE -eq 0) {
            git reset --mixed origin/main *> $null
            git branch --set-upstream-to=origin/main main *> $null
        }
    }
}

# 3. Ensure FFmpeg is installed
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Host 'FFmpeg not found. Installing FFmpeg...' -ForegroundColor Cyan
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
        Refresh-SessionPath
    }
    if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
        Write-Host '[NOTE] FFmpeg was not yet detected on PATH. Downloading portable FFmpeg into PeakCut...' -ForegroundColor Yellow
        try {
            $ffZip = Join-Path $env:TEMP 'peakcut-ffmpeg.zip'
            $ffExtract = Join-Path $Root 'tools\ffmpeg-win'
            Invoke-WebRequest -Uri 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' -OutFile $ffZip -UseBasicParsing
            if (Test-Path -LiteralPath $ffExtract) { Remove-Item -LiteralPath $ffExtract -Recurse -Force }
            Expand-Archive -LiteralPath $ffZip -DestinationPath $ffExtract -Force
            Remove-Item -LiteralPath $ffZip -Force -ErrorAction SilentlyContinue
            $ffBin = Get-ChildItem -LiteralPath $ffExtract -Recurse -Filter 'ffmpeg.exe' | Select-Object -First 1
            if ($ffBin) {
                $env:Path = "$($ffBin.DirectoryName);$env:Path"
                $userP = [Environment]::GetEnvironmentVariable('Path', 'User')
                if ($userP -notlike "*$($ffBin.DirectoryName)*") {
                    [Environment]::SetEnvironmentVariable('Path', "$($ffBin.DirectoryName);$userP", 'User')
                }
                Write-Host "Portable FFmpeg installed at $($ffBin.DirectoryName)" -ForegroundColor Green
            }
        } catch {
            Write-Host "[WARNING] Could not auto-download FFmpeg: $($_.Exception.Message)" -ForegroundColor Yellow
            Write-Host 'Install manually with: winget install Gyan.FFmpeg' -ForegroundColor Yellow
        }
    }
}

# 4. Find a REAL working Python 3.10 - 3.13 on THIS PC (ignoring WindowsApps Microsoft Store stub)
function Find-WorkingPython {
    # Check py.exe launcher first
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($ver in @('-3.12', '-3.11', '-3.13', '-3.10')) {
            $exePath = & py $ver -c "import sys; assert sys.version_info >= (3, 10); print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $exePath -and (Test-Path -LiteralPath $exePath.Trim()) -and ($exePath -notmatch 'WindowsApps')) {
                return $exePath.Trim()
            }
        }
    }
    # Check direct Python locations & PATH
    $candidates = @(
        Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
        Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'
        Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'
        'C:\Program Files\Python312\python.exe'
        'C:\Program Files\Python311\python.exe'
    )
    Get-Command python -All -ErrorAction SilentlyContinue | ForEach-Object {
        if ($_.Source -and $_.Source -notmatch 'WindowsApps') {
            $candidates += $_.Source
        }
    }
    foreach ($c in $candidates) {
        if ($c -and (Test-Path -LiteralPath $c)) {
            $ok = & $c -c "import sys; print('OK' if sys.version_info >= (3, 10) else 'OLD')" 2>$null
            if ($LASTEXITCODE -eq 0 -and $ok -match 'OK') {
                return $c
            }
        }
    }
    return $null
}

$SysPython = Find-WorkingPython
if (-not $SysPython) {
    Write-Host 'Python 3.10+ not found on this PC. Installing Python 3.12...' -ForegroundColor Cyan
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install --id Python.Python.3.12 -e --accept-source-agreements --accept-package-agreements
        Refresh-SessionPath
        $SysPython = Find-WorkingPython
    }
    if (-not $SysPython) {
        Write-Host 'Downloading official Python 3.12.8 installer from python.org...' -ForegroundColor Cyan
        try {
            $pyInst = Join-Path $env:TEMP 'python-3.12.8-amd64.exe'
            Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe' -OutFile $pyInst -UseBasicParsing
            Start-Process -FilePath $pyInst -ArgumentList '/quiet', 'InstallAllUsers=0', 'PrependPath=1', 'Include_test=0', 'Include_tcltk=1' -Wait
            Remove-Item -LiteralPath $pyInst -Force -ErrorAction SilentlyContinue
            Refresh-SessionPath
            $SysPython = Find-WorkingPython
        } catch {
            Write-Host "[ERROR] Automatic Python download failed: $($_.Exception.Message)" -ForegroundColor Red
        }
    }
}

if (-not $SysPython) {
    Write-Host ''
    Write-Host '[ERROR] Python 3.11 or 3.12 could not be installed automatically.' -ForegroundColor Red
    Write-Host 'Please install Python 3.12 from https://www.python.org/downloads/ (tick "Add python.exe to PATH"), then run setup.bat again.' -ForegroundColor Yellow
    exit 1
}

Write-Host "Using Python: $SysPython" -ForegroundColor Green

# 5. Validate existing .venv — if copied from another PC (broken paths in .venv\Scripts\*.exe), wipe & rebuild!
$VenvDir = Join-Path $Root '.venv'
$VenvPy  = Join-Path $VenvDir 'Scripts\python.exe'
$VenvCfg = Join-Path $VenvDir 'pyvenv.cfg'
$NeedFreshVenv = $true

if ((Test-Path -LiteralPath $VenvPy) -and (Test-Path -LiteralPath $VenvCfg)) {
    $cfgHomeOk = $true
    $cfgLines = Get-Content -LiteralPath $VenvCfg -ErrorAction SilentlyContinue
    foreach ($ln in $cfgLines) {
        if ($ln -match '^\s*home\s*=\s*(.+)$') {
            $homeDir = $Matches[1].Trim()
            if (-not (Test-Path -LiteralPath $homeDir)) {
                $cfgHomeOk = $false
            }
        }
    }
    if ($cfgHomeOk) {
        $probe = & $VenvPy -c "import sys; print('VENV_OK')" 2>$null
        if ($LASTEXITCODE -eq 0 -and $probe -match 'VENV_OK') {
            $NeedFreshVenv = $false
        }
    }
    if ($NeedFreshVenv) {
        Write-Host '[Repair] Existing .venv belongs to another PC — removing stale .venv and building a clean one for this PC...' -ForegroundColor Yellow
        cmd /c "rmdir /s /q `"$VenvDir`"" *> $null
        if (Test-Path -LiteralPath $VenvDir) {
            Remove-Item -LiteralPath $VenvDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

if ($NeedFreshVenv) {
    Write-Host 'Creating virtual environment (.venv) for this PC...' -ForegroundColor Cyan
    & $SysPython -m venv $VenvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $VenvPy)) {
        Write-Host '[ERROR] Failed to create .venv.' -ForegroundColor Red
        exit 1
    }
}

# 6. Install Python dependencies using `python -m pip` (never relies on hardcoded pip.exe launcher)
Write-Host ''
Write-Host 'Installing PeakCut Python packages (this may take a couple of minutes on first run)...' -ForegroundColor Cyan
& $VenvPy -m pip install --upgrade pip -q
& $VenvPy -m pip install -r (Join-Path $Root 'requirements.txt')
if ($LASTEXITCODE -ne 0) {
    Write-Host '[ERROR] Package installation failed. Check your internet connection and run setup.bat again.' -ForegroundColor Red
    exit 1
}

# 7. Offer NVIDIA CUDA GPU acceleration if an NVIDIA GPU is present
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    Write-Host ''
    Write-Host 'NVIDIA graphics card detected! Hardware NVENC video rendering is enabled automatically.' -ForegroundColor Green
    $ans = Read-Host 'Also install NVIDIA CUDA 12 libraries for faster GPU speech-to-text? [Y/n]'
    if ($ans -eq '' -or $ans -match '^[Yy]') {
        Write-Host 'Installing GPU speech libraries (CUDA 12 + cuDNN 9)...' -ForegroundColor Cyan
        & $VenvPy -m pip install --upgrade --force-reinstall 'sherpa-onnx==2.0.1+cuda12.cudnn9.onnxruntime1.28.2' -f 'https://k2-fsa.github.io/sherpa/onnx/cuda.html'
        if ($LASTEXITCODE -eq 0) {
            & $VenvPy -m pip install -r (Join-Path $Root 'requirements-gpu.txt')
        } else {
            Write-Host 'CUDA wheel unavailable for this Python build; keeping CPU speech (NVENC GPU video encoding remains active).' -ForegroundColor Yellow
            & $VenvPy -m pip install --force-reinstall 'sherpa-onnx==2.0.1'
        }
    }
}

# 8. Download English speech model if not yet present
Write-Host ''
Write-Host 'Checking offline English speech model (~480 MB on first run)...' -ForegroundColor Cyan
& $VenvPy -m studio.fetch_model

# 9. Always compile a fresh native PeakCut.exe on this PC & create Desktop / Start Menu shortcuts
Write-Host ''
Write-Host 'Building native PeakCut.exe launcher and Desktop / Start Menu shortcuts for this PC...' -ForegroundColor Cyan
& $VenvPy -m studio.launcher --make-app --rebuild --shortcuts
if (Test-Path -LiteralPath (Join-Path $Root 'PeakCut.exe')) {
    Write-Host 'PeakCut.exe built successfully!' -ForegroundColor Green
} else {
    Write-Host '[NOTE] .NET csc.exe was not found; PeakCut will launch via Launcher.bat / pythonw.exe.' -ForegroundColor Yellow
}

Write-Host ''
Write-Host '========================================================' -ForegroundColor Green
Write-Host '  Setup Complete! Launching PeakCut Studio...           ' -ForegroundColor Green
Write-Host '  Next time, double-click PeakCut.exe or Desktop icon.  ' -ForegroundColor Green
Write-Host '========================================================' -ForegroundColor Green
exit 0
