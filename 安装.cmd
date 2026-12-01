@echo off
rem Double-click to install Family Ultra Tracker. Paste the invite code from the owner when asked.
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
echo.
pause
