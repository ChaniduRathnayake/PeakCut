@echo off
cd /d "%~dp0"

where powershell >nul 2>&1
if errorlevel 1 goto :nopsh

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\win_setup.ps1"
if errorlevel 1 goto :failed

call "%~dp0Launcher.bat"
exit /b 0

:nopsh
echo [ERROR] Windows PowerShell was not found on PATH.
pause
exit /b 1

:failed
echo.
echo Setup did not finish cleanly. Read the message above and try again.
pause
exit /b 1
