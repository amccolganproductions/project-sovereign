# Headless smoke test of a built dist (no window): fixup, ComfyUI quick test, boot with the
# launcher's env, tutorials, faces, figures, Model-tab shots; then stop. Writes into the dist
# (worlds, logs) - run tools\dist_clean.py afterwards. Notes go to <repo>\logs\dist\smoke_<name>.log.
#   powershell -File tools\dist_smoke.ps1 -Dist "C:\Users\me\Documents\Sovereign-dist-9"
# Exit 0 = the hard checks held; 1 = one failed (see the FAIL lines); 2 = ports busy.
param(
    [Parameter(Mandatory = $true)][string]$Dist,
    [switch]$NoGguf,
    [switch]$Api,
    [string]$Root = '',
    [string]$MainCheckout = ''
)
# PS 5.1: $PSScriptRoot is empty in the param defaults of a script with
# [Parameter(Mandatory)] (11-22), so the root is found here.
if (-not $Root) { $Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path }
if (-not $MainCheckout) { $MainCheckout = $Root }
$Dist = (Resolve-Path $Dist).Path
$name = Split-Path $Dist -Leaf
$logs = Join-Path $Root 'logs\dist'
New-Item -ItemType Directory -Force $logs | Out-Null
$out = Join-Path $logs "smoke_$name.log"
$fails = 0
function Say($m) {
    $l = "[{0:HH:mm:ss}] {1}" -f (Get-Date), $m
    # A reader holding the log open must never kill the run (12-09: it killed a forge).
    for ($i = 0; $i -lt 20; $i++) { try { Add-Content $out $l -ErrorAction Stop; break } catch { Start-Sleep -Milliseconds 100 } }
    $l
}
function Fail($m) { $script:fails++; Say "FAIL: $m" }
Set-Content $out ''
if ($NoGguf -and $Api) { Say "ABORT: -NoGguf and -Api are mutually exclusive"; exit 2 }
if (Get-NetTCPConnection -LocalPort 8000, 8080 -State Listen -ErrorAction SilentlyContinue) { Say "ABORT: :8000/:8080 already in use"; exit 2 }
foreach ($lf in @('LICENSE', 'THIRD_PARTY_LICENSES.txt')) {
    if (-not (Test-Path (Join-Path $Dist $lf))) { Fail "missing $lf in dist root" }
}
function Get-DistWorkers { @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like '*bake_worker*' -and $_.CommandLine -like "*$name*" }) }

$fixOut = Join-Path $logs "${name}_fixup.txt"
& (Join-Path $Dist 'runtime\python313\python.exe') (Join-Path $Dist 'tools\dist_fixup.py') *> $fixOut
Say ("fixup: " + ((Get-Content $fixOut | Select-String 'anny|ERROR|WARNING') -join ' | '))
if ($Api) {
    Say "comfy quick test: skipped (-Api)"
} else {
    $comfyOut = Join-Path $logs "${name}_comfy_out.txt"
    $comfyErr = Join-Path $logs "${name}_comfy_err.txt"
    $c = Start-Process -FilePath (Join-Path $Dist 'ComfyUI\.venv\Scripts\python.exe') -ArgumentList 'main.py', '--quick-test-for-ci', '--cpu' `
        -WorkingDirectory (Join-Path $Dist 'ComfyUI') -NoNewWindow -PassThru -Wait -RedirectStandardOutput $comfyOut -RedirectStandardError $comfyErr
    $imp = Select-String -Path $comfyErr, $comfyOut -Pattern 'IMPORT FAILED' | ForEach-Object { $_.Line.Trim() } | Select-Object -Unique
    Say "comfy quick test exit=$($c.ExitCode); import failures (only nodes_glsl is expected): $(@($imp) -join '; ')"
}

# Exactly what Play Sovereign.bat sets.
$env:SOVEREIGN_DISTRIBUTABLE = '1'
$env:SOVEREIGN_COMFY_DIR = Join-Path $Dist 'ComfyUI'
$env:SOVEREIGN_GAME_DIST = Join-Path $Dist 'game\dist'
$env:SOVEREIGN_ANNY_PY = Join-Path $Dist 'runtime\anny\Scripts\python.exe'
Remove-Item Env:SOVEREIGN_LLM -ErrorAction SilentlyContinue
Remove-Item Env:ANNY_CACHE_DIR -ErrorAction SilentlyContinue
Remove-Item Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
Remove-Item Env:NANOGPT_API_KEY -ErrorAction SilentlyContinue
Start-Process -FilePath (Join-Path $Dist 'backend\.venv\Scripts\python.exe') -ArgumentList 'serve.py' -WorkingDirectory (Join-Path $Dist 'backend') `
    -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logs "${name}_backend.txt") -RedirectStandardError (Join-Path $logs "${name}_backend_err.txt")
$p = $null
for ($i = 0; $i -lt 200; $i++) { Start-Sleep 3; try { $p = Invoke-RestMethod http://127.0.0.1:8000/api/perf-mode -TimeoutSec 5; if ($p.boot.status -ne 'booting') { break } } catch {} }
Say "boot: model=$($p.boot.status) active=$($p.active)"
try { $r = Invoke-WebRequest http://127.0.0.1:8000/index.html -UseBasicParsing -TimeoutSec 10; Say "index.html $($r.StatusCode)"; if ($r.StatusCode -ne 200) { Fail "index.html" } } catch { Fail "index.html $_" }
$peStatus = 0
try { $peStatus = [int](Invoke-WebRequest http://127.0.0.1:8000/api/prompt-editor/systems -UseBasicParsing -TimeoutSec 10).StatusCode } catch { if ($_.Exception.Response) { $peStatus = [int]$_.Exception.Response.StatusCode } }
Say "prompt-editor/systems: HTTP $peStatus"
if ($peStatus -ne 404) { Fail "prompt-editor not disabled in dist (HTTP $peStatus)" }
try {
    $im = Invoke-RestMethod http://127.0.0.1:8000/api/intimacy-mode -TimeoutSec 10
    Say "intimacy: $($im | ConvertTo-Json -Compress)"
    if ($im.saved -ne 'fade' -or $im.locked -ne $true) { Fail "intimacy is not locked to fade" }
} catch { Fail "intimacy $_" }
if ($Api -or $NoGguf) {
    try {
        $ls = Invoke-RestMethod http://127.0.0.1:8000/api/llm/state -TimeoutSec 10
        $mids = @($ls.local_models | ForEach-Object { $_.id })
        Say "llm/state: provider=$($ls.provider) runtime=$($ls.local_runtime_available) models=$($mids -join ',')"
        if ($ls.provider -ne 'unconfigured') { Fail "expected provider=unconfigured, got $($ls.provider)" }
        if ($Api -and $ls.local_runtime_available -ne $false) { Fail "expected local_runtime_available=false for -Api" }
        if ($NoGguf) {
            if ($ls.local_runtime_available -ne $true) { Fail "expected local_runtime_available=true for -NoGguf" }
            if ($mids.Count -ne 3 -or ($mids -join ',') -ne 'e4b,26b,31b') { Fail "expected 3 downloadable models (e4b,26b,31b), got $($mids -join ',')" }
        }
    } catch { Fail "llm/state $_" }
} else {
    $ll = Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'" | Select-Object -First 1
    Say "llama-server: $($ll.ExecutablePath)"
    if (-not $ll -or -not $ll.ExecutablePath.StartsWith($Dist, [StringComparison]::OrdinalIgnoreCase)) { Fail "llama-server is not running from inside the dist" }
}
try {
    $t = Invoke-RestMethod http://127.0.0.1:8000/api/tutorials -TimeoutSec 10
    foreach ($x in $t.tutorials) { Say "tutorial: $($x.id) '$($x.name)' blurb=$([bool]$x.blurb)"; if (-not $x.blurb) { Fail "tutorial $($x.id) has no blurb" } }
    if (@($t.tutorials).Count -lt 2) { Fail "fewer than two tutorials listed" }
} catch { Fail "tutorials $_" }

# Model tab screenshots on the start screen (no world needed).
$shotDir = Join-Path $logs "${name}_shots"
New-Item -ItemType Directory -Force $shotDir | Out-Null
$shotsOut = Join-Path $logs "${name}_shots.txt"
& node (Join-Path $Root 'tools\dist_model_tab_shots.cjs') $shotDir (Join-Path $MainCheckout 'game\node_modules\playwright') *> $shotsOut
$shotCode = $LASTEXITCODE
Say ("model tab: " + ((Get-Content $shotsOut) -join ' '))
if ($shotCode -ne 0) { Fail "model tab shots failed (exit $shotCode)" }

if (-not $Api) {
$s = Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/tutorials/tutoria/start -TimeoutSec 60
$wid = $s.world_id; Say "tutorial -> $wid"
Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/worlds/$wid/activate" -TimeoutSec 30 | Out-Null
Start-Sleep 8
$a = $null
for ($i = 0; $i -lt 200; $i++) { Start-Sleep 3; try { $p = Invoke-RestMethod http://127.0.0.1:8000/api/perf-mode -TimeoutSec 5; $a = Invoke-RestMethod http://127.0.0.1:8000/api/worlds/active -TimeoutSec 5; if ($p.boot.status -ne 'booting' -and $a.world_id -eq $wid) { break } } catch {} }
Say "active: $($a.world_id) intro_pending=$($a.intro_pending)"
$met = @(); $hid = 0
foreach ($f in (Get-ChildItem (Join-Path $Dist "backend\worlds\$wid\assets\portraits") -Filter *_avatar.png)) {
    $cid = $f.Name -replace '_avatar\.png$', ''
    try { Invoke-WebRequest "http://127.0.0.1:8000/api/character/$cid/portrait?kind=avatar" -UseBasicParsing -TimeoutSec 10 | Out-Null; $met += $cid } catch { $hid++ }
}
Say "faces: shown $(@($met).Count), hidden $hid"
# The DOSSIER must show the face too, checked after this world switch (dist-8, 11-22:
# the avatars showed while every dossier said 'none' - portraits were switched off).
try {
    $st = Invoke-RestMethod http://127.0.0.1:8000/api/portraits/setting -TimeoutSec 10
    Say "portraits setting: effective=$($st.effective) low_vram=$($st.low_vram) painter=$($st.painter)"
    $dossierReady = 0
    foreach ($cid in ($met | Select-Object -First 3)) {
        $dd = Invoke-RestMethod "http://127.0.0.1:8000/api/character/$cid/dossier" -TimeoutSec 60
        if ($dd.portrait.state -eq 'ready') { $dossierReady++ }
    }
    Say "dossier portraits ready: $dossierReady of $([Math]::Min(3, @($met).Count))"
    if (@($met).Count -gt 0 -and $dossierReady -eq 0) { Fail "the dossier shows no portrait for anyone met" }
} catch { Fail "dossier check: $_" }
$ids = ($met | Select-Object -First 40) -join ','
$t0 = Get-Date
$ready = 0; $total = 0
for ($round = 0; $round -lt 8; $round++) {
    $b = Invoke-RestMethod "http://127.0.0.1:8000/api/body/status?ids=$ids" -TimeoutSec 30
    $vals = @($b.bodies.PSObject.Properties | ForEach-Object { $_.Value })
    $total = $vals.Count
    $ready = @($vals | Where-Object { $_ -and $_.ready -eq $true }).Count
    $none = @($vals | Where-Object { -not $_ }).Count
    Say ("{0,4}s figures of {1} met: ready {2}, waiting {3}, null {4}" -f [int]((Get-Date) - $t0).TotalSeconds, $total, $ready, ($total - $ready - $none), $none)
    if ($ready -eq $total) { break }
    Start-Sleep 30
}
if ($total -eq 0 -or $ready -ne $total) { Fail "figures not all ready ($ready of $total)" }
$w = Get-DistWorkers
Say "dist bake workers: $($w.Count); exe: $(($w | Select-Object -First 1).ExecutablePath)"
Get-Content (Join-Path $Dist 'logs\bodies.log') -Tail 3 -ErrorAction SilentlyContinue | ForEach-Object { Say "  bodies.log: $_" }
}

Start-Process cmd.exe -ArgumentList '/c', "`"$Dist\Stop Sovereign.bat`"" -Wait -WindowStyle Hidden
Start-Sleep 5
$left = (Get-NetTCPConnection -LocalPort 8000, 8080, 8188 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty LocalPort) -join ','
Say "ports after stop: [$left]"
if ($left) { Fail "ports still listening after Stop Sovereign.bat" }
$nw = (Get-DistWorkers).Count
Say "dist bake workers left: $nw"
if ($nw -ne 0) { Fail "bake workers left running" }
if ($fails -gt 0) { Say "SMOKE FAILED ($fails)"; exit 1 }
Say "SMOKE DONE"
exit 0
