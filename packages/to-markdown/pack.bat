@echo off
rem Double-click to pack this skill into ..\dist\<skill>.zip for upload.
rem The skill name is the name of this folder. This file itself is left out of the ZIP.
rem This file is ASCII-only on purpose: cmd.exe reads batch files in the system code page.
setlocal
for %%I in ("%~dp0.") do set "SKILL=%%~nxI"
cd /d "%~dp0.."
node tools\pack-skill.js "%SKILL%"
echo.
pause
