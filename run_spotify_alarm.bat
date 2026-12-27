@echo off
cd /d "%~dp0" || exit /b 1
set "MODE="
if /i "%~1"=="--scheduled" set "MODE=--scheduled"
".venv\Scripts\python.exe" "play_friday_devotional.py" %MODE% >> "run.log" 2>&1 || exit /b 1
exit /b %ERRORLEVEL%
