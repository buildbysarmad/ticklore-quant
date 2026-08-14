#Requires -Version 5.1
<#
.SYNOPSIS
  Start ticklore-quant: boot Postgres, run migrations, seed companies, start uvicorn.

.PARAMETER Foreground
  Run uvicorn in the foreground (Ctrl+C to stop). Default is background.

.PARAMETER DockerOnly
  Start Postgres container only. Skip migrations, seed, and uvicorn.
  Useful for running uvicorn manually or inside a debugger.

.PARAMETER SkipSeed
  Skip seed_companies.py even if the companies table appears empty.
  Use when you have already seeded or want to seed manually.
#>
param(
    [switch]$Foreground,
    [switch]$DockerOnly,
    [switch]$SkipSeed
)

$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $Root
. (Join-Path $PSScriptRoot "tq-log.ps1")

$dataRoot = Join-Path $Root ".data"
Initialize-TqLog -Action "START" -DataRoot $dataRoot

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

function Import-DotEnv {
    param([string]$Path)
    if (-not (Test-Path $Path)) { return }
    Get-Content $Path | ForEach-Object {
        if ($_ -match '^\s*#' -or $_ -notmatch '^\s*([^#=]+)=(.*)$') { return }
        $name  = $Matches[1].Trim()
        $value = $Matches[2].Trim().Trim('"').Trim("'")
        [Environment]::SetEnvironmentVariable($name, $value, "Process")
    }
}

function Ensure-EnvFile {
    $envPath     = Join-Path $Root ".env"
    $examplePath = Join-Path $Root ".env.example"
    if (-not (Test-Path $envPath)) {
        if (-not (Test-Path $examplePath)) {
            throw ".env.example not found; cannot bootstrap .env"
        }
        Copy-Item $examplePath $envPath
        Write-TqOk "Created .env from .env.example"
    }
    Import-DotEnv $envPath
}

function Stop-ListenersOnPort {
    param([int]$Port)
    netstat -ano | ForEach-Object {
        if ($_ -notmatch ":$Port\s" -or $_ -notmatch 'LISTENING\s+(\d+)\s*$') { return }
        $procId = [int]$Matches[1]
        if ($procId -le 0) { return }
        taskkill /PID $procId /T /F 2>$null | Out-Null
    }
}

function Test-CompaniesSeeded {
    # Returns $true if the companies table has at least one row.
    # Requires psql to be available inside the container.
    $dbUser = if ($env:POSTGRES_USER) { $env:POSTGRES_USER } else { "tq_user" }
    $dbName = if ($env:POSTGRES_DB)   { $env:POSTGRES_DB }   else { "ticklore_quant" }
    $count = docker exec ticklore_quant_db `
        psql -U $dbUser -d $dbName -tAc "SELECT COUNT(*) FROM companies;" 2>$null
    return ($count -match '^\d+$' -and [int]$count -gt 0)
}

function Show-RunningServices {
    param(
        [string]$DevMode = "background",
        [int]$DevPid = 0
    )
    $appPort = if ($env:TQ_PORT) { $env:TQ_PORT } else { "28402" }
    $pgPort  = if ($env:DB_PORT) { $env:DB_PORT } elseif ($env:POSTGRES_HOST_PORT) { $env:POSTGRES_HOST_PORT } else { "5434" }

    Write-TqServicesHeader "Running services"
    Write-TqService -Name "Postgres"          -Endpoint "postgresql://$($env:POSTGRES_USER)@localhost:$pgPort/$($env:POSTGRES_DB)"
    Write-TqService -Name "ticklore-quant UI" -Endpoint "http://localhost:$appPort/analyzer/"
    Write-TqService -Name "ticklore-quant API"-Endpoint "http://localhost:$appPort/analyzer/health"

    if ($DevMode -eq "foreground") {
        Write-TqHint "uvicorn: foreground (Ctrl+C to stop)"
    } elseif ($DevPid -gt 0) {
        Write-TqHint "uvicorn: background PID $DevPid -> $dataRoot/logs/dev.log"
    }
    Write-TqHint "Full log : $dataRoot/logs/ticklore-quant.log"
    Write-TqHint "Stop with: make stop  (or scripts/stop.ps1)"
}

# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------

$step = 1

Write-TqStep $step "Bootstrap environment (.env)"
$step++
Ensure-EnvFile
Write-TqOk "Environment ready"

Write-TqStep $step "Prepare local data directories"
$step++
$pgData = Join-Path $dataRoot "postgres"
New-Item -ItemType Directory -Force -Path $pgData | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $dataRoot "logs") | Out-Null
Write-TqOk "Data dirs: .data/postgres, .data/logs"

Write-TqStep $step "Start Docker infrastructure (Postgres)"
$step++
Invoke-TqQuiet -Label "Docker infrastructure" -Command { docker compose up -d db --wait }
Write-TqOk "Postgres healthy"

if ($DockerOnly) {
    $pgPort = if ($env:DB_PORT) { $env:DB_PORT } elseif ($env:POSTGRES_HOST_PORT) { $env:POSTGRES_HOST_PORT } else { "5434" }
    Write-TqServicesHeader "Docker-only mode"
    Write-TqService -Name "Postgres" -Endpoint "postgresql://$($env:POSTGRES_USER)@localhost:$pgPort/$($env:POSTGRES_DB)"
    Write-TqHint "Next: uv run alembic upgrade head && uv run python scripts/seed_companies.py && uv run uvicorn app.main:app --reload --port 28402"
    exit 0
}

Write-TqStep $step "Check uv is available"
$step++
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv not found. Install from https://docs.astral.sh/uv/getting-started/installation/"
}
Write-TqOk "uv found"

Write-TqStep $step "Install Python dependencies (uv sync)"
$step++
Invoke-TqQuiet -Label "uv sync" -Command { uv sync }
Write-TqOk "Dependencies installed"

Write-TqStep $step "Run database migrations (alembic upgrade head)"
$step++
Invoke-TqQuiet -Label "Alembic migrations" -Command { uv run python -m alembic upgrade head }
Write-TqOk "Migrations applied"

Write-TqStep $step "Seed KSE-100 companies"
$step++
if ($SkipSeed) {
    Write-TqWarn "Skipping seed (-SkipSeed flag set)"
} elseif (Test-CompaniesSeeded) {
    Write-TqOk "Companies already seeded -- skipping"
} else {
    Invoke-TqQuiet -Label "seed_companies" -Command { uv run python scripts/seed_companies.py }
    Write-TqOk "KSE-100 companies seeded"
}

Write-TqStep $step "Prepare uvicorn (stop stale process, clear port)"
$step++
$pidFile = Join-Path $dataRoot "dev.pid"
if (Test-Path $pidFile) {
    $oldPid = Get-Content $pidFile -Raw
    if ($oldPid -match '^\d+$') {
        Write-TqWarn "Stopping previous uvicorn process (PID $oldPid)"
        try { taskkill /PID ([int]$oldPid) /T /F 2>&1 | Out-Null } catch {}
        Stop-Process -Id ([int]$oldPid) -Force -ErrorAction SilentlyContinue
    }
    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
}
$appPort = if ($env:TQ_PORT) { $env:TQ_PORT } else { "28402" }
if ($appPort -match '^\d+$') { Stop-ListenersOnPort -Port ([int]$appPort) }
Write-TqOk "Port $appPort ready"

Write-TqStep $step "Start uvicorn"
$step++
$uvicornArgs = "app.main:app --host 0.0.0.0 --port $appPort --reload"
$devPid  = 0
$devMode = "background"

if ($Foreground) {
    $devMode = "foreground"
    Show-RunningServices -DevMode $devMode
    Write-TqLog "Running uvicorn in foreground (Ctrl+C to stop)..." -Color Cyan
    uv run python -m uvicorn $uvicornArgs.Split(" ")
    exit 0
}

$logDir  = Join-Path $dataRoot "logs"
$logFile = Join-Path $logDir "dev.log"

$proc = Start-Process -FilePath "pwsh" `
    -ArgumentList "-NoProfile", "-WindowStyle", "Hidden", "-Command", "uv run python -m uvicorn $uvicornArgs *>> '$logFile'" `
    -WorkingDirectory $Root.Path `
    -PassThru -WindowStyle Hidden

Set-Content -Path $pidFile -Value $proc.Id -NoNewline
$devPid = $proc.Id
Write-TqOk "uvicorn started in background (PID $devPid)"

Show-RunningServices -DevMode $devMode -DevPid $devPid
