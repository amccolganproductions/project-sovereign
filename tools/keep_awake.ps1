# Hold the PC awake (no power-settings change) until the stop file appears or -Hours pass.
# Run it in its own background PowerShell for any run over an hour:
#   Start-Process powershell -WindowStyle Hidden -ArgumentList '-File','"<repo>\tools\keep_awake.ps1"'
# Stop early:  New-Item "<repo>\logs\stop_awake.txt"
param(
    [double]$Hours = 8,
    [string]$StopFile = (Join-Path (Resolve-Path (Join-Path $PSScriptRoot '..')).Path 'logs\stop_awake.txt')
)
New-Item -ItemType Directory -Force (Split-Path $StopFile) | Out-Null
Remove-Item $StopFile -ErrorAction SilentlyContinue
Add-Type -Name P -Namespace W -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint f);'
$end = (Get-Date).AddHours($Hours)
while ((Get-Date) -lt $end -and -not (Test-Path $StopFile)) {
    [W.P]::SetThreadExecutionState([uint32]2147483649) | Out-Null   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    Start-Sleep 60
}
[W.P]::SetThreadExecutionState([uint32]2147483648) | Out-Null
