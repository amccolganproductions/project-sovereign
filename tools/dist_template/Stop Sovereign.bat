@echo off
title Project Sovereign - Stop
REM The folder rides into PowerShell by environment, never inside a quoted string:
REM a path with an apostrophe in it (C:\Users\O'Brien\...) would end the string.
set "SOV_ROOT=%~dp0"
cd /d "%~dp0"
echo Closing Project Sovereign (backend, client, model)...

REM ASK FIRST, KILL SECOND. /api/quit drains the server, folds the WAL back into
REM world.kuzu, and stops the model on the way out.
echo Asking the realm to close itself...
if exist "%~dp0tools\quit_backend.ps1" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\quit_backend.ps1" >nul 2>&1
) else (
  powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -Method POST -Uri http://127.0.0.1:8000/api/quit -Body '{}' -ContentType 'application/json' -TimeoutSec 5 | Out-Null } catch { }" >nul 2>&1
  powershell -NoProfile -Command "for($i=0;$i -lt 40;$i++){ if (-not (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue)) { exit 0 }; Start-Sleep -Milliseconds 500 }; exit 1"
)

if errorlevel 1 (
  echo The realm did not answer - closing lingering processes.
) else (
  echo The chronicle closed cleanly.
)

REM Cleanup scoped to THIS folder (%~dp0)
powershell -NoProfile -Command "$r=(($env:SOV_ROOT+'')).ToLower(); Get-CimInstance -ClassName Win32_Process -Filter 'Name=''python.exe''' -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -and $_.CommandLine.ToLower().Contains($r) -and ($_.CommandLine -like '*serve.py*' -or $_.CommandLine -like '*uvicorn*' -or $_.CommandLine -like '*estate_worker.py*' -or $_.CommandLine -like '*bake_worker.py*') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
powershell -NoProfile -Command "$r=(($env:SOV_ROOT+'')).ToLower(); Get-NetTCPConnection -LocalPort 8000,8080,8188 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { $p = Get-CimInstance -ClassName Win32_Process -Filter \"ProcessId = $_\" -ErrorAction SilentlyContinue; if ($p -and (($p.ExecutablePath -and $p.ExecutablePath.ToLower().StartsWith($r)) -or ($p.CommandLine -and $p.CommandLine.ToLower().Contains($r)))) { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue } }" >nul 2>&1
powershell -NoProfile -Command "$r=(($env:SOV_ROOT+'')).ToLower(); Get-CimInstance -ClassName Win32_Process -Filter 'Name=''llama-server.exe''' -ErrorAction SilentlyContinue | Where-Object { ($_.ExecutablePath -and $_.ExecutablePath.ToLower().StartsWith($r)) -or ($_.CommandLine -and $_.CommandLine.ToLower().Contains($r)) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1

echo Done. The realm sleeps.
ping -n 3 127.0.0.1 >nul
