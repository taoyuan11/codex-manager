@echo off
setlocal
cd /d "%~dp0"
uv run --locked ruff check codex_manager tests scripts manager.py updater.py || exit /b 1
uv run --locked python -m pytest -q %* || exit /b 1
uv run --locked python manager.py --self-test || exit /b 1
endlocal
