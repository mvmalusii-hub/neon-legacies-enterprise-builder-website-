# Install the CEO as a Windows Scheduled Task (no admin rights needed).
#
#   powershell -ExecutionPolicy Bypass -File ceo\service\install-windows.ps1
#   powershell -ExecutionPolicy Bypass -File ceo\service\install-windows.ps1 -Remove
#
# Two tasks are created:
#   NeonCEO      - runs run-ceo.cmd at logon (the loop restarts python if it dies)
#   NeonCEOTick  - runs one catch-up tick every 10 minutes
#
# The catch-up tick matters on a laptop: sleep/resume can silently kill the
# daemon's window, and the ledger's dedupe keys make a double run harmless.

param([switch]$Remove)

$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$cmd  = Join-Path $repo "ceo\service\run-ceo.cmd"
$python = (Get-Command python -ErrorAction SilentlyContinue).Source

if ($Remove) {
    schtasks /Delete /TN "NeonCEO" /F 2>$null
    schtasks /Delete /TN "NeonCEOTick" /F 2>$null
    Write-Host "removed NeonCEO and NeonCEOTick"
    exit 0
}

if (-not $python) { throw "python is not on PATH; install Python 3.8+ first" }

Write-Host "repo:   $repo"
Write-Host "python: $python"

schtasks /Create /TN "NeonCEO" /TR "`"$cmd`"" /SC ONLOGON /RL LIMITED /F | Out-Null
schtasks /Create /TN "NeonCEOTick" `
    /TR "`"$python`" -m ceo.cli tick" /SC MINUTE /MO 10 /RL LIMITED /F | Out-Null

Write-Host "`ncreated NeonCEO (at logon) and NeonCEOTick (every 10 min)"
Write-Host "start it now:   schtasks /Run /TN NeonCEO"
Write-Host "check it:       python -m ceo.cli status"
Write-Host "stop it:        schtasks /End /TN NeonCEO"
