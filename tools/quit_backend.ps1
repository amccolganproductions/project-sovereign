param(
    [int]$Port = 8000,
    [int]$WaitSec = 15
)

if (-not (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) {
    exit 0
}

try {
    Invoke-WebRequest -UseBasicParsing -Method POST -Uri "http://127.0.0.1:$Port/api/quit" -Body '{"client_port":null}' -ContentType 'application/json' -TimeoutSec 5 | Out-Null
} catch {
}

$iterations = [int]($WaitSec * 2)
for ($i = 0; $i -lt $iterations; $i++) {
    if (-not (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) {
        exit 0
    }
    Start-Sleep -Milliseconds 500
}

if (-not (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) {
    exit 0
}

exit 1
