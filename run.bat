@echo off
setlocal
cd /d "%~dp0"

echo Installing/syncing dependencies...
uv sync
if errorlevel 1 (
    echo Failed to sync dependencies. Make sure uv is installed.
    pause
    exit /b 1
)

echo Running database migrations...
uv run alembic upgrade head
if errorlevel 1 (
    echo Migration failed.
    pause
    exit /b 1
)

echo Starting Plan4U at http://127.0.0.1:8000 ...
start "" http://127.0.0.1:8000
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
