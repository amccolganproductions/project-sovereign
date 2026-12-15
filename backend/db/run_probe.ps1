# One probe wrapper for all of them: copy the ACTIVE world to a throwaway
# dir, aim SOVEREIGN_WORLD_DIR at the copy, run the probe, clean up. The
# live world is never opened. Replaces eight near-identical run_*_probe.ps1
# (they now delegate here).
#
#   powershell -ExecutionPolicy Bypass -File backend\db\run_probe.ps1 <probe.py>
#   ... -World <world_id>   probe a specific world instead of the active one
#   (the active world is LOCKED while the game runs — aim probes elsewhere)
param(
    [Parameter(Mandatory = $true)][string]$Probe,
    [string]$World = ""
)

# "Continue", not "Stop": PS 5.1 wraps a native exe's stderr lines in
# ErrorRecords, and Stop would abort the run on the first warning printed.
$ErrorActionPreference = "Continue"
$here    = Split-Path -Parent $MyInvocation.MyCommand.Path
$backend = Split-Path -Parent $here
$python  = Join-Path $backend ".venv\Scripts\python.exe"
$probePy = if ([System.IO.Path]::IsPathRooted($Probe)) { $Probe } else { Join-Path $here $Probe }
if (-not (Test-Path $probePy)) { Write-Host "no such probe: $probePy"; exit 2 }

$srcDb = $null
if ($World) {
    $srcDb = Join-Path $backend "worlds\$World\world.kuzu"
} else {
    $pointer = Join-Path $backend "worlds\active_world.json"
    if (Test-Path $pointer) {
        $wid = (Get-Content $pointer -Raw | ConvertFrom-Json).world_id
        if ($wid) { $srcDb = Join-Path $backend "worlds\$wid\world.kuzu" }
    }
}
if (-not $srcDb -or -not (Test-Path $srcDb)) { Write-Host "no world database found"; exit 2 }

$name = [System.IO.Path]::GetFileNameWithoutExtension($probePy)
$tmp = Join-Path $here "probe_world_$($name)_tmp"
if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
New-Item -ItemType Directory $tmp | Out-Null
Copy-Item $srcDb (Join-Path $tmp "world.kuzu") -Force
if (Test-Path "$srcDb.wal") { Copy-Item "$srcDb.wal" (Join-Path $tmp "world.kuzu.wal") -Force }

$code = 1
try {
    $env:SOVEREIGN_WORLD_DIR = $tmp
    & $python -u $probePy
    $code = $LASTEXITCODE
} finally {
    $env:SOVEREIGN_WORLD_DIR = $null
    try { Remove-Item $tmp -Recurse -Force } catch {}
    Write-Host "probe world discarded (live world untouched)."
}
exit $code
