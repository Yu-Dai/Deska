@echo off
rem Runs the Deska environment check and shows the report in this window.
chcp 65001 >nul
if not exist "%~dp0python\python.exe" (
    echo [ERROR] python\python.exe was not found next to this file.
    pause
    exit /b 1
)
"%~dp0python\python.exe" -I -X utf8 "%~dp0shell\run_deska.py" --check
echo.
pause
