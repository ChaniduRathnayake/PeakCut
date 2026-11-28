@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    call "%~dp0setup.bat"
    exit /b %errorlevel%
)

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -m studio.launcher %*
) else (
    ".venv\Scripts\python.exe" -m studio.launcher %*
)
