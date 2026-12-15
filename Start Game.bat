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
echo Clearing any previous game processes...
REM THE SUPERVISOR OUTLIVES THE PORT SWEEP. serve.py is the PARENT; the
REM process that actually holds :8000 is its uvicorn child, so a sweep by
REM port left serve.py alive still holding an open handle to logs\backend.log.
REM Start-Process below then TRUNCATES that file, and the survivor keeps
REM writing at its old offset -- Windows zero-fills the gap, so every launch
REM turned the previous session's log into a huge NUL hole. Kill the parent
REM by command line first: python.exe running serve.py out of THIS checkout.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\quit_backend.ps1"
powershell -NoProfile -Command "$r=(($env:SOV_ROOT+'backend')).ToLower(); Get-CimInstance -ClassName Win32_Process -Filter 'Name=''python.exe''' -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -and ($_.CommandLine -like '*serve.py*' -or $_.CommandLine -like '*estate_worker.py*') -and $_.CommandLine.ToLower().Contains($r) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8000,5173,8080 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }" >nul 2>&1
taskkill /f /im llama-server.exe >nul 2>&1

if not exist "%~dp0logs" mkdir "%~dp0logs"

REM ROTATE BEFORE ANYTHING OPENS THEM. -RedirectStandardOutput truncates its
REM target, so a live log name only ever means THIS session -- which is what
REM the docs grep for, and why the four names below must not change. Move the
REM last session aside under ITS OWN LastWriteTime, never `now`: a three-day-
REM old log dated today is a lie. It all sits in try/catch, so a file still
REM locked by something falls through and is merely overwritten -- exactly
REM today's behaviour. Rotation must never be able to FAIL a launch. Keep 15.
powershell -NoProfile -Command "$d=($env:SOV_ROOT+'logs'); foreach($n in 'backend.log','backend.err.log','client.log','client.err.log'){ $s=[IO.Path]::GetFileNameWithoutExtension($n); $e=[IO.Path]::GetExtension($n); $f=Join-Path $d $n; if(Test-Path -LiteralPath $f){ try{ $it=Get-Item -LiteralPath $f -ErrorAction Stop; if($it.Length -gt 0){ $ts=$it.LastWriteTime.ToString('yyyyMMdd-HHmmss'); $t=$s+'-'+$ts+$e; $k=1; while(Test-Path -LiteralPath (Join-Path $d $t)){ $t=$s+'-'+$ts+'-'+$k+$e; $k++ }; Rename-Item -LiteralPath $f -NewName $t -ErrorAction Stop } }catch{} }; Get-ChildItem -LiteralPath $d -Filter ($s+'-*'+$e) -File -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -Skip 15 | Remove-Item -Force -ErrorAction SilentlyContinue }" >nul 2>&1

REM THE BACKEND AND CLIENT RUN WITH NO CONSOLE WINDOW. There is nothing to
REM click closed, which is the point: closing a console is TerminateProcess,
REM which runs no atexit, so Kuzu never closes and the whole session is left
REM stranded in world.kuzu.wal. Quit from inside the game instead - it folds
REM the wal back into world.kuzu. Output still goes to logs\ so a failed boot
REM stays diagnosable.
echo Starting the mind engine (backend + local Gemma)...
powershell -NoProfile -Command "Start-Process -FilePath ($env:SOV_ROOT+'backend\.venv\Scripts\python.exe') -ArgumentList 'serve.py' -WorkingDirectory ($env:SOV_ROOT+'backend') -WindowStyle Hidden -RedirectStandardOutput ($env:SOV_ROOT+'logs\backend.log') -RedirectStandardError ($env:SOV_ROOT+'logs\backend.err.log')"

echo Starting the world (client)...
powershell -NoProfile -Command "Start-Process -FilePath 'cmd.exe' -ArgumentList '/c npm run dev' -WorkingDirectory ($env:SOV_ROOT+'game') -WindowStyle Hidden -RedirectStandardOutput ($env:SOV_ROOT+'logs\client.log') -RedirectStandardError ($env:SOV_ROOT+'logs\client.err.log')"

REM BOTH GATES, NOT JUST THE CLIENT'S. Vite answers in a second or two and the
REM backend takes ~20s of boot doctors, so waiting on 5173 alone opened the
REM menu onto "the realm is out of reach - waiting for the backend" with every
REM button greyed. Wait for the server that actually holds the world.
echo Waiting for the world to open its gates...
powershell -NoProfile -Command "for($i=0;$i -lt 120;$i++){ try { Invoke-WebRequest -UseBasicParsing http://localhost:5173 -TimeoutSec 2 | Out-Null; exit 0 } catch { Start-Sleep 1 } }; exit 1"
if errorlevel 1 (
  echo Something went wrong - see logs\client.err.log and logs\backend.err.log
  pause
  exit /b 1
)
echo Waiting for the mind engine...
powershell -NoProfile -Command "for($i=0;$i -lt 180;$i++){ try { Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/api/worlds/active -TimeoutSec 2 | Out-Null; exit 0 } catch { Start-Sleep 1 } }; exit 1"
if errorlevel 1 (
  echo The backend never answered - see logs\backend.err.log
  pause
  exit /b 1
)

REM FULL SCREEN, AND CLOSEABLE FROM SCRIPT.
REM
REM --app gives a chromeless window with no tab strip and no address bar, and
REM is the only kind of window window.close() may close -- which is what the
REM in-game Quit button needs. A plain tab would refuse.
REM
REM --user-data-dir IS WHAT MAKES THE OTHER FLAGS WORK. A browser that is
REM ALREADY RUNNING does not start a second process: the new invocation hands
REM its URL to the live one and exits, and every window flag on the command
REM line -- --start-fullscreen included -- is silently dropped. That is why
REM this opened as a small window. Its own profile directory forces a genuine
REM second browser process, which honours the flags and owns its own window.
REM A PROFILE THAT SIGNS ITSELF IN IS NOT A GAME WINDOW. Left to itself the
REM new profile inherited the Windows account, announced it was syncing, and
REM then opened one tab per synced extension IN FRONT OF THE GAME. --disable-
REM sync stops it reaching for the account at all and --disable-extensions
REM stops anything it already pulled from loading. This profile exists to hold
REM one localhost page and the game's own settings; it wants none of the rest.
REM
REM SET_ZOOM: leave this at 1.0. The game's scale now lives in the game --
REM Settings > Interface scale, 80% to 200%, which the player can see and
REM change without editing a .bat file.
REM
REM It used to be 1.3, and that was a trap: --force-device-scale-factor
REM MULTIPLIES with the in-game setting rather than replacing it, so a player
REM at 1.3 here who set the interface to 130% was really running at 169% and
REM nothing on either screen said so. It also SHRANK the CSS viewport (a 5120
REM monitor reported 3938), which is why panels capped in pixels looked
REM oversized and the intro parchment came out a narrow strip.
set "SET_ZOOM=1.0"
echo Opening the realm...
powershell -NoProfile -Command "$u='http://localhost:5173'; $p=Join-Path $env:LOCALAPPDATA 'ProjectSovereign\browser'; $b=@(\"$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe\", \"${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe\", \"$env:ProgramFiles\Google\Chrome\Application\chrome.exe\", \"${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe\") | Where-Object { Test-Path $_ } | Select-Object -First 1; if ($b) { Start-Process $b -ArgumentList \"--app=$u\",\"--user-data-dir=$p\",\"--force-device-scale-factor=%SET_ZOOM%\",'--start-fullscreen','--no-first-run','--no-default-browser-check','--disable-sync','--disable-extensions','--disable-background-networking','--disable-features=Translate,msImplicitSignin,msEdgeSyncPromo,msSignInPromo' } else { Start-Process $u }"

REM AND THE LAUNCHER GETS OUT OF THE WAY. This console is the one window the
REM player can still close by hand, and a console closed by hand takes the
REM whole tree with it -- exactly the hard kill the hidden windows above are
REM there to prevent. It has said everything it has to say, so it leaves.
REM (The failure path above keeps its `pause`: if the gates never opened,
REM there IS something to read.)
exit
