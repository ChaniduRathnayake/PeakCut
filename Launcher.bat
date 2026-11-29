@echo off
cd /d "%~dp0"

:: Verify .venv exists AND belongs to THIS PC (catches copied .venv from another PC!)
if not exist ".venv\Scripts\python.exe" goto :runsetup
".venv\Scripts\python.exe" -c "import sys" >nul 2>&1
if errorlevel 1 goto :runsetup

if not exist "PeakCut.exe" (
    ".venv\Scripts\python.exe" -m studio.launcher --make-app --rebuild >nul 2>&1
)

if exist "PeakCut.exe" goto :useexe
if exist ".venv\Scripts\pythonw.exe" goto :usepyw
".venv\Scripts\python.exe" -m studio.launcher %*
if errorlevel 1 pause
exit /b %errorlevel%

:useexe
start "" "%~dp0PeakCut.exe" %*
exit /b 0

:usepyw
start "" "%~dp0.venv\Scripts\pythonw.exe" -m studio.launcher %*
exit /b 0

:runsetup
echo PeakCut environment is not set up for this PC yet. Running setup.bat...
call "%~dp0setup.bat"
exit /b %errorlevel%
