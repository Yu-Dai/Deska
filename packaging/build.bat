@echo off
rem ============================================================
rem  Deska build - double-click this file.
rem  It runs packaging\build.ps1 and keeps the window open at the
rem  end, so you can always read the result or the error.
rem  This file is ASCII-only on purpose: cmd.exe reads batch files
rem  in the system code page, so Chinese text here would break.
rem ============================================================
setlocal
title Deska build
cd /d "%~dp0"

if not exist "%~dp0build.ps1" (
    echo [ERROR] build.ps1 was not found next to this file.
    echo         Keep build.bat inside the "packaging" folder of Deska.
    goto :end
)

rem An old copy of build.ps1 has no "0/5" step and fails with garbled text.
findstr /c:"0/5" "%~dp0build.ps1" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] This Deska folder is an OLD download.
    echo         Download the ZIP again from GitHub ^(branch
    echo         claude/windows-floating-agent-design-o4q0if^), extract it
    echo         to a NEW folder, and run build.bat from there.
    goto :end
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build.ps1" %*
set "RESULT=%ERRORLEVEL%"
echo.
echo ============================================================
if "%RESULT%"=="0" (
    echo  BUILD FINISHED.  Output folder: dist\Deska
) else (
    echo  BUILD FAILED ^(exit code %RESULT%^).
    echo  Scroll up to read the message, take a photo of it, and report it.
)
echo ============================================================

:end
echo.
echo Press any key to close this window.
pause >nul
endlocal
