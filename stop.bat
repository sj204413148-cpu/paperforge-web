@echo off
set FOUND=0
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":8848 " ^| findstr "LISTENING"') do (
    echo [PaperForge] Stopping PID=%%a on port 8848 ...
    taskkill /F /PID %%a >nul 2>&1
    set FOUND=1
)
if "%FOUND%"=="0" (
    echo [PaperForge] No process listening on port 8848.
) else (
    echo [PaperForge] Stopped.
)
