#Requires -Version 5.1
<#
.SYNOPSIS
  Stop uvicorn and the Postgres Docker container.

.PARAMETER WipeData
  Also delete .data/postgres (volume) and .data/logs.
  Next start will run migrations on a completely fresh database.
#>
param(
    [switch]$WipeData
)

$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $Root
. (Join-Path $PSScriptRoot "tq-log.ps1")

$dataRoot = Join-Path $Root ".data"
Initialize-TqLog -Action "STOP" -DataRoot $dataRoot

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

function Import-DotEnvForPorts {
    $envPath = Join-Path $Root ".env"
    if (-not (Test-Path $envPath)) { return }
    Get-Content $envPath | ForEach-Object {
        if ($_ -match '^\s*#' -or $_ -notmatch '^\s*([^#=]+)=(.*)$') { return }
        $name  = $Matches[1].Trim()
        $value = $Matches[2].Trim().Trim('"').Trim("'")
        [Environment]::SetEnvironmentVariable($name, $value, "Process")
    }
}

Import-DotEnvForPorts

# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------

$step = 1

Write-TqStep $step "Stop uvicorn"
$step++
$pidFile = Join-Path $dataRoot "dev.pid"
if (Test-Path $pidFile) {
    $raw = Get-Content $pidFile -Raw
    if ($raw -match '^\d+$') {
        $devPid = [int]$raw
        Write-TqOk "Stopping uvicorn (PID $devPid)"
        try { taskkill /PID $devPid /T /F 2>&1 | Out-Null } catch {}
        Stop-Process -Id $devPid -Force -ErrorAction SilentlyContinue
    }
    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
} else {
    Write-TqOk "No background uvicorn process found"
}

Write-TqStep $step "Stop Docker infrastructure (Postgres)"
$step++
try {
    Invoke-TqQuiet -Label "Docker shutdown" -Command { docker compose down --remove-orphans }
    Write-TqOk "Postgres stopped"
} catch {
    Write-TqWarn "Docker shutdown returned an error (container may not have been running)"
}

if ($WipeData) {
    Write-TqStep $step "Wipe local data (-WipeData)"
    $step++
    $pgData = Join-Path $dataRoot "postgres"
    if (Test-Path $pgData) {
        Write-TqWarn "Removing .data/postgres"
        Remove-Item -Recurse -Force $pgData
    }
    $logs = Join-Path $dataRoot "logs"
    if (Test-Path $logs) {
        Write-TqWarn "Removing .data/logs"
        Remove-Item -Recurse -Force $logs
    }
    Write-TqOk "Local data wiped -- next start runs migrations on a fresh database"
} else {
    Write-TqOk "Postgres data kept in .data/postgres (use -WipeData to reset)"
}

$_stopPort = if ($env:TQ_PORT) { $env:TQ_PORT } else { "28402" }
Write-TqStoppedService -Name "ticklore-quant" -Endpoint "http://localhost:$_stopPort"
Write-TqLog ""
Write-TqLog "ticklore-quant stopped." -Color Yellow
