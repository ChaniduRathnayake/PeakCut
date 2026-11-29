@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    call "%~dp0setup.bat"
    exit /b %errorlevel%
)

if not exist "PeakCut.exe" (
    ".venv\Scripts\python.exe" -m studio.launcher --make-app >nul 2>&1
)

if exist "PeakCut.exe" (
    start "" "%~dp0PeakCut.exe" %*
) else if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -m studio.launcher %*
) else (
    ".venv\Scripts\python.exe" -m studio.launcher %*
)
