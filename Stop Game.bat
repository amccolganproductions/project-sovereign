@echo off
title Project Sovereign - Stop
REM The folder rides into PowerShell by environment, never inside a quoted string:
REM a path with an apostrophe in it (C:\Users\O'Brien\...) would end the string.
set "SOV_ROOT=%~dp0"
echo Closing Project Sovereign (backend, client, model)...

REM ASK FIRST, KILL SECOND. Stop-Process -Force is TerminateProcess: no atexit,
REM no finally, Kuzu never closes and the session stays stranded in
REM world.kuzu.wal. /api/quit drains the server, folds the wal back into
REM world.kuzu and stops Gemma on the way out. We give it a few seconds and
REM only then force what is left - a wedged server should still be killable.
echo Asking the realm to close itself...
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -Method POST -Uri http://127.0.0.1:8000/api/quit -Body '{}' -ContentType 'application/json' -TimeoutSec 5 | Out-Null } catch { }" >nul 2>&1

powershell -NoProfile -Command "for($i=0;$i -lt 40;$i++){ if (-not (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue)) { exit 0 }; Start-Sleep -Milliseconds 500 }; exit 1"
if errorlevel 1 (
  echo The realm did not answer - closing it the hard way.
) else (
  echo The chronicle closed cleanly.
)

powershell -NoProfile -Command "$r=(($env:SOV_ROOT+'backend')).ToLower(); Get-CimInstance -ClassName Win32_Process -Filter 'Name=''python.exe''' -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -and ($_.CommandLine -like '*serve.py*' -or $_.CommandLine -like '*estate_worker.py*') -and $_.CommandLine.ToLower().Contains($r) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8000,5173,8080 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }" >nul 2>&1
taskkill /f /im llama-server.exe >nul 2>&1
echo Done. The realm sleeps.
ping -n 3 127.0.0.1 >nul
