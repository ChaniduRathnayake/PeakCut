@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo First-time setup has not run yet. Running setup.bat...
    call "%~dp0setup.bat"
    exit /b %errorlevel%
)

echo Starting PeakCut (close this window or press Ctrl+C to stop)...
".venv\Scripts\python.exe" -m studio.server
if errorlevel 1 pause
