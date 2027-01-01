@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [PaperForge] Creating virtual environment...
    py -3.12 -m venv .venv 2>nul || python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Python 3.10+ not found. Please install Python 3.10+ and retry.
        pause
        exit /b 1
    )
    echo [PaperForge] Installing dependencies...
    .venv\Scripts\python.exe -m pip install -e .
    if errorlevel 1 (
        echo [ERROR] Failed to install dependencies.
        pause
        exit /b 1
    )
)

netstat -aon | findstr ":8848 " | findstr "LISTENING" >nul 2>&1
if not errorlevel 1 (
    echo [PaperForge] Server is already running at http://127.0.0.1:8848
    start "" http://127.0.0.1:8848
    exit /b 0
)

echo [PaperForge] Starting server at http://127.0.0.1:8848 ...
.venv\Scripts\python.exe -m paperforge.cli serve --host 127.0.0.1 --port 8848 --open
if errorlevel 1 pause
