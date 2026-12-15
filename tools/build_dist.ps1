# ONE command for the dist: client build (dist flag) -> make_dist -> smoke -> clean -> zip.
# Run from the MAIN checkout with the game closed. Stops at the first failure.
#   powershell -File tools\build_dist.ps1 -Out "C:\Users\me\Documents\Sovereign-dist-9" -Zip "E:\Sovereign-dist-9.zip"
# Build into a FRESH folder; -Force only for a folder you made a moment ago (it writes over leftovers).
param(
    [Parameter(Mandatory = $true)][string]$Out,
    [string]$Zip = '',
    [switch]$NoGguf,
    [switch]$Api,
    [switch]$SkipSmoke,
    [switch]$SkipZip,
    [switch]$Force,
    [string]$Root = ''
)
# PS 5.1: $PSScriptRoot is empty in the param defaults of a script with
# [Parameter(Mandatory)] (11-22), so the root is found here.
if (-not $Root) { $Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path }
# Not 'Stop': under Stop, PowerShell 5.1 dies on a native tool's harmless stderr line. Exit codes are checked instead.
$ErrorActionPreference = 'Continue'
function Step($m) { Write-Host ("[{0:HH:mm:ss}] {1}" -f (Get-Date), $m) -ForegroundColor Cyan }
function Stop-Build($m) { Write-Host "BUILD STOPPED: $m" -ForegroundColor Red; exit 1 }

$py = Join-Path $Root 'backend\.venv\Scripts\python.exe'
$vite = Join-Path $Root 'game\node_modules\.bin\vite.cmd'
if ($NoGguf -and $Api) { Stop-Build "-NoGguf and -Api are mutually exclusive." }
if (-not (Test-Path $py)) { Stop-Build "no backend venv at $py - run from the MAIN checkout" }
if (-not (Test-Path $vite)) { Stop-Build "no vite at $vite - run from the MAIN checkout (a worktree has no node_modules)" }
if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) { Stop-Build "something listens on :8000 - close the game (Stop Game.bat) first" }
if (-not $SkipZip -and -not $Zip) { Stop-Build "give -Zip <file.zip> or pass -SkipZip" }
if ((Test-Path $Out) -and (Get-ChildItem $Out -Force -ErrorAction SilentlyContinue | Select-Object -First 1) -and -not $Force) {
    Stop-Build "$Out is not empty. Use a fresh folder (or -Force for one you just made)."
}

# Every shipped tutorial's figures must be baked (11-22: tutoria shipped with
# Lachlan Combe's job still in bodies\_jobs, claimed by a worker that died -
# every new game's page was a wisp). Checked first, before the slow build.
foreach ($t in @('tutoria', 'tutrix')) {
    $bd = Join-Path $Root "backend\tutorials\$t\bodies"
    if (-not (Test-Path $bd)) { Stop-Build "tutorial '$t' has no bodies folder at $bd - it was never baked" }
    $left = @(Get-ChildItem (Join-Path $bd '_jobs') -Filter *.json -File -ErrorAction SilentlyContinue)
    $failed = @(Get-ChildItem (Join-Path $bd '_failed') -Filter *.json -File -ErrorAction SilentlyContinue)
    $bare = @(Get-ChildItem $bd -Directory -ErrorAction SilentlyContinue |
        Where-Object { -not $_.Name.StartsWith('_') -and -not (Get-ChildItem $_.FullName -Filter *.glb -File -ErrorAction SilentlyContinue) })
    if ($left.Count -gt 0 -or $failed.Count -gt 0 -or $bare.Count -gt 0) {
        Stop-Build ("tutorial '$t' has unbaked figures: {0} job(s) left in bodies\_jobs, {1} in bodies\_failed, {2} soul folder(s) with no .glb ({3}). Bake the jobs first (a worker on that bodies folder: spikes\mannequin\gamemap\bake_worker.py --bodies <folder>), or re-forge and re-bake the tutorial (tools\tutorial_worlds: forge.ps1, then bake.ps1 -Wid <world> -Name $t)." -f
            $left.Count, $failed.Count, $bare.Count,
            (($bare | Select-Object -First 3 | ForEach-Object { $_.Name.Substring(0, [Math]::Min(8, $_.Name.Length)) }) -join ', '))
    }
}

Step "1/5 client build (VITE_SOVEREIGN_DIST=1)"
Push-Location (Join-Path $Root 'game')
try {
    $env:VITE_SOVEREIGN_DIST = '1'
    & $vite build
    $code = $LASTEXITCODE
} finally {
    Remove-Item Env:VITE_SOVEREIGN_DIST -ErrorAction SilentlyContinue
    Pop-Location
}
if ($code -ne 0) { Stop-Build "vite build failed (exit $code)" }

Step "2/5 make_dist -> $Out"
$mk = @((Join-Path $Root 'tools\make_dist.py'), '--out', $Out, '--tutorial', 'tutoria', '--tutorial', 'tutrix')
if ($NoGguf) { $mk += '--no-gguf' }
if ($Api) { $mk += '--api' }
if ($Force) { $mk += '--force' }
& $py @mk
if ($LASTEXITCODE -ne 0) { Stop-Build "make_dist failed (exit $LASTEXITCODE)" }

if ($SkipSmoke) {
    Step "3/5 smoke SKIPPED (-SkipSmoke); a dist that was never smoked must not be shipped"
} else {
    Step "3/5 smoke test"
    $sm = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $Root 'tools\dist_smoke.ps1'), '-Dist', $Out, '-Root', $Root)
    if ($NoGguf) { $sm += '-NoGguf' }
    if ($Api) { $sm += '-Api' }
    & powershell @sm
    if ($LASTEXITCODE -ne 0) { Stop-Build "smoke failed (exit $LASTEXITCODE) - read $Root\logs\dist\smoke_*.log" }
}

Step "4/5 clean the smoke leftovers"
& $py (Join-Path $Root 'tools\dist_clean.py') --dist $Out
if ($LASTEXITCODE -ne 0) { Stop-Build "dist_clean failed (exit $LASTEXITCODE)" }

if ($SkipZip) {
    Step "5/5 zip SKIPPED (-SkipZip)"
} else {
    Step "5/5 zip -> $Zip"
    & $py (Join-Path $Root 'tools\zip_dist.py') --dist $Out --zip $Zip
    if ($LASTEXITCODE -ne 0) { Stop-Build "zip_dist failed (exit $LASTEXITCODE)" }
}
Step "BUILD DONE: $Out"
