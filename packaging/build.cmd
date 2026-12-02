@echo off
rem Double-click this file to build Deska. It only starts packaging\build.ps1.
rem This file is kept ASCII-only on purpose: cmd.exe reads batch files in the system code page.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build.ps1" %*
echo.
if errorlevel 1 (echo Build FAILED. Scroll up to see the message.) else (echo Build finished.)
pause
