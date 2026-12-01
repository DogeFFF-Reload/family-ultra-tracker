@echo off
rem Owner one-click setup: creates the family sheet, deploys it and installs the plugin here.
rem Later updates: run this again with --update
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 tools\owner_setup.py %*
) else (
  python tools\owner_setup.py %*
)
echo.
pause
