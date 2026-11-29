@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo === PeakCut Windows Setup ===
echo.

:: Warn if placed in a deep path (Windows 260-character DLL limit)
set "HERE=%CD%"
if not "!HERE:~95,1!"=="" (
    echo [WARNING] This folder path is quite long:
    echo   !HERE!
    echo Windows cannot load speech libraries when paths pass 260 characters.
    echo Recommended folder: C:\peakcut
    echo.
)

:: Link to GitHub repo for one-click Updates if unpacked from a Release ZIP and git is installed
if not exist ".git" (
    where git >nul 2>&1
    if not errorlevel 1 (
        echo Linking folder to ChaniduRathnayake/PeakCut for one-click updates...
        git init -b main >nul 2>&1
        git remote add origin https://github.com/ChaniduRathnayake/PeakCut.git >nul 2>&1
        git fetch --depth=1 origin main >nul 2>&1 && git branch --set-upstream-to=origin/main main >nul 2>&1 && git reset --mixed origin/main >nul 2>&1
    )
)

:: Check / install ffmpeg
where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo ffmpeg not found on PATH. Installing via winget...
    winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
)

:: Find Python 3.10+ (prefer 3.12 / 3.11)
set "PY="
for %%C in ("py -3.12" "py -3.11" "py -3.13" "python") do (
    if not defined PY (
        %%~C -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
        if not errorlevel 1 set "PY=%%~C"
    )
)

if not defined PY (
    echo Python 3.10+ not found. Installing Python 3.12 via winget...
    winget install --id Python.Python.3.12 -e --accept-source-agreements --accept-package-agreements
    if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
        set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    ) else (
        echo Please close this window and double-click setup.bat again so Windows refreshes PATH.
        pause
        exit /b 1
    )
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment ^(.venv^)...
    !PY! -m venv .venv
    if errorlevel 1 (
        echo Failed to create .venv.
        pause
        exit /b 1
    )
)

echo Installing Python packages...
".venv\Scripts\python.exe" -m pip install --upgrade pip -q
".venv\Scripts\pip.exe" install -r requirements.txt
if errorlevel 1 (
    echo Package installation failed. Check your internet connection and try again.
    pause
    exit /b 1
)

:: Offer NVIDIA GPU speech-to-text when an NVIDIA card is present
where nvidia-smi >nul 2>&1
if not errorlevel 1 (
    echo.
    echo NVIDIA graphics card detected. Video rendering will use NVENC automatically.
    set "USE_GPU=Y"
    set /p "USE_GPU=Also install CUDA libraries for faster GPU speech-to-text? [Y/n]: "
    if /i not "!USE_GPU!"=="N" (
        echo Installing GPU speech libraries ^(CUDA 12 + cuDNN 9^)...
        ".venv\Scripts\pip.exe" install --upgrade --force-reinstall "sherpa-onnx==2.0.1+cuda12.cudnn9.onnxruntime1.28.2" -f https://k2-fsa.github.io/sherpa/onnx/cuda.html && ".venv\Scripts\pip.exe" install -r requirements-gpu.txt
        if errorlevel 1 (
            echo GPU wheel could not be installed for this Python version; keeping CPU speech ^(still fast, and NVENC video rendering still uses your GPU^).
            ".venv\Scripts\pip.exe" install --force-reinstall "sherpa-onnx==2.0.1"
        )
    )
)

echo.
echo Checking English speech model ^(about 480 MB on first run^)...
".venv\Scripts\python.exe" -m studio.fetch_model

echo.
echo Building PeakCut.exe Windows launcher and Desktop / Start Menu shortcuts...
".venv\Scripts\python.exe" -m studio.launcher --make-app --shortcuts

echo.
echo Setup complete! Double-click PeakCut.exe, Launcher.bat, or your Desktop PeakCut icon any time.
pause
call "%~dp0Launcher.bat"
