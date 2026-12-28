@echo off
rem Starts Deska with the bundled, signed Python (no console window).
rem ASCII-only on purpose: cmd.exe reads batch files in the system code page.
if not exist "%~dp0python\pythonw.exe" (
    echo [ERROR] python\pythonw.exe was not found next to this file.
    echo         Extract the whole Deska folder again and keep its contents together.
    pause
    exit /b 1
)
start "" "%~dp0python\pythonw.exe" -I "%~dp0shell\run_deska.py" %*
