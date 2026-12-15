# Portrait probe wrapper — same world-copy discipline as run_probe.ps1, but it
# passes arguments through (--backend / --backdrop / --limit / --steps / --cfg),
# which the generic wrapper cannot do.
#
#   powershell -ExecutionPolicy Bypass -File backend\db\run_portrait_probe.ps1 --backend sdxl --limit 1
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$ProbeArgs)

$ErrorActionPreference = "Continue"
$here    = Split-Path -Parent $MyInvocation.MyCommand.Path
$backend = Split-Path -Parent $here
$python  = Join-Path $backend ".venv\Scripts\python.exe"
$probePy = Join-Path $backend "portrait_probe.py"

$pointer = Join-Path $backend "worlds\active_world.json"
$wid = (Get-Content $pointer -Raw | ConvertFrom-Json).world_id
$srcDb = Join-Path $backend "worlds\$wid\world.kuzu"
if (-not (Test-Path $srcDb)) { Write-Host "no world database found"; exit 2 }

$tmp = Join-Path $here "probe_world_portrait_tmp"
if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
New-Item -ItemType Directory $tmp | Out-Null
Copy-Item $srcDb (Join-Path $tmp "world.kuzu") -Force
if (Test-Path "$srcDb.wal") { Copy-Item "$srcDb.wal" (Join-Path $tmp "world.kuzu.wal") -Force }

$code = 1
try {
    $env:SOVEREIGN_WORLD_DIR = $tmp
    $env:PYTHONIOENCODING = "utf-8"
    & $python -u $probePy @ProbeArgs
    $code = $LASTEXITCODE
} finally {
    $env:SOVEREIGN_WORLD_DIR = $null
    try { Remove-Item $tmp -Recurse -Force } catch {}
    Write-Host "probe world discarded (live world untouched)."
}
exit $code
