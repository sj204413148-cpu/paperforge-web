@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [Wenshu] Creating virtual environment...
    py -3.12 -m venv .venv 2>nul || python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Python 3.10+ not found. Please install Python 3.10+ and retry.
        pause
        exit /b 1
    )
)

.venv\Scripts\python.exe -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.10 or newer is required inside .venv.
    pause
    exit /b 1
)

.venv\Scripts\python.exe -c "import paperforge, fastapi, uvicorn, docx, pypdf, sqlalchemy, alembic, cryptography, jwt, PIL" >nul 2>&1
if errorlevel 1 (
    echo [Wenshu] Installing or repairing dependencies...
    .venv\Scripts\python.exe -m pip install -e .
    if errorlevel 1 (
        echo [ERROR] Failed to install dependencies.
        pause
        exit /b 1
    )
)

if exist "data\.server.pid" (
    set /p OLDPID=<"data\.server.pid"
    if defined OLDPID (
        tasklist /FI "PID eq !OLDPID!" 2>nul | findstr /I "python" >nul 2>&1
        if not errorlevel 1 (
            echo [Wenshu] Server is already running ^(PID=!OLDPID!^) at http://127.0.0.1:8848
            start "" http://127.0.0.1:8848
            exit /b 0
        )
    )
)

netstat -aon | findstr /R ":8848[ ]" | findstr /I "LISTENING" >nul 2>&1
if not errorlevel 1 (
    echo [ERROR] Port 8848 is already occupied by another process. Please free port 8848 first.
    pause
    exit /b 1
)

if not exist "data" mkdir "data"
echo [Wenshu] Starting server at http://127.0.0.1:8848 ...
.venv\Scripts\python.exe -m paperforge.cli serve --host 127.0.0.1 --port 8848 --open
if errorlevel 1 pause
