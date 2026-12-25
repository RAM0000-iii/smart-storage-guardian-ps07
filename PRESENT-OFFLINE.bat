@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================================================
echo   Smart Storage Guardian (PS-07) — Offline Local SQLite Launcher (127.0.0.1:8000)
echo ============================================================================

if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" -B "%~dp0present.py" --offline %*
) else if exist "%~dp0backend\.venv\Scripts\python.exe" (
    "%~dp0backend\.venv\Scripts\python.exe" -B "%~dp0present.py" --offline %*
) else (
    python -B "%~dp0present.py" --offline %*
)

if errorlevel 1 (
    echo.
    echo [ERROR] Offline presentation exited with an error. Check SETUP.txt or port 8000.
    pause
    exit /b 1
)
