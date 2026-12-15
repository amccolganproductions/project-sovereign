@echo off
title Project Sovereign - Launcher
REM The folder rides into PowerShell by environment, never inside a quoted string:
REM a path with an apostrophe in it (C:\Users\O'Brien\...) would end the string.
set "SOV_ROOT=%~dp0"
cd /d "%~dp0"

echo ============================================
echo             PROJECT  SOVEREIGN
echo ============================================
echo.

REM 1. NVIDIA GPU / driver requirement check
where nvidia-smi >nul 2>&1 && nvidia-smi >nul 2>&1
if errorlevel 1 (
  echo No NVIDIA driver found. On an AMD card: in the game open Settings, Graphics card,
  echo and choose "AMD or other ^(Vulkan^)". The game needs a card with 8 GB or more.
)

REM 2. Clear previous processes scoped to THIS folder
echo Clearing any previous game processes...
if exist "%~dp0tools\quit_backend.ps1" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\quit_backend.ps1" >nul 2>&1
)
powershell -NoProfile -Command "$r=(($env:SOV_ROOT+'')).ToLower(); Get-CimInstance -ClassName Win32_Process -Filter 'Name=''python.exe''' -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -and $_.CommandLine.ToLower().Contains($r) -and ($_.CommandLine -like '*serve.py*' -or $_.CommandLine -like '*uvicorn*' -or $_.CommandLine -like '*estate_worker.py*' -or $_.CommandLine -like '*bake_worker.py*') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
powershell -NoProfile -Command "$r=(($env:SOV_ROOT+'')).ToLower(); Get-NetTCPConnection -LocalPort 8000,8080,8188 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { $p = Get-CimInstance -ClassName Win32_Process -Filter \"ProcessId = $_\" -ErrorAction SilentlyContinue; if ($p -and (($p.ExecutablePath -and $p.ExecutablePath.ToLower().StartsWith($r)) -or ($p.CommandLine -and $p.CommandLine.ToLower().Contains($r)))) { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue } }" >nul 2>&1
powershell -NoProfile -Command "$r=(($env:SOV_ROOT+'')).ToLower(); Get-CimInstance -ClassName Win32_Process -Filter 'Name=''llama-server.exe''' -ErrorAction SilentlyContinue | Where-Object { ($_.ExecutablePath -and $_.ExecutablePath.ToLower().StartsWith($r)) -or ($_.CommandLine -and $_.CommandLine.ToLower().Contains($r)) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1

REM 3. Run dist_fixup.py to ensure relocatable paths are updated for this PC
echo Configuring runtime environment...
"%~dp0runtime\python313\python.exe" "%~dp0tools\dist_fixup.py"
if errorlevel 1 (
  echo.
  echo ERROR: Runtime environment setup failed. See output above.
  pause
  exit /b 1
)

REM 4. Ensure logs folder and rotate previous logs
if not exist "%~dp0logs" mkdir "%~dp0logs"
powershell -NoProfile -Command "$d=($env:SOV_ROOT+'logs'); foreach($n in 'backend.log','backend.err.log'){ $s=[IO.Path]::GetFileNameWithoutExtension($n); $e=[IO.Path]::GetExtension($n); $f=Join-Path $d $n; if(Test-Path -LiteralPath $f){ try{ $it=Get-Item -LiteralPath $f -ErrorAction Stop; if($it.Length -gt 0){ $ts=$it.LastWriteTime.ToString('yyyyMMdd-HHmmss'); $t=$s+'-'+$ts+$e; $k=1; while(Test-Path -LiteralPath (Join-Path $d $t)){ $t=$s+'-'+$ts+'-'+$k+$e; $k++ }; Rename-Item -LiteralPath $f -NewName $t -ErrorAction Stop } }catch{} }; Get-ChildItem -LiteralPath $d -Filter ($s+'-*'+$e) -File -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -Skip 15 | Remove-Item -Force -ErrorAction SilentlyContinue }" >nul 2>&1

REM 5. Set distributable environment variables
set "SOVEREIGN_DISTRIBUTABLE=1"
set "SOVEREIGN_COMFY_DIR=%~dp0ComfyUI"
set "SOVEREIGN_GAME_DIST=%~dp0game\dist"
set "SOVEREIGN_ANNY_PY=%~dp0runtime\anny\Scripts\python.exe"

REM 6. Start the backend server hidden
echo Starting the mind engine (backend + local Gemma)...
powershell -NoProfile -Command "Start-Process -FilePath ($env:SOV_ROOT+'backend\.venv\Scripts\python.exe') -ArgumentList 'serve.py' -WorkingDirectory ($env:SOV_ROOT+'backend') -WindowStyle Hidden -RedirectStandardOutput ($env:SOV_ROOT+'logs\backend.log') -RedirectStandardError ($env:SOV_ROOT+'logs\backend.err.log')"

REM 7. Wait loop for the backend to be ready (up to 600s)
echo Waiting for the mind engine (first launch may take several minutes to load models)...
powershell -NoProfile -Command "for($i=0;$i -lt 600;$i++){ try { Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/api/worlds/active -TimeoutSec 2 | Out-Null; exit 0 } catch { Start-Sleep 1 } }; exit 1"
if errorlevel 1 (
  echo The backend never answered - see logs\backend.err.log
  pause
  exit /b 1
)

REM 8. Launch frontend in Edge or Chrome app mode, or default browser
set "SET_ZOOM=1.0"
echo Opening the realm...
powershell -NoProfile -Command "$u='http://127.0.0.1:8000/index.html'; $p=Join-Path $env:LOCALAPPDATA 'ProjectSovereign\browser'; $b=@(\"$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe\", \"${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe\", \"$env:ProgramFiles\Google\Chrome\Application\chrome.exe\", \"${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe\") | Where-Object { Test-Path $_ } | Select-Object -First 1; if ($b) { Start-Process $b -ArgumentList \"--app=$u\",\"--user-data-dir=$p\",\"--force-device-scale-factor=%SET_ZOOM%\",'--start-fullscreen','--no-first-run','--no-default-browser-check','--disable-sync','--disable-extensions','--disable-background-networking','--disable-features=Translate,msImplicitSignin,msEdgeSyncPromo,msSignInPromo' } else { Start-Process $u }"

exit
