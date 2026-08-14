# Shared logging helpers for scripts/start.ps1 and scripts/stop.ps1.
# Dot-source from the scripts directory: . (Join-Path $PSScriptRoot "tq-log.ps1")

$script:TqLogFile = $null

function Initialize-TqLog {
    param(
        [Parameter(Mandatory)]
        [string]$Action,
        [Parameter(Mandatory)]
        [string]$DataRoot
    )
    $logDir = Join-Path $DataRoot "logs"
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $script:TqLogFile = Join-Path $logDir "ticklore-quant.log"
    $stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -Path $script:TqLogFile -Value "" -Encoding utf8
    Write-TqLog "========== $Action @ $stamp ==========" -Color DarkGray
}

function Write-TqLog {
    param(
        [AllowEmptyString()]
        [string]$Message = "",
        [ConsoleColor]$Color = [ConsoleColor]::Gray
    )
    if ($Message -eq "") {
        if ($script:TqLogFile) {
            Add-Content -Path $script:TqLogFile -Value "" -Encoding utf8
        }
        Write-Host ""
        return
    }
    $ts = Get-Date -Format "HH:mm:ss"
    $line = "[$ts] $Message"
    if ($script:TqLogFile) {
        Add-Content -Path $script:TqLogFile -Value $line -Encoding utf8
    }
    Write-Host $line -ForegroundColor $Color
}

function Write-TqStep {
    param(
        [Parameter(Mandatory)]
        [int]$Number,
        [Parameter(Mandatory)]
        [string]$Message
    )
    Write-TqLog "Step $Number - $Message" -Color Cyan
}

function Write-TqOk {
    param([Parameter(Mandatory)][string]$Message)
    Write-TqLog "  OK  $Message" -Color Green
}

function Write-TqWarn {
    param([Parameter(Mandatory)][string]$Message)
    Write-TqLog "  !   $Message" -Color Yellow
}

function Write-TqHint {
    param([Parameter(Mandatory)][string]$Message)
    Write-TqLog "      $Message" -Color DarkGray
}

function Write-TqService {
    param(
        [Parameter(Mandatory)]
        [string]$Name,
        [Parameter(Mandatory)]
        [string]$Endpoint
    )
    Write-TqLog "  * $Name -> $Endpoint" -Color Green
}

function Write-TqServicesHeader {
    param([string]$Title = "Running services")
    Write-TqLog ""
    Write-TqLog $Title -Color Yellow
}

function Write-TqStoppedService {
    param(
        [Parameter(Mandatory)]
        [string]$Name,
        [string]$Endpoint = ""
    )
    $detail = if ($Endpoint) { " ($Endpoint)" } else { "" }
    Write-TqLog "  * stopped $Name$detail" -Color DarkYellow
}

function Invoke-TqQuiet {
    param(
        [Parameter(Mandatory)]
        [string]$Label,
        [Parameter(Mandatory)]
        [scriptblock]$Command
    )
    # Set Continue so that docker/native stderr lines captured via 2>&1 don't
    # become ErrorRecord objects that throw under $ErrorActionPreference="Stop".
    $ErrorActionPreference = "Continue"
    $output = & $Command 2>&1
    if ($LASTEXITCODE -ne 0) {
        Write-TqWarn "$Label failed (exit $LASTEXITCODE)"
        $output | Where-Object { "$_" -ne "" } | ForEach-Object { Write-TqHint "$_" }
        throw "$Label failed"
    }
}
