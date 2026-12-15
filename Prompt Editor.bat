@echo off
title Project Sovereign - Dialogue Prompt Workbench
REM The folder rides into PowerShell by environment, never inside a quoted string:
REM a path with an apostrophe in it (C:\Users\O'Brien\...) would end the string.
set "SOV_ROOT=%~dp0"
cd /d "%~dp0"

echo ============================================================
echo        PROJECT SOVEREIGN - DIALOGUE PROMPT WORKBENCH
echo ============================================================
echo.
echo Launching Dialogue Prompt Workbench...
echo.

powershell -NoProfile -Command "& ($env:SOV_ROOT+'backend\.venv\Scripts\python.exe') ($env:SOV_ROOT+'backend\prompt_bench.py')"

if errorlevel 1 (
    echo.
    echo Something went wrong while running prompt_bench.py.
    pause
)
