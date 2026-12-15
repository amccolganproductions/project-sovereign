# Step 1 of re-forging the tutorial worlds: forge each named world from
# tools\tutorial_worlds\params_<name>.json on a backend this script starts, then QUIT it.
# Run from the MAIN checkout (a worktree has no .venv). Writes logs\tutorials\wid_<name>.txt.
#   powershell -File tools\tutorial_worlds\forge.ps1 -Names tutoria,tutrix
param(
    [string[]]$Names = @('tutoria', 'tutrix'),
    [string]$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path,
    [string]$BackupRoot = (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'sovereign-world-backups')
)
$ErrorActionPreference = 'Stop'
# powershell -File passes "-Names tutoria,tutrix" as ONE string (11-22): split it.
$Names = @($Names | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
$logs = Join-Path $Root 'logs\tutorials'
New-Item -ItemType Directory -Force $logs | Out-Null
$log = Join-Path $logs 'forge_progress.log'
function Say($m) {
    $line = "[{0:HH:mm:ss}] {1}" -f (Get-Date), $m
    # A reader holding the log open (tail -F, an editor) must never kill the run (12-09: it did).
    for ($i = 0; $i -lt 20; $i++) { try { Add-Content -Path $log -Value $line -ErrorAction Stop; break } catch { Start-Sleep -Milliseconds 100 } }
    $line
}
$py = Join-Path $Root 'backend\.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "no backend venv at $py - run this from the MAIN checkout" }

# Never talk to a backend this script did not start (11-22: a stray one held the player's world).
if (Get-NetTCPConnection -LocalPort 8000, 8080 -State Listen -ErrorAction SilentlyContinue) {
    Say "ABORT: a backend or model is already listening on :8000/:8080 - not starting"
    exit 2
}
# Nor on the orphans of a forge cut short (12-09): its world builder and ComfyUI outlive the backend.
$orphans = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like '*population_engine.py*' })
if ($orphans.Count -or (Get-NetTCPConnection -LocalPort 8188 -State Listen -ErrorAction SilentlyContinue)) {
    Say ("ABORT: leftovers of an earlier forge (population_engine pids: " + (($orphans | ForEach-Object ProcessId) -join ',') + "; or ComfyUI on :8188) - kill them (taskkill /T /F) and move the half-made world out (docs\MAKING_A_DIST.md)")
    exit 2
}

# 1. Back up the current shelf templates once (outside the repo, never deleted by this script).
$bk = Join-Path $BackupRoot ("tutorials-{0:yyyyMMdd}-before-reforge" -f (Get-Date))
New-Item -ItemType Directory -Force $bk | Out-Null
foreach ($n in $Names) {
    # Per template, never over an earlier backup of the same day.
    $src = Join-Path $Root "backend\tutorials\$n"
    if ((Test-Path $src) -and -not (Test-Path (Join-Path $bk $n))) { Copy-Item -Recurse $src (Join-Path $bk $n) }
}
Say ("backup: $bk (" + (Get-ChildItem $bk -Recurse -File | Measure-Object).Count + " files)")

try {
    # 2. Boot the backend (the user's active world stays as it is; a forge does not touch it).
    Remove-Item Env:SOVEREIGN_LLM -ErrorAction SilentlyContinue
    Remove-Item Env:SOVEREIGN_DISTRIBUTABLE -ErrorAction SilentlyContinue
    Start-Process -FilePath $py -ArgumentList 'serve.py' -WorkingDirectory (Join-Path $Root 'backend') -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logs 'forge_backend.log') -RedirectStandardError (Join-Path $logs 'forge_backend.err.log')
    $p = $null
    for ($i = 0; $i -lt 200; $i++) {
        Start-Sleep 3
        try { $p = Invoke-RestMethod http://127.0.0.1:8000/api/perf-mode -TimeoutSec 5; if ($p.boot.status -ne 'booting') { break } } catch {}
    }
    Say "backend up: model $($p.boot.status) tier=$($p.active)"

    # 3. Forge each world in turn.
    foreach ($name in $Names) {
        $pf = Join-Path $PSScriptRoot "params_$name.json"
        $body = Get-Content $pf -Raw
        # The previous forge reports 'ready' a moment before the backend lets it go
        # (409 "A world is already being forged", 11-22): wait and ask again.
        $r = $null
        for ($try = 0; $try -lt 60 -and -not $r; $try++) {
            try {
                $r = Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/worlds -ContentType 'application/json' -Body $body -TimeoutSec 900
            } catch {
                if ("$_" -notmatch 'already being forged') { throw }
                Start-Sleep 5
            }
        }
        if (-not $r) { throw "the backend kept refusing a new forge for 5 minutes" }
        $wid = $r.world_id
        Say "$name forge started: $wid"
        $t0 = Get-Date
        $s = $null
        for ($i = 0; $i -lt 1440; $i++) {          # up to 2 hours each
            Start-Sleep 5
            try { $s = Invoke-RestMethod "http://127.0.0.1:8000/api/worlds/$wid/gen-status" -TimeoutSec 10 } catch { continue }
            if ($i % 24 -eq 0) { Say ("{0} {1,5}s {2} {3}% {4}" -f $name, [int]((Get-Date) - $t0).TotalSeconds, $s.stage, $s.pct, $s.message) }
            if ($s.status -in 'ready', 'failed') { break }
        }
        Say "$name forge END: status=$($s.status) $wid in $([int]((Get-Date) - $t0).TotalSeconds)s"
        Set-Content -Path (Join-Path $logs "wid_$name.txt") -Value $wid -Encoding ascii
        if ($s.status -ne 'ready') { Say "STOPPING: $name did not forge"; break }
    }
} finally {
    # The backend MUST be gone before anything else runs (the next step opens worlds).
    try { Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/quit -ContentType 'application/json' -Body '{"client_port":5173}' -TimeoutSec 30 | Out-Null } catch {}
    # A forge cut short leaves its population_engine child (and the ComfyUI it started) running
    # after /api/quit (12-09): it kept writing the half-made world and held :8188.
    Start-Sleep 3
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like '*population_engine.py*' } |
        ForEach-Object { Say "killing leftover forge process $($_.ProcessId)"; & taskkill.exe /PID $_.ProcessId /T /F 2>&1 | Out-Null }
    for ($i = 0; $i -lt 60; $i++) { Start-Sleep 3; if (-not (Get-NetTCPConnection -LocalPort 8000, 8080, 8188 -State Listen -ErrorAction SilentlyContinue)) { break } }
    $left = (Get-NetTCPConnection -LocalPort 8000, 8080, 8188 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty LocalPort) -join ','
    Say "backend quit; ports left: [$left]"
    if ($left) { Say "WARNING: something still listens - stop it before the bake" }
}
Say "FORGE DONE - world ids are in $logs\wid_<name>.txt"
