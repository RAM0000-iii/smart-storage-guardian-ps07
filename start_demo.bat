@echo off
setlocal
cd /d "%~dp0"

echo ============================================================================
echo   Smart Storage Guardian (AICUXORA 2027 - Agriculture PS-07)
echo   Single-Origin FastAPI + Dashboard + Live WebSocket Server (0.0.0.0:8000)
echo ============================================================================

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
) else if exist "backend\.venv\Scripts\python.exe" (
    "backend\.venv\Scripts\python.exe" -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
) else (
    echo [ERROR] Virtual environment ^(.venv^) not found.
    echo Please follow the first-time setup steps in SETUP.txt:
    echo   python -m venv .venv
    echo   .\.venv\Scripts\python.exe -m pip install --upgrade pip
    echo   .\.venv\Scripts\pip.exe install -r requirements.txt
    echo.
    pause
    exit /b 1
)
