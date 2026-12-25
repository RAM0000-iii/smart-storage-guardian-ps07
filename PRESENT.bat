@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================================================
echo   Smart Storage Guardian (PS-07) — Live Presentation Launcher (127.0.0.1:8000)
echo ============================================================================

if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" -B "%~dp0present.py" %*
) else if exist "%~dp0backend\.venv\Scripts\python.exe" (
    "%~dp0backend\.venv\Scripts\python.exe" -B "%~dp0present.py" %*
) else (
    python -B "%~dp0present.py" %*
)

if errorlevel 1 (
    echo.
    echo [ERROR] Server exited with an error. Check SETUP.txt for Python 3.10+ venv setup
    echo or ensure port 8000 is free.
    pause
    exit /b 1
)
