# Step 2: pre-bake ONE forged world. Boots it once with SOVEREIGN_TEMPLATE_PREBAKE=1 on the 31B
# (the boot doctors meet the circle; succession_prep writes the inner circle + template_cast.json),
# carves the wooden figures for the template cast, quits, restores the player's two settings
# files byte-for-byte, then paints offline with tools\paint_world.py --cast.
# Run from the MAIN checkout, game closed.
#   powershell -File tools\tutorial_worlds\bake.ps1 -Wid tutoria-3c40fc -Name tutoria
param(
    [Parameter(Mandatory = $true)][string]$Wid,
    [Parameter(Mandatory = $true)][string]$Name,
    [string]$Root = ''
)
# PS 5.1: $PSScriptRoot is empty in the param defaults of a script with
# [Parameter(Mandatory)] (11-22), so the root is found here.
if (-not $Root) { $Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path }
$ErrorActionPreference = 'Stop'
$logs = Join-Path $Root 'logs\tutorials'
New-Item -ItemType Directory -Force $logs | Out-Null
$log = Join-Path $logs "bake_$Name.log"
function Say($m) {
    $line = "[{0:HH:mm:ss}] [$Name] {1}" -f (Get-Date), $m
    # A reader holding the log open (tail -F, an editor) must never kill the run (12-09: it did).
    for ($i = 0; $i -lt 20; $i++) { try { Add-Content -Path $log -Value $line -ErrorAction Stop; break } catch { Start-Sleep -Milliseconds 100 } }
    $line
}
$py = Join-Path $Root 'backend\.venv\Scripts\python.exe'
$ms = Join-Path $Root 'backend\worlds\machine_settings.json'
$aw = Join-Path $Root 'backend\worlds\active_world.json'
$wd = Join-Path $Root "backend\worlds\$Wid"
if (-not (Test-Path $py)) { throw "no backend venv at $py - run this from the MAIN checkout" }
if (-not (Test-Path $wd)) { throw "no world folder $wd" }
# NEVER talk to a backend this script did not start (11-22: the forge's backend
# still held :8000 with the PLAYER'S world open, and the pre-bake ran on it).
if (Get-NetTCPConnection -LocalPort 8000, 8080 -State Listen -ErrorAction SilentlyContinue) {
    Say "ABORT: a backend or model is already listening on :8000/:8080 - not starting"
    exit 2
}
# Byte-for-byte copies of the player's two files (either may not exist on a fresh machine).
$msBak = Join-Path $logs 'machine_settings.user.json'
$awBak = Join-Path $logs 'active_world.user.json'
$msHad = Test-Path $ms
$awHad = Test-Path $aw
if ($msHad) { Copy-Item $ms $msBak -Force }
if ($awHad) { Copy-Item $aw $awBak -Force }
try {
    # Point the game at this world (ASCII, no BOM) and boot it with the pre-bake on.
    [IO.File]::WriteAllText($aw, "{`n  `"world_id`": `"$Wid`",`n  `"pending_op`": null`n}")
    Remove-Item Env:SOVEREIGN_LLM -ErrorAction SilentlyContinue
    Remove-Item Env:SOVEREIGN_DISTRIBUTABLE -ErrorAction SilentlyContinue
    $env:SOVEREIGN_TEMPLATE_PREBAKE = '1'
    # Two bake workers, not one per 4 cores: twice (11-22) the figure pass, with
    # the 31B loaded beside eight workers, ran the PC so low on memory that the
    # run was killed.
    $env:SOVEREIGN_BODY_WORKERS = '2'
    Start-Process -FilePath $py -ArgumentList 'serve.py' -WorkingDirectory (Join-Path $Root 'backend') -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logs "bake_${Name}_backend.log") -RedirectStandardError (Join-Path $logs "bake_${Name}_backend.err.log")
    $p = $null
    for ($i = 0; $i -lt 300; $i++) { Start-Sleep 3; try { $p = Invoke-RestMethod http://127.0.0.1:8000/api/perf-mode -TimeoutSec 5; if ($p.boot.status -ne 'booting') { break } } catch {} }
    Say "booted: model $($p.boot.status) active=$($p.active)"
    if ($p.active -ne 'ultra') {
        Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/perf-mode -ContentType 'application/json' -Body '{"mode":"ultra"}' -TimeoutSec 900 | Out-Null
        for ($i = 0; $i -lt 300; $i++) { Start-Sleep 3; try { $p = Invoke-RestMethod http://127.0.0.1:8000/api/perf-mode -TimeoutSec 5; if ($p.boot.status -ne 'booting' -and $p.active -eq 'ultra') { break } } catch {} }
    }
    Say "model now: active=$($p.active) status=$($p.boot.status)"
    if ($p.active -ne 'ultra') { throw "the 31B (ultra) did not come up" }
    $t0 = Get-Date
    for ($pass = 1; $pass -le 6; $pass++) {
        if (-not (Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue)) {
            Say "the model is gone - relaunching it"
            try { Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/perf-mode -ContentType 'application/json' -Body '{"mode":"ultra"}' -TimeoutSec 900 | Out-Null } catch { Say "relaunch failed: $_" }
        }
        $s = Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/player/succession/prepare -TimeoutSec 120
        for ($i = 0; $i -lt 2880; $i++) {
            Start-Sleep 5
            try { $s = Invoke-RestMethod http://127.0.0.1:8000/api/player/succession/prepare -TimeoutSec 10 } catch { continue }
            if ($i % 24 -eq 0) { Say ("pass {0} {1,5}s {2}/{3} ({4})" -f $pass, [int]((Get-Date) - $t0).TotalSeconds, $s.done, $s.total, $s.phase) }
            if ($s.phase -in 'done', 'failed') { break }
        }
        Say ("pass $pass finished: " + ($s | ConvertTo-Json -Compress) + " at " + [int]((Get-Date) - $t0).TotalSeconds + "s")
        if ($s.total -eq 0 -and $s.unwritten -eq 0) { break }
    }
    # Carve the wooden figures for the template cast (the server bakes only souls
    # the lord has met, as in play): ask in batches of 60 until every one asked
    # for is ready or the count stops rising for 10 minutes (cap 90 minutes).
    $castFile = Join-Path $wd 'template_cast.json'
    # The sheets are written: put the 31B down before carving (figures are CPU work,
    # and the big model's memory is what tipped the PC over on 11-22).
    try {
        Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/perf-mode -ContentType 'application/json' -Body '{"mode":"performance"}' -TimeoutSec 900 | Out-Null
        Say "model back to performance for the figure pass"
    } catch { Say "could not switch the model down: $_" }
    if (Test-Path $castFile) {
        $cast = Get-Content $castFile -Raw | ConvertFrom-Json
        $t1 = Get-Date; $best = -1; $since = Get-Date
        while (((Get-Date) - $t1).TotalMinutes -lt 90) {
            $ready = 0; $asked = 0
            for ($k = 0; $k -lt $cast.Count; $k += 60) {
                $ids = ($cast[$k..([Math]::Min($k + 59, $cast.Count - 1))]) -join ','
                try {
                    $b = Invoke-RestMethod "http://127.0.0.1:8000/api/body/status?ids=$ids" -TimeoutSec 60
                    foreach ($pr in $b.bodies.PSObject.Properties) { if ($pr.Value) { $asked++; if ($pr.Value.ready -eq $true) { $ready++ } } }
                } catch {}
            }
            Say ("figures: {0} ready of {1} met ({2} min)" -f $ready, $asked, [int]((Get-Date) - $t1).TotalMinutes)
            if ($asked -gt 0 -and $ready -ge $asked) { break }
            if ($ready -gt $best) { $best = $ready; $since = Get-Date }
            elseif (((Get-Date) - $since).TotalMinutes -ge 10) { Say "figures: no progress for 10 minutes - stopping"; break }
            Start-Sleep 60
        }
    }
} finally {
    # Runs on error and on Ctrl+C too: quit, then put the player's two files back exactly.
    try { Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/quit -ContentType 'application/json' -Body '{"client_port":5173}' -TimeoutSec 30 | Out-Null } catch {}
    for ($i = 0; $i -lt 60; $i++) { Start-Sleep 3; if (-not (Get-NetTCPConnection -LocalPort 8000, 8080 -State Listen -ErrorAction SilentlyContinue)) { break } }
    Remove-Item Env:SOVEREIGN_TEMPLATE_PREBAKE -ErrorAction SilentlyContinue
    if ($msHad) { Copy-Item $msBak $ms -Force } elseif (Test-Path $ms) { Remove-Item $ms -Force }
    if ($awHad) { Copy-Item $awBak $aw -Force } elseif (Test-Path $aw) { Remove-Item $aw -Force }
    Say ("quit; ports left: " + ((Get-NetTCPConnection -LocalPort 8000, 8080 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty LocalPort) -join ',') + "; settings + active world restored")
}
Say ("wal left: " + (Test-Path (Join-Path $wd 'world.kuzu.wal')) + "; cast file: " + (Test-Path (Join-Path $wd 'template_cast.json')))
# Unfinished figures are said LOUDLY (11-22: a job left in bodies\_jobs with a dead
# worker's claim shipped a page with no body). build_dist.ps1 refuses such a world.
$jobsLeft = @(Get-ChildItem (Join-Path $wd 'bodies\_jobs') -Filter *.json -File -ErrorAction SilentlyContinue)
$jobsFailed = @(Get-ChildItem (Join-Path $wd 'bodies\_failed') -Filter *.json -File -ErrorAction SilentlyContinue)
$incomplete = ($jobsLeft.Count + $jobsFailed.Count) -gt 0
if ($incomplete) {
    Say ("FIGURES INCOMPLETE: {0} job(s) still in bodies\_jobs, {1} in bodies\_failed - re-run this bake before any dist" -f $jobsLeft.Count, $jobsFailed.Count)
}

# Paint offline: the queue (met souls) plus the template cast.
$castArg = ''
if (Test-Path (Join-Path $wd 'template_cast.json')) { $castArg = '--cast "' + (Join-Path $wd 'template_cast.json') + '"' }
# Through cmd: PowerShell's ErrorActionPreference=Stop dies on OpenCV's harmless stderr warning (11-21).
$paintLog = Join-Path $logs "bake_${Name}_paint.log"
cmd /c "`"$py`" `"$Root\tools\paint_world.py`" --world $Wid $castArg >> `"$paintLog`" 2>&1"
Say "paint exit $LASTEXITCODE; faces on disk: $((Get-ChildItem (Join-Path $wd 'assets\portraits') -Filter *_avatar.png -ErrorAction SilentlyContinue | Measure-Object).Count)"
if ($incomplete) { Say "BAKE INCOMPLETE (figures left; see above)"; exit 2 }
Say "BAKE DONE"
