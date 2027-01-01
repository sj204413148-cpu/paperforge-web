@echo off
setlocal
set FOUND=0
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":8848 " ^| findstr "LISTENING"') do (
    wmic process where "ProcessId=%%a" get CommandLine 2>nul | findstr /I "paperforge" >nul 2>&1
    if not errorlevel 1 (
        echo [Wenshu] Stopping PaperForge PID=%%a on port 8848 ...
        taskkill /F /PID %%a >nul 2>&1
        set FOUND=1
    ) else (
        echo [WARN] Port 8848 PID=%%a does not appear to be PaperForge; refusing to kill.
    )
)
if "%FOUND%"=="0" (
    echo [Wenshu] No PaperForge process stopped on port 8848.
) else (
    if exist "data\.server.pid" del /q "data\.server.pid" >nul 2>&1
    echo [Wenshu] Stopped.
)
