@echo off
cd /d "%~dp0"

:: Verify .venv exists AND actually runs on THIS PC (not copied from another PC)
if not exist ".venv\Scripts\python.exe" goto :needsetup
".venv\Scripts\python.exe" -c "import studio.server" >nul 2>&1
if errorlevel 1 goto :needsetup

:: Ensure portable FFmpeg installed by setup is on PATH if present
for /d %%D in ("%~dp0tools\ffmpeg-win\*") do (
    if exist "%%~fD\bin\ffmpeg.exe" set "PATH=%%~fD\bin;%PATH%"
)

echo Starting PeakCut Studio on http://127.0.0.1:8765 (press Ctrl+C to stop)...
".venv\Scripts\python.exe" -m studio.server
if errorlevel 1 goto :crashed
exit /b 0

:needsetup
echo PeakCut needs first-time setup (or environment repair) on this PC. Running setup.bat...
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\win_setup.ps1"
if errorlevel 1 goto :crashed
echo.
echo Starting PeakCut Studio on http://127.0.0.1:8765 (press Ctrl+C to stop)...
".venv\Scripts\python.exe" -m studio.server
if errorlevel 1 goto :crashed
exit /b 0

:crashed
echo.
echo PeakCut stopped with an error. Check the message above.
pause
exit /b 1
