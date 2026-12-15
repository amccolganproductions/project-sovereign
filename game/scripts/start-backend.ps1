# Started by the Playwright webServer config (playwright.config.ts) so that
# `npm run see` boots the whole stack. SOVEREIGN_NO_LLM keeps llama-server
# (and its ~17 GB of VRAM) out of world-shell test runs.
#
# SUITE ISOLATION: the backend runs against a throwaway COPY of the active
# world (the run_probe.ps1 pattern), so browser specs never mutate the real
# save — no dead lords, no drifted clocks, no stranded journeys leaking
# between runs. Every suite run starts from the same pristine state.
# Opt out with SOVEREIGN_SUITE_LIVE_WORLD=1 (live-LLM smokes usually boot
# serve.py themselves; Playwright reuses that server and never runs this).
$env:SOVEREIGN_NO_LLM = '1'
# Deterministic specs roll no ambient dice: a random room-entry accost
# mid-scenario is flake, not life (the accost has its own headless probe).
if (-not $env:SOVEREIGN_ACCOST_P) { $env:SOVEREIGN_ACCOST_P = '0' }
# And the page's once-ever hello is pre-marked done, or his walk-up would
# interrupt unrelated scenarios (its own spec re-arms it via the dev route).
if (-not $env:SOVEREIGN_INTRO_DONE) { $env:SOVEREIGN_INTRO_DONE = '1' }
$backend = Resolve-Path (Join-Path $PSScriptRoot '..\..\backend')

# Side-boot support: SOVEREIGN_TEST_PORT runs the suite backend on another
# port (the REAL game may hold 8000), and SOVEREIGN_TEST_WORLD copies a
# NON-active world (the active one's kuzu file is locked while playing).
$port = if ($env:SOVEREIGN_TEST_PORT) { $env:SOVEREIGN_TEST_PORT } else { '8000' }

if ($env:SOVEREIGN_SUITE_LIVE_WORLD -ne '1' -and -not $env:SOVEREIGN_WORLD_DIR) {
    $wid = $env:SOVEREIGN_TEST_WORLD
    if (-not $wid) {
        $pointer = Join-Path $backend 'worlds\active_world.json'
        if (Test-Path $pointer) {
            $wid = (Get-Content $pointer -Raw | ConvertFrom-Json).world_id
        }
    }
    $src = Join-Path $backend "worlds\$wid"
    if ($wid -and (Test-Path (Join-Path $src 'world.kuzu'))) {
        $tmp = Join-Path $env:TEMP "sovereign-suite-world-$port"
        if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
        New-Item -ItemType Directory $tmp | Out-Null
        foreach ($item in 'world.kuzu', 'world.kuzu.wal', 'params.json', 'meta.json', 'assets') {
            $p = Join-Path $src $item
            if (Test-Path $p) { Copy-Item $p (Join-Path $tmp $item) -Recurse -Force }
        }
        $env:SOVEREIGN_WORLD_DIR = $tmp
        Write-Host "[suite] running on a throwaway copy of $wid ($tmp)"
    }
}

Set-Location $backend
& .\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port $port
