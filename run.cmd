@echo off
setlocal
cd /d "%~dp0"
uv run --locked python manager.py
if errorlevel 1 pause
endlocal
