@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set FOUND=0

if exist "data\.server.pid" (
    set /p TARGETPID=<"data\.server.pid"
    if defined TARGETPID (
        powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process -Filter \"ProcessId=!TARGETPID!\" -ErrorAction SilentlyContinue; if ($p -and $p.CommandLine -match 'paperforge') { Stop-Process -Id $p.ProcessId -Force; exit 0 } else { exit 1 }" >nul 2>&1
        if not errorlevel 1 (
            echo [Wenshu] Stopped PaperForge PID=!TARGETPID!
            set FOUND=1
        )
    )
)

if "!FOUND!"=="0" (
    for /f "tokens=5" %%a in ('netstat -aon ^| findstr /R ":8848[ ]" ^| findstr /I "LISTENING"') do (
        powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process -Filter \"ProcessId=%%a\" -ErrorAction SilentlyContinue; if ($p -and $p.CommandLine -match 'paperforge') { Stop-Process -Id $p.ProcessId -Force; exit 0 } else { exit 1 }" >nul 2>&1
        if not errorlevel 1 (
            echo [Wenshu] Stopped PaperForge PID=%%a on port 8848
            set FOUND=1
        ) else (
            echo [WARN] Port 8848 PID=%%a does not appear to be PaperForge; refusing to kill.
        )
    )
)

if "!FOUND!"=="0" (
    echo [Wenshu] No PaperForge process stopped on port 8848.
) else (
    if exist "data\.server.pid" del /q "data\.server.pid" >nul 2>&1
    echo [Wenshu] Stopped.
)
